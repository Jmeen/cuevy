"""Accounts and sign-in (01 F12, 02 9): Google sign-in for people the operator invited
(``python -m server.cli invite``), fixed tokens for development, session cookies whose
stored form is a hash, and deleting an account with everything it holds.

Google sign-in asks for ``openid email`` only. The ID token comes straight from Google's token
endpoint over TLS in exchange for a one-time code and the client secret, so its claims are
taken as Google's (OpenID Connect Core 3.1.3.7); audience, issuer, expiry and a verified email
are still checked. Knows nothing of the web framework.
"""

import base64
import hashlib
import json
import secrets
import shutil
import time
import urllib.parse

import httpx

from server import db, settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}


class AuthError(RuntimeError):
    pass


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def account_id_for(email):
    return "u" + hashlib.sha256(email.strip().lower().encode()).hexdigest()[:15]


# Accounts ------------------------------------------------------------------------------------

def invite(email, minutes=None):
    """Create (or reactivate) the account of this email. Returns its id."""
    email = email.strip().lower()
    if "@" not in email:
        raise ValueError("이메일이 아니에요.")
    account_id = account_id_for(email)
    with db.control() as connection:
        connection.execute("INSERT OR IGNORE INTO accounts(id, created) VALUES (?, ?)", (account_id, time.time()))
        connection.execute("UPDATE accounts SET email = ?, status = 'active', minutes_limit = COALESCE(?, minutes_limit)"
                           " WHERE id = ?", (email, minutes, account_id))
    return account_id


def info(account_id):
    with db.control() as connection:
        row = connection.execute("SELECT id, email, status, minutes_limit, retention_days, theme, created FROM accounts"
                                 " WHERE id = ?", (account_id,)).fetchone()
    return dict(row) if row else None


def set_status(account_id, status):
    with db.control() as connection:
        connection.execute("UPDATE accounts SET status = ? WHERE id = ?", (status, account_id))
        if status != "active":
            connection.execute("DELETE FROM sessions WHERE account = ?", (account_id,))


def set_retention(account_id, days):
    if days not in (None, 30, 90, 365):
        raise ValueError("보관 기간은 30·90·365일 또는 직접 지울 때까지예요.")
    with db.control() as connection:
        connection.execute("UPDATE accounts SET retention_days = ? WHERE id = ?", (days, account_id))


def set_theme(account_id, theme):
    """'' follows the system (and keeps the live screen dark), or 'light' / 'dark' everywhere."""
    with db.control() as connection:
        connection.execute("UPDATE accounts SET theme = ? WHERE id = ?", (theme, account_id))


def delete_account(account_id):
    """Everything the account holds goes: its folder (database, decks, calendar token), its
    sessions and its row. Backups keep it up to seven days (02 9)."""
    from server import calendar
    calendar.disconnect(account_id)
    shutil.rmtree(db.account_dir(account_id), ignore_errors=True)
    with db.control() as connection:
        connection.execute("DELETE FROM sessions WHERE account = ?", (account_id,))
        connection.execute("DELETE FROM notice_acceptances WHERE account = ?", (account_id,))
        connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))


# Sessions ------------------------------------------------------------------------------------

def new_session(account_id):
    session = secrets.token_urlsafe(32)
    with db.control() as connection:
        connection.execute("INSERT INTO sessions(token_hash, account, created) VALUES (?,?,?)",
                           (_hash(session), account_id, time.time()))
    return session


def account_of(session):
    """The active account a session cookie belongs to, or None (expired sessions are removed)."""
    if not session:
        return None
    with db.control() as connection:
        connection.execute("DELETE FROM sessions WHERE created < ?", (time.time() - settings.SESSION_DAYS * 86400,))
        row = connection.execute("SELECT s.account FROM sessions s JOIN accounts a ON a.id = s.account"
                                 " WHERE s.token_hash = ? AND a.status = 'active'", (_hash(session),)).fetchone()
    return row["account"] if row else None


def end_session(session):
    with db.control() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(session or ""),))


def dev_login(token):
    """A fixed development token (settings.DEV_TOKENS). Returns the account id or None."""
    given = token.encode()
    account_id = next((value for key, value in settings.DEV_TOKENS.items()
                       if secrets.compare_digest(key.encode(), given)), None)
    if not account_id:
        return None
    db.account_dir(account_id)  # validates the id
    with db.control() as connection:
        connection.execute("INSERT OR IGNORE INTO accounts(id, created) VALUES (?, ?)", (account_id, time.time()))
        connection.execute("UPDATE accounts SET status = 'active' WHERE id = ? AND status IS NULL", (account_id,))
    return account_id


# Google ----------------------------------------------------------------------------------------

def google_configured():
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)


def _redirect():
    return f"{settings.PUBLIC_URL}/v1/auth/google/callback"


def google_start():
    state = secrets.token_urlsafe(24)
    query = urllib.parse.urlencode({"client_id": settings.GOOGLE_OAUTH_CLIENT_ID, "redirect_uri": _redirect(),
                                    "response_type": "code", "scope": "openid email", "state": state,
                                    "prompt": "select_account"})
    return f"{AUTH_URL}?{query}", state


def _claims(id_token):
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        raise AuthError("Google 응답을 읽지 못했어요.") from None


def google_finish(code, http=None):
    """The account of the person Google signed in. Only invited, active accounts get in."""
    http = http or httpx.Client(timeout=15)
    response = http.post(TOKEN_URL, data={"code": code, "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
                                          "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
                                          "redirect_uri": _redirect(), "grant_type": "authorization_code"})
    if response.status_code != 200 or "id_token" not in response.json():
        raise AuthError("Google 로그인을 마치지 못했어요. 다시 시도해 주세요.")
    claims = _claims(response.json()["id_token"])
    if (claims.get("aud") != settings.GOOGLE_OAUTH_CLIENT_ID or claims.get("iss") not in ISSUERS
            or float(claims.get("exp", 0)) < time.time() or not claims.get("email_verified")):
        raise AuthError("Google 로그인을 확인하지 못했어요.")
    found = info(account_id_for(claims.get("email", "")))
    if not found or found["status"] != "active":
        raise AuthError("아직 초대받지 않은 계정이에요. 운영자에게 초대를 요청해 주세요.")
    return found["id"]
