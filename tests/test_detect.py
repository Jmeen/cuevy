from server import detect, search


def test_question_forms():
    assert detect.question_form("SSO 되나요") == "strong"
    assert detect.question_form("설치형도 가능한가") == "strong"
    assert detect.question_form("감사 로그는 얼마나 보관돼") == "strong"
    assert detect.question_form("Do you support on-prem") == "strong"
    assert detect.question_form("레퍼런스 있어요") == "yo"
    assert detect.question_form("저희는 엑셀로 관리합니다") is None


def test_backchannels_are_not_read():
    assert not detect.worth_reading("네네")
    assert not detect.worth_reading("좋네요!")
    assert detect.worth_reading("감사 로그 보관 기간이 궁금해요")


def test_language():
    assert detect.language("SSO 되나요?") == "ko"
    assert detect.language("Do you support SSO?") == "en"
    assert detect.language("SSOは使えますか") == "ja"


def test_read_off_screen_marks_the_seller():
    shown = ["지금 쓰시는 계정 관리 도구는 어떤 건가요?"]
    assert detect.tags("지금 쓰시는 계정 관리 도구는 어떤 건가요", shown) == (["S"], [])
    assert detect.tags("SSO는 SAML로 되나요?", shown) == ([], [])


def test_answer_candidates():
    assert detect.answer_candidate("SSO 되나요?", [], 0.0)
    assert not detect.answer_candidate("SSO 되나요?", ["S"], 9.0)
    assert detect.answer_candidate("레퍼런스 있어요", [], 2.0)
    assert not detect.answer_candidate("레퍼런스 있어요", [], 0.1)
    assert not detect.answer_candidate("저희는 엑셀로 관리합니다", [], 9.0)


def test_identifiers_match_with_or_without_space():
    assert "soc2" in search.tokens("SOC 2 인증")
    assert "soc2" in search.tokens("SOC2")


def test_search_ranks_the_page_that_answers():
    pages = [{"id": "d1-1", "text": "회사 소개와 연혁"},
             {"id": "d1-2", "text": "SSO는 SAML 2.0을 지원합니다. Enterprise 플랜"},
             {"id": "d1-3", "text": "요금제 안내 월 구독"}]
    found = search.Index(pages).search("SSO 지원하나요", 2)
    assert found[0][1]["id"] == "d1-2"


def test_small_knowledge_goes_in_whole_and_large_is_searched(monkeypatch):
    from server import settings
    pages = [{"id": f"d1-{n}", "text": f"내용 {n} " * 20} for n in range(1, 30)]
    pages.append({"id": "d1-99", "text": "감사 로그는 1년 보관합니다"})
    monkeypatch.setattr(settings, "WHOLE_CONTEXT_TOKENS", 100_000)
    whole, _ = search.context_pages(pages, "감사 로그 보관은요?")
    assert len(whole) == len(pages)
    monkeypatch.setattr(settings, "WHOLE_CONTEXT_TOKENS", 10)
    some, best = search.context_pages(pages, "감사 로그 보관은요?")
    assert 1 <= len(some) <= settings.SEARCH_PAGES and some[0]["id"] == "d1-99" and best > 0
