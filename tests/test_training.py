"""S3: a deck made ready (page_read, deck_brief), goals to start from, keypoints in a meeting,
and the calendar with Google faked."""

import json
import time

from conftest import pdf

from server import answer_tracking, calendar, deck, search, settings, training
from server.training import check_brief

PAGES = [{"no": 1, "text": "Enterprise 플랜은 월 100만원입니다."}, {"no": 2, "text": "SSO는 SAML 2.0으로 지원합니다."}]
LONG = "SSO supports SAML 2.0 on the Enterprise plan for all users"


def wait(predicate, seconds=3.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def brief_json(**extra):
    return json.dumps({
        "keypoints": [{"text": "SAML SSO 지원", "page": 1, "quote": LONG},
                      {"text": "지어낸 인용", "page": 1, "quote": "없는 문장입니다"}],
        "questions": [{"question": "단일 로그인 되나요?", "page": 1}, {"question": "모바일 앱 있나요?", "page": None}],
        "goals": [{"label": "보안 심사", "question": "보안 심사 절차가 있으세요?", "done_when": "절차를 말함"},
                  {"label": "예산", "question": "예산은요?"}], **extra}, ensure_ascii=False)


def test_brief_is_kept_only_where_it_holds_against_the_pages():
    raw = {"keypoints": [{"text": "가격", "page": 1, "quote": "Enterprise 플랜은 월 100만원입니다"},
                         {"text": "지어낸 것", "page": 2, "quote": "SSO는 무료입니다"},
                         {"text": "없는 쪽", "page": 9, "quote": "x"}],
           "questions": [{"question": "SSO 되나요?", "page": 2}, {"question": "앱 있나요?", "page": 7}],
           "goals": [{"label": "예산", "question": "예산은요?"}, {"label": "연동 시스템", "question": "어떤 시스템과 연동하세요?"}]}
    brief = check_brief(raw, PAGES)
    assert [k["verified"] for k in brief["keypoints"]] == [True, False, False]
    assert brief["keypoints"][2]["page"] is None
    assert brief["questions"] == [{"question": "SSO 되나요?", "page": 2}, {"question": "앱 있나요?", "page": None}]
    assert [g["label"] for g in brief["goals"]] == ["연동 시스템"]  # the default set is not suggested again


def test_upload_reads_thin_pages_and_writes_the_brief(client, fake):
    fake.page_text = "요금표: Basic 무료, Enterprise 월 100만원, 설치형 별도 견적"
    fake.brief_reply = brief_json()
    deck_id = client.put("/v1/decks?name=a.pdf", content=pdf([LONG, "x"])).json()["id"]
    assert wait(lambda: client.get("/v1/decks").json()[0]["status"] == "ready")
    listed = client.get("/v1/decks").json()[0]
    assert listed["pages"] == {"text": 1, "ai": 1} and fake.pdf_reads == 1
    assert [k["verified"] for k in listed["brief"]["keypoints"]] == [True, False]
    assert listed["warning"] is None  # the thin page was read
    pages = deck.meeting_pages("alice", [deck_id])
    assert pages[1]["source"] == "ai" and pages[0]["questions"] == ["단일 로그인 되나요?"]
    # the expected question is a bridge: other words still find the page
    assert search.Index(pages).search("단일 로그인", 1)[0][1]["no"] == 1


def test_a_page_the_model_cannot_read_stays_unusable(client, fake):
    fake.page_text = "(없음)"
    client.put("/v1/decks?name=a.pdf", content=pdf([LONG, "x"]))
    assert wait(lambda: client.get("/v1/decks").json()[0]["status"] == "ready")
    assert client.get("/v1/decks").json()[0]["pages"] == {"text": 1, "empty": 1}


def test_a_number_read_off_a_picture_is_not_given_as_the_answer(fake):
    import asyncio
    from server import rag
    page = {"id": "d1-2", "label": "덱 p.2", "text": "요금표: Enterprise 플랜은 월 100만원입니다.", "source": "ai"}
    fake.stream_text = "V: answer\nP: d1-2\nA: Enterprise 플랜은 월 100만원입니다.\n"
    stored = []

    async def publish(*_):
        pass

    asyncio.run(rag.answer(lambda *args: stored.append(args), publish, 1, "가격이 얼마예요?", [page], []))
    assert stored[0][3] == ["수치는 덱 p.2에서 확인해 주세요."]


def test_goal_suggestions_carry_the_last_meeting_and_the_brief(client, fake):
    fake.brief_reply = brief_json()
    deck_id = client.put("/v1/decks?name=a.pdf", content=pdf([LONG])).json()["id"]
    assert wait(lambda: client.get("/v1/decks").json()[0]["status"] == "ready")
    old = client.post("/v1/meetings", json={"customer": "ACME", "notice_ok": True, "goals": [
        {"label": "예산", "question": "예산은요?"}, {"label": "시기", "question": "언제요?"}]}).json()["id"]
    client.post(f"/v1/meetings/{old}/end")
    suggested = client.get(f"/v1/goals/suggested?customer=ACME&decks={deck_id}").json()
    assert [(g["label"], g["source"]) for g in suggested[:3]] == [("예산", "carry"), ("시기", "carry"), ("보안 심사", "brief")]
    assert len(suggested) == settings.MAX_GOALS
    fresh = client.get("/v1/goals/suggested?customer=Other").json()
    assert [g["source"] for g in fresh] == ["default"] * 5


def test_keypoints_come_from_the_brief_and_are_covered_by_talk(client, fake, monkeypatch):
    monkeypatch.setattr(settings, "TRACK_LULL_S", 0.05)
    monkeypatch.setattr(settings, "TRACK_MIN_GAP_S", 0.0)
    fake.brief_reply = brief_json()
    deck_id = client.put("/v1/decks?name=a.pdf", content=pdf([LONG])).json()["id"]
    assert wait(lambda: client.get("/v1/decks").json()[0]["status"] == "ready")
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "deck_ids": [deck_id]}).json()["id"]
    keypoints = client.get(f"/v1/meetings/{meeting}").json()["keypoints"]
    assert [k["text"] for k in keypoints] == ["SAML SSO 지원", "지어낸 인용"]  # checked one first
    fake.track_reply = json.dumps({"keypoints": [
        {"id": "k1", "seq": 1, "quote": "SAML로 로그인할 수 있어요"},
        {"id": "k2", "seq": 1, "quote": "SAML로 로그인할 수 있어요"}]}, ensure_ascii=False)
    now = time.time()
    client.post(f"/v1/meetings/{meeting}/turns", json={"seq": 1, "text": "저희는 SAML로 로그인할 수 있어요",
                "t_start": now - 1, "t_end": now, "sent_at": now, "clock_offset": 0.0})
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["keypoints"][0]["covered_seq"] == 1)
    assert client.get(f"/v1/meetings/{meeting}").json()["keypoints"][1]["covered_seq"] is None  # no shared word


# Calendar ----------------------------------------------------------------------------------

class FakeGoogle:
    def __init__(self, events=(), token_status=200):
        self.events, self.token_status, self.posts = list(events), token_status, []

    def post(self, url, data=None):
        self.posts.append((url, data))
        if url == calendar.TOKEN_URL:
            return Response(self.token_status, {"access_token": "a1", "refresh_token": "r1", "expires_in": 3600,
                                                "scope": calendar.SCOPE})
        return Response(200, {})

    def get(self, url, headers=None, params=None):
        assert headers["Authorization"] == "Bearer a1"
        return Response(200, {"items": self.events})


class Response:
    def __init__(self, status_code, body):
        self.status_code, self.body = status_code, body

    def json(self):
        return self.body


EVENT = {"id": "e1", "summary": "ACME 미팅", "start": {"dateTime": "2026-11-07T10:00:00+09:00"},
         "end": {"dateTime": "2026-11-07T11:00:00+09:00"},
         "attendees": [{"email": "me@ours.com", "self": True}, {"email": "kim@acme.co.kr", "displayName": "김팀장"},
                       {"email": "room@resource.calendar.google.com", "resource": True}]}


def test_calendar_connects_reads_and_disconnects(fake, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "secret")
    google = FakeGoogle([EVENT, {"id": "all-day", "start": {"date": "2026-11-07"}}])
    assert calendar.upcoming("alice", google) is None
    calendar.finish("alice", "code", google)
    events = calendar.upcoming("alice", google)
    assert events == [{"id": "e1", "title": "ACME 미팅", "start": events[0]["start"], "minutes": 60,
                       "attendees": ["김팀장"], "customer": "ACME"}]
    calendar.disconnect("alice", google)
    assert google.posts[-1][0] == calendar.REVOKE_URL and not calendar.connected("alice")


def test_calendar_routes_need_a_matching_state(client, monkeypatch):
    assert client.get("/v1/calendar").json() == {"configured": False, "connected": False, "events": None}
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "secret")
    went = client.get("/v1/calendar/connect", follow_redirects=False)
    assert went.status_code == 302 and "calendar.readonly" in went.headers["location"]
    back = client.get("/v1/calendar/callback?code=c&state=forged", follow_redirects=False)
    assert back.headers["location"] == "/?calendar=denied"
