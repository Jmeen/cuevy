import asyncio

from server import rag, settings

PAGES = [{"id": "d1-12", "label": "소개서 p.12", "text": "SSO: SAML 2.0 지원. Enterprise 플랜에 포함. 설치형은 별도 협의"},
         {"id": "d1-3", "label": "소개서 p.3", "text": "감사 로그 1년 보관"}]


def run(fake, text, delay=0.0):
    fake.stream_text, fake.stream_delay = text, delay
    events, stored = [], []

    async def publish(name, data):
        events.append((name, data))

    def store(*args):
        stored.append(args)

    card, _ = asyncio.run(rag.answer(store, publish, 7, "SSO 되나요?", PAGES, []))
    return card, events, stored


def test_answer_card_streams_checked_lines(fake):
    card, events, stored = run(fake, "V: answer\nP: d1-12\nA: SAML 2.0 지원, Enterprise 플랜 포함\n"
                                     "A: 설치형은 별도 협의\nF: 지금 쓰시는 계정 관리 도구는요?\n")
    kinds = [data.get("kind", name) for name, data in events]
    assert kinds == ["card_start", "page", "answer", "quote", "answer", "follow", "card_end"]
    assert events[1][1]["text"] == "소개서 p.12"
    assert "SAML 2.0" in events[3][1]["text"]
    assert events[-1][1]["status"] == "done"
    assert stored[0][2] == "answer" and stored[0][6] is None
    assert stored[0][3] == ["SAML 2.0 지원, Enterprise 플랜 포함", "설치형은 별도 협의"]
    assert stored[0][4] == "지금 쓰시는 계정 관리 도구는요?"
    source = stored[0][5][0]
    assert source["id"] == "d1-12" and source["label"] == "소개서 p.12" and "SAML 2.0" in source["quote"]


def test_wrong_number_falls_back_to_none(fake):
    _, events, stored = run(fake, "V: answer\nP: d1-12\nA: SAML 3.0 지원\n")
    assert events[-1][0] == "card_end" and events[-1][1]["status"] == "none"
    assert not any(name == "card_line" and data["kind"] == "answer" for name, data in events)
    assert stored[0][6] == "none:grounding"


def test_unknown_page_falls_back_to_none(fake):
    _, events, _ = run(fake, "V: answer\nP: d9-1\nA: SAML 지원\n")
    assert events[-1][1]["status"] == "none"


def test_not_a_question_shows_nothing(fake):
    _, events, stored = run(fake, "V: mine\n")
    assert events == [] and stored[0][6] == "dropped:mine"


def test_none_verdict_shows_the_none_line_and_follow_up(fake):
    _, events, _ = run(fake, "V: none\nF: 어떤 인증이 필요하세요?\n")
    lines = [data["text"] for name, data in events if name == "card_line"]
    assert lines == [rag.NONE_LINE, "어떤 인증이 필요하세요?"]


def test_slow_card_is_dropped(fake, monkeypatch):
    monkeypatch.setattr(settings, "CARD_DEADLINE_S", 0.2)
    _, events, stored = run(fake, "V: answer\nP: d1-12\nA: SAML 2.0 지원\n", delay=0.15)
    assert events[-1][1]["status"] == "dropped" and stored[0][6] == "dropped:timeout"


ONPREM = [{"id": "d1-3", "label": "덱 p.3", "text": "연동과 도입\nSalesforce, HubSpot과 기본 연동됩니다.\n"
           "설치형(On-premise)은 Enterprise 플랜에서만 제공되며 별도 견적입니다."}]


def test_a_sentence_split_over_two_lines_is_checked_whole(fake):
    fake.stream_text = "V: answer\nP: d1-3\nA: 설치형(On-premise)은 Enterprise\nA: 플랜에서만 제공되며 별도 견적입니다.\n"
    stored = []

    async def publish(name, data):
        pass

    asyncio.run(rag.answer(lambda *args: stored.append(args), publish, 1, "설치형 되나요?", ONPREM, []))
    assert stored[0][2] == "answer" and stored[0][6] is None
    assert stored[0][3] == ["설치형(On-premise)은 Enterprise", "플랜에서만 제공되며 별도 견적입니다."]


def test_a_finished_line_that_drops_the_restriction_still_fails(fake):
    fake.stream_text = "V: answer\nP: d1-3\nA: 설치형을 제공합니다.\nA: 별도 견적입니다.\n"
    stored = []

    async def publish(name, data):
        pass

    asyncio.run(rag.answer(lambda *args: stored.append(args), publish, 1, "설치형 되나요?", ONPREM, []))
    assert stored[0][6] == "none:grounding"


def test_a_heading_does_not_run_into_the_first_sentence():
    from server.deck import _lines
    from server.grounding import grounded
    text = _lines("연동과 도입\nSalesforce, HubSpot과 기본 연동됩니다. 그 외 CRM은 API로 연동할 수 있습\n니다.\n도입까지 평균 2주가 걸립니다.")
    assert text.splitlines()[0] == "연동과 도입"
    assert "API로 연동할 수 있습 니다." in text  # a wrapped line joins the next
    assert grounded("Salesforce, HubSpot과 기본 연동됩니다.", text)
