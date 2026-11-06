import time

from conftest import pdf

from server import db


def wait(predicate, seconds=3.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def upload(client, pages):
    response = client.put("/v1/decks?name=intro.pdf", content=pdf(pages))
    assert response.status_code == 200, response.text
    return response.json()["id"]


def start(client, **values):
    body = {"customer": "ACME", "notice_ok": True, **values}
    response = client.post("/v1/meetings", json=body)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def turn(client, meeting, seq, text):
    """A sentence that ended 0.2 s ago on a page whose clock is 500 s behind the server's."""
    page_now = time.time() - 500
    return client.post(f"/v1/meetings/{meeting}/turns",
                       json={"seq": seq, "text": text, "t_start": page_now - 1.2, "t_end": page_now - 0.2,
                             "sent_at": page_now, "clock_offset": 500.0})


def test_login_required(fake):
    from fastapi.testclient import TestClient
    from server.app import app
    with TestClient(app, base_url="https://testserver") as anonymous:
        assert anonymous.get("/v1/decks").status_code == 401
        assert anonymous.post("/v1/login", json={"token": "wrong"}).status_code == 401


def test_deck_upload_reads_pages_and_rejects_non_pdf(client):
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users", "x"])
    listed = client.get("/v1/decks").json()
    assert listed[0]["id"] == deck_id and listed[0]["page_count"] == 2
    assert "1쪽" in (listed[0]["warning"] or "")
    assert upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users", "x"]) == deck_id
    bad = client.put("/v1/decks?name=a.pptx", content=b"PK\x03\x04")
    assert bad.status_code == 422 and "PDF" in bad.json()["detail"]


def test_meeting_needs_notice(client):
    response = client.post("/v1/meetings", json={"customer": "ACME"})
    assert response.status_code == 422


def test_turn_is_stored_once_and_question_gets_a_card(client, fake):
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    meeting = start(client, deck_ids=[deck_id])
    fake.stream_text = "V: answer\nP: d1-1\nA: SAML 2.0 지원, Enterprise 플랜\nF: 계정 관리 도구는요?\n"
    assert turn(client, meeting, 1, "SSO 되나요?").status_code == 204
    assert turn(client, meeting, 1, "SSO 되나요?").status_code == 204
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["cards"])
    snapshot = client.get(f"/v1/meetings/{meeting}").json()
    assert [t["text"] for t in snapshot["turns"]] == ["SSO 되나요?"]
    assert snapshot["cards"][0]["lines"] == ["SAML 2.0 지원, Enterprise 플랜"]
    assert snapshot["cards"][0]["follow"] == "계정 관리 도구는요?"
    assert snapshot["cards"][0]["pages"][0]["deck"] == deck_id
    assert "SSO 되나요?" in fake.prompts[-1] and "d1-1" in fake.prompts[-1]


def test_reading_the_card_aloud_is_not_a_new_question(client, fake):
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    meeting = start(client, deck_ids=[deck_id])
    fake.stream_text = "V: answer\nP: d1-1\nA: SAML 2.0 지원\nF: 지금 쓰시는 계정 관리 도구는 어떤 건가요?\n"
    turn(client, meeting, 1, "SSO 되나요?")
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["cards"])
    calls = len(fake.prompts)
    # A card that was produced but never on screen does not count.
    turn(client, meeting, 2, "지금 쓰시는 계정 관리 도구는 어떤 건가요?")
    assert wait(lambda: len(fake.prompts) > calls)
    calls = len(fake.prompts)
    shown = client.post(f"/v1/meetings/{meeting}/shown", json={"texts": ["지금 쓰시는 계정 관리 도구는 어떤 건가요?"]})
    assert shown.status_code == 204
    turn(client, meeting, 3, "지금 쓰시는 계정 관리 도구는 어떤 건가요?")
    time.sleep(0.2)
    snapshot = client.get(f"/v1/meetings/{meeting}").json()
    assert snapshot["turns"][1]["tags"] == "" and snapshot["turns"][2]["tags"] == "S"
    assert len(fake.prompts) == calls


def test_lite_meeting_refuses_manual_ask(client, fake):
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    meeting = start(client, deck_ids=[deck_id], coaching=False)
    turn(client, meeting, 1, "SSO 되나요?")
    assert client.post(f"/v1/meetings/{meeting}/ask", json={"seq": 1}).json() == {"started": False}
    time.sleep(0.1)
    assert fake.prompts == []


def test_late_question_gets_only_what_is_left_of_eight_seconds(client, fake, monkeypatch):
    from server import rag
    seen = {}
    real = rag.answer

    async def spy(*args, **kwargs):
        seen["deadline"] = kwargs.get("deadline")
        return await real(*args, **kwargs)
    monkeypatch.setattr(rag, "answer", spy)
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    meeting = start(client, deck_ids=[deck_id])
    now = time.time()
    client.post(f"/v1/meetings/{meeting}/turns",
                json={"seq": 2, "text": "감사 로그는 얼마나 보관돼요?", "t_start": now - 11, "t_end": now - 10,
                      "sent_at": now - 9.5, "clock_offset": 0.0})
    time.sleep(0.2)
    assert seen == {}  # ten seconds late: no card at all
    # Time spent on the network counts as well: the page's clock is put on the server's.
    import time as clock
    offset = 50.0  # the page's clock is 50 s behind the server's
    client.post(f"/v1/meetings/{meeting}/turns",
                json={"seq": 3, "text": "설치형도 되나요?", "t_start": clock.time() - offset - 7,
                      "t_end": clock.time() - offset - 6, "sent_at": clock.time() - offset - 5.9, "clock_offset": offset})
    assert wait(lambda: "deadline" in seen)
    assert 1.5 < seen["deadline"] < 2.1
    seen.clear()
    # No clock offset: when the question ended is unknown on the server's clock (review 5: one
    # sent 1 s after its end may still arrive 10 s late), so no card by itself; a tap asks.
    client.post(f"/v1/meetings/{meeting}/turns",
                json={"seq": 4, "text": "SAML 2.0 되나요?", "t_start": 1000.0, "t_end": 1001.0, "sent_at": 1001.5})
    time.sleep(0.2)
    assert seen == {}
    assert client.post(f"/v1/meetings/{meeting}/ask", json={"seq": 4}).json() == {"started": True}


def test_deck_ids_cannot_reach_outside_the_account(client, other):
    deck_id = upload(other, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    path = db.account_dir("bob") / "files" / f"{deck_id}.pdf"
    assert path.exists()
    for crafted in [deck_id, f"..%5C..%5Cbob%5Cfiles%5C{deck_id}", f"..%2F..%2Fbob%2Ffiles%2F{deck_id}"]:
        assert client.delete(f"/v1/decks/{crafted}").status_code in {404, 405}
        assert client.get(f"/v1/decks/{crafted}/file").status_code in {404, 405}
    assert path.exists()
    assert other.get(f"/v1/decks/{deck_id}/file").headers["content-type"] == "application/pdf"


def test_oversized_upload_is_refused(client, monkeypatch):
    from server import settings
    monkeypatch.setattr(settings, "MAX_DECK_BYTES", 1000)
    response = client.put("/v1/decks?name=big.pdf", content=b"%PDF" + b"0" * 5000)
    assert response.status_code == 422


def test_expired_session_is_refused(client, monkeypatch):
    with db.control() as connection:
        connection.execute("UPDATE sessions SET created = created - 31 * 24 * 3600")
    assert client.get("/v1/me").status_code == 401


def test_lite_meeting_and_no_deck_make_no_cards(client, fake):
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    lite = start(client, deck_ids=[deck_id], coaching=False)
    bare = start(client)
    turn(client, lite, 1, "SSO 되나요?")
    turn(client, bare, 1, "SSO 되나요?")
    time.sleep(0.2)
    assert fake.prompts == []


def test_translation_is_stored(client, fake):
    meeting = start(client, language="en", translate=True)
    fake.translation = "SSO를 지원하나요?"
    turn(client, meeting, 1, "Do you support SSO?")
    assert wait(lambda: client.get(f"/v1/meetings/{meeting}").json()["turns"][0]["translation"])
    stored = client.get(f"/v1/meetings/{meeting}").json()["turns"][0]
    assert stored["translation"] == "SSO를 지원하나요?" and stored["translation_lang"] == "ko"


def test_token_is_locked_to_the_meeting_language(client, fake):
    meeting = start(client, language="ja")
    body = client.post(f"/v1/meetings/{meeting}/token").json()
    assert body["token"] == "auth_tokens/test" and body["sample_rate"] == 24000
    constraints = fake.live_config["live_connect_constraints"]
    assert constraints["config"]["input_audio_transcription"]["language_codes"] == ["ja-JP"]
    assert fake.live_config["uses"] == 1


def test_accounts_cannot_see_each_other(client, other):
    deck_id = upload(client, ["SSO supports SAML 2.0 on the Enterprise plan for all users"])
    meeting = start(client, deck_ids=[deck_id])
    turn(client, meeting, 1, "안녕하세요 반갑습니다")
    assert other.get(f"/v1/meetings/{meeting}").status_code == 404
    assert turn(other, meeting, 2, "SSO 되나요?").status_code == 404
    assert other.get("/v1/decks").json() == []
    assert other.post("/v1/meetings", json={"deck_ids": [deck_id], "notice_ok": True}).status_code == 200
    with db.account("bob") as connection:
        assert connection.execute("SELECT deck_ids FROM meetings").fetchone()["deck_ids"] == "[]"


def test_ended_meeting_takes_no_turns_and_delete_removes_it(client):
    meeting = start(client)
    assert client.post(f"/v1/meetings/{meeting}/end").status_code == 204
    assert turn(client, meeting, 1, "SSO 되나요?").status_code == 404
    assert client.delete(f"/v1/meetings/{meeting}").status_code == 204
    assert client.get(f"/v1/meetings/{meeting}").status_code == 404


def test_events_take_numbers_only(client):
    meeting = start(client)
    assert client.post(f"/v1/meetings/{meeting}/events", json={"name": "t_final_s", "value": 0.7}).status_code == 204
    assert client.post(f"/v1/meetings/{meeting}/events", json={"name": "Bad Name", "value": 1}).status_code == 422
