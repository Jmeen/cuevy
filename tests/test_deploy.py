"""Deployment: health, headers, the public server's guards, what deletion leaves on disk, and the
backup and restore drill commands (02 4.4, 9)."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from server import app as app_module
from server import cli, db, settings


def add_meeting(client, text):
    meeting = client.post("/v1/meetings", json={"notice_ok": True, "coaching": False}).json()["id"]
    now = time.time()
    client.post(f"/v1/meetings/{meeting}/turns", json={"seq": 1, "text": text, "t_start": now - 1, "t_end": now})
    return meeting


def test_health_and_security_headers(client):
    assert client.get("/v1/health").json() == {"ok": True}
    page = client.get("/")
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "wss://generativelanguage.googleapis.com" in policy
    assert "unsafe-inline" not in policy
    assert page.headers["permissions-policy"].startswith("microphone=(self)")
    assert client.get("/v1/me").headers["x-content-type-options"] == "nosniff"
    assert page.headers["cache-control"] == "no-cache"
    font = client.get("/fonts/PretendardVariable-1.3.9.woff2")  # served here: the CSP allows no font host
    assert font.status_code == 200 and font.headers["content-type"] == "font/woff2"
    assert "immutable" in font.headers["cache-control"]


def test_request_log_has_no_query_or_content(client, caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    meeting = add_meeting(client, "예산은 삼억 정도로 잡고 있어요")
    client.get("/v1/goals/suggested?customer=비밀고객사")
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert f"POST /v1/meetings/{meeting}/turns 204" in logged
    assert "/v1/goals/suggested 200" in logged
    assert "비밀고객사" not in logged and "삼억" not in logged and "customer=" not in logged


def test_a_public_server_refuses_dev_tokens_and_hides_test_tools(fake, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC", True)
    with pytest.raises(RuntimeError, match="CUEVY_DEV_TOKENS"):
        with TestClient(app_module.app):
            pass
    monkeypatch.setattr(settings, "DEV_TOKENS", {})
    monkeypatch.setattr(settings, "TEST_TOOLS", False)
    with TestClient(app_module.app, base_url="https://testserver") as public:
        assert public.get("/v1/auth/options").json() == {"google": False, "dev": False, "replay": False}


def test_a_deleted_meeting_leaves_no_text_in_the_files(client):
    meeting = add_meeting(client, "이 문장은 지운 뒤 디스크에 남으면 안 됩니다 QZXV")
    client.delete(f"/v1/meetings/{meeting}")
    folder = db.account_dir("alice")
    raw = b"".join(path.read_bytes() for path in folder.glob("data.db*"))
    assert "QZXV".encode() not in raw


def test_backup_and_restore_drill(client, tmp_path, capsys):
    add_meeting(client, "백업 시험 문장입니다")
    copy = tmp_path / "copy"
    assert cli.main(["backup", str(copy)]) == 0
    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["databases"]["accounts/alice/data.db"]["turns"] == 1
    assert "백업 시험" not in (copy / "manifest.json").read_text(encoding="utf-8")  # counts only
    saved = tmp_path / "counts.json"
    assert cli.main(["check", "--save", str(saved)]) == 0
    capsys.readouterr()
    # the restored copy holds what the server held
    assert cli.main(["check", str(copy), "--against", str(saved)]) == 0
    assert "문제 없음" in capsys.readouterr().out
    # a restore that lost an account, or a broken file, is caught
    (copy / "accounts" / "alice" / "data.db").unlink()
    assert cli.main(["check", str(copy), "--against", str(saved)]) == 1
    assert "accounts/alice/data.db: missing" in capsys.readouterr().out
    (copy / "control.db").write_bytes(b"not a database" * 100)
    assert cli.main(["check", str(copy)]) == 1
    with pytest.raises(ValueError):
        cli.main(["backup", str(copy)])  # never into a folder that has something


def test_live_lists_only_meetings_listening_now(client, capsys):
    meeting = add_meeting(client, "진행 중 확인")
    capsys.readouterr()
    cli.main(["live"])
    assert capsys.readouterr().out == ""  # open, but no token taken: not listening
    with db.account("alice") as connection:
        connection.execute("UPDATE meetings SET last_token = ? WHERE id = ?", (time.time(), meeting))
    cli.main(["live"])
    assert "진행 중 1" in capsys.readouterr().out


def test_vertex_takes_the_server_calls_and_the_key_keeps_live_tokens(monkeypatch):
    from google import genai

    from server import llm
    made = []
    monkeypatch.setattr(genai, "Client", lambda **kwargs: made.append(kwargs) or object())
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(settings, "VERTEX_PROJECT", "cuevy-app")
    monkeypatch.setattr(settings, "VERTEX_LOCATION", "global")
    backend = llm.GeminiBackend()
    backend._get()
    backend._key()
    assert made == [{"vertexai": True, "project": "cuevy-app", "location": "global"}, {"api_key": "key"}]
    monkeypatch.setattr(settings, "VERTEX_PROJECT", "")
    assert llm.GeminiBackend()._get() is not None and made[-1] == {"api_key": "key"}
