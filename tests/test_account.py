"""S4: Google sign-in for invited people, sessions, settings, auto-delete, limits, the result
of a finished meeting, the operator's CLI, and that no account reaches another's meetings."""

import base64
import json
import time

from server import auth, cli, db, meetings, settings


def id_token(**claims):
    body = {"aud": "id", "iss": "https://accounts.google.com", "exp": time.time() + 600, "email": "kim@acme.com",
            "email_verified": True, **claims}
    encode = lambda value: base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")  # noqa: E731
    return f"{encode({'alg': 'RS256'})}.{encode(body)}.sig"


class Google:
    def __init__(self, token):
        self.token = token

    def post(self, url, data=None):
        return type("R", (), {"status_code": 200, "json": lambda _self: {"id_token": self.token}})()


def google_on(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "secret")


def test_only_invited_people_get_in_with_google(fake, monkeypatch):
    google_on(monkeypatch)
    try:
        auth.google_finish("code", Google(id_token()))
        raise AssertionError("an account nobody invited got in")
    except auth.AuthError as exc:
        assert "초대" in str(exc)
    account_id = auth.invite("Kim@ACME.com")
    assert auth.google_finish("code", Google(id_token())) == account_id
    for bad in (id_token(aud="other"), id_token(email_verified=False), id_token(exp=time.time() - 1)):
        try:
            auth.google_finish("code", Google(bad))
            raise AssertionError("a bad token got in")
        except auth.AuthError:
            pass
    auth.set_status(account_id, "disabled")
    try:
        auth.google_finish("code", Google(id_token()))
        raise AssertionError("a disabled account got in")
    except auth.AuthError:
        pass


def test_google_callback_needs_its_state_and_a_session_ends_on_logout(client, monkeypatch):
    google_on(monkeypatch)
    went = client.get("/v1/auth/google/start", follow_redirects=False)
    assert "scope=openid+email" in went.headers["location"]
    assert client.get("/v1/auth/google/callback?code=c&state=x", follow_redirects=False).headers["location"] == "/?login=denied"
    assert client.get("/v1/me").status_code == 200
    assert client.post("/v1/logout").status_code == 204
    assert client.get("/v1/me").status_code == 401


def test_a_disabled_account_is_signed_out(client):
    auth.set_status("alice", "disabled")
    assert client.get("/v1/me").status_code == 401


def test_retention_deletes_old_ended_meetings(client):
    assert client.post("/v1/settings", json={"retention_days": 45}).status_code == 422
    assert client.post("/v1/settings", json={"retention_days": 30}).status_code == 204
    assert client.get("/v1/me").json()["retention_days"] == 30
    # The screen theme is its own setting: changing it leaves the retention as it was.
    assert client.post("/v1/settings", json={"theme": "light"}).status_code == 204
    assert client.post("/v1/settings", json={"theme": "blue"}).status_code == 422
    assert {key: client.get("/v1/me").json()[key] for key in ("theme", "retention_days")} == {"theme": "light", "retention_days": 30}
    old = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    new = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    for meeting in (old, new):
        client.post(f"/v1/meetings/{meeting}/end")
    with db.account("alice") as connection:
        connection.execute("UPDATE meetings SET ended = ended - 31 * 86400 WHERE id = ?", (old,))
    assert meetings.purge("alice", 30) == 1
    assert [m["id"] for m in client.get("/v1/meetings").json()] == [new]


def test_deleting_the_account_removes_everything(client):
    client.post("/v1/meetings", json={"notice_ok": True})
    assert db.account_dir("alice").exists()
    assert client.delete("/v1/account").status_code == 204
    assert not db.account_dir("alice").exists()
    assert client.get("/v1/me").status_code == 401


def test_month_limit_and_one_meeting_at_a_time(client, fake, monkeypatch):
    first = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    second = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    assert client.post(f"/v1/meetings/{first}/token").status_code == 200
    refused = client.post(f"/v1/meetings/{second}/token")
    assert refused.status_code == 429 and "다른 미팅" in refused.json()["detail"]
    client.post(f"/v1/meetings/{first}/end")
    assert client.post(f"/v1/meetings/{second}/token").status_code == 200
    monkeypatch.setattr(settings, "MONTHLY_MINUTES", 0)
    assert "사용 시간" in client.post(f"/v1/meetings/{second}/token").json()["detail"]


def test_a_lite_meeting_gets_its_result_on_request(client, fake):
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "coaching": False}).json()["id"]
    now = time.time()
    client.post(f"/v1/meetings/{meeting}/turns", json={"seq": 1, "text": "예산은 3천만 원 정도예요", "t_start": now - 1,
                                                      "t_end": now, "sent_at": now, "clock_offset": 0.0})
    assert client.post(f"/v1/meetings/{meeting}/result", json={"goals": []}).status_code == 409
    client.post(f"/v1/meetings/{meeting}/end")
    fake.wrapup_reply = json.dumps({"goals": [{"id": "g1", "status": "secured", "summary": "3천만 원", "seq": 1,
                                               "quote": "예산은 3천만 원 정도예요"}]}, ensure_ascii=False)
    made = client.post(f"/v1/meetings/{meeting}/result", json={"goals": [{"label": "예산", "question": "예산은요?"}]}).json()
    assert made["made"] and made["goals"][0]["status"] == "secured" and made["goals"][0]["final"]


def test_a_question_too_late_for_a_card_is_kept_for_the_result(client, fake):
    deck_id = client.put("/v1/decks?name=a.pdf", content=__import__("conftest").pdf(
        ["SSO supports SAML 2.0 on the Enterprise plan for all users"])).json()["id"]
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "deck_ids": [deck_id]}).json()["id"]
    now = time.time()
    client.post(f"/v1/meetings/{meeting}/turns", json={"seq": 1, "text": "SSO 되나요?", "t_start": now - 21,
                                                      "t_end": now - 20, "sent_at": now, "clock_offset": 0.0})
    cards = client.get(f"/v1/meetings/{meeting}").json()["cards"]
    assert [(c["heard_seq"], c["dropped"]) for c in cards] == [(1, "dropped:late")]


def test_cli_invites_and_keeps_an_audit_log(fake, capsys):
    assert cli.main(["invite", "lee@beta.kr", "--minutes", "600"]) == 0
    cli.main(["accounts"])
    out = capsys.readouterr().out
    assert "lee@beta.kr" in out and "600분" in out
    cli.main(["audit"])
    assert "invite" in capsys.readouterr().out


def test_other_accounts_reach_none_of_these(client, other):
    meeting = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    client.post(f"/v1/meetings/{meeting}/end")
    assert other.get("/v1/meetings").json() == []
    for method, path, body in [("get", f"/v1/meetings/{meeting}", None),
                               ("post", f"/v1/meetings/{meeting}/result", {"goals": []}),
                               ("post", f"/v1/meetings/{meeting}/goals/budget", {"status": "secured"}),
                               ("post", f"/v1/meetings/{meeting}/notes", {"t": 1, "text": "x"}),
                               ("post", f"/v1/meetings/{meeting}/token", None),
                               ("delete", f"/v1/meetings/{meeting}", None)]:
        response = getattr(other, method)(path, **({"json": body} if body is not None else {}))
        assert response.status_code == 404, (path, response.status_code)
    assert client.get(f"/v1/meetings/{meeting}").status_code == 200


def test_a_meeting_left_open_ends_by_itself(client):
    meeting = client.post("/v1/meetings", json={"notice_ok": True}).json()["id"]
    with db.account("alice") as connection:
        connection.execute("UPDATE meetings SET started = started - 4 * 3600 WHERE id = ?", (meeting,))
    listed = client.get("/v1/meetings").json()
    assert listed[0]["status"] == "ended"
