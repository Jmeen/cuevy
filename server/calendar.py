"""Google Calendar, read only (01 기능 1, F1): today's and the next seven days' events, to fill a
meeting's customer, time and attendees when the person picks one.

The server's own OAuth client asks for ``calendar.readonly`` and nothing else; the tokens are
kept in the account's folder (``db.account_file``) and used only for that account's pages.
Disconnecting withdraws the grant at Google and deletes the file. A server without an OAuth
client (settings) has the calendar off; meetings start without it.

Knows nothing of the web framework: app.py turns these calls into routes.
"""

import json
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import httpx

from server import db, settings

SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
GENERIC_DOMAINS = {"gmail.com", "naver.com", "daum.net", "hanmail.net", "kakao.com", "outlook.com", "hotmail.com",
                   "icloud.com", "yahoo.com", "nate.com"}


class CalendarError(RuntimeError):
    pass


def configured():
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)


def redirect_uri():
    return f"{settings.PUBLIC_URL}/v1/calendar/callback"


def start():
    """Where to send the browser, and the state to keep in a cookie until it comes back."""
    state = secrets.token_urlsafe(24)
    query = urllib.parse.urlencode({
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID, "redirect_uri": redirect_uri(), "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false",
        "state": state})
    return f"{AUTH_URL}?{query}", state


def _token_file(account_id):
    return db.account_file(account_id, "calendar_token.json")


def _save(account_id, token):
    path = _token_file(account_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(token), encoding="utf-8")


def finish(account_id, code, http=None):
    """Exchange the code Google sent back and keep the tokens for this account."""
    http = http or httpx.Client(timeout=15)
    response = http.post(TOKEN_URL, data={
        "code": code, "client_id": settings.GOOGLE_OAUTH_CLIENT_ID, "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
        "redirect_uri": redirect_uri(), "grant_type": "authorization_code"})
    if response.status_code != 200:
        raise CalendarError("Google이 캘린더 연결을 받아 주지 않았어요. 다시 시도해 주세요.")
    token = response.json()
    if SCOPE not in token.get("scope", SCOPE).split():
        raise CalendarError("캘린더 읽기 권한이 허용되지 않았어요.")
    token["expires_at"] = time.time() + float(token.get("expires_in", 3600)) - 60
    _save(account_id, token)


def connected(account_id):
    return _token_file(account_id).is_file()


def _access_token(account_id, http):
    try:
        token = json.loads(_token_file(account_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if token.get("expires_at", 0) > time.time():
        return token["access_token"]
    if not token.get("refresh_token"):
        return None
    response = http.post(TOKEN_URL, data={
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID, "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
        "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
    if response.status_code != 200:
        return None  # withdrawn at Google: the page offers to connect again
    fresh = response.json()
    token.update(access_token=fresh["access_token"], expires_at=time.time() + float(fresh.get("expires_in", 3600)) - 60)
    _save(account_id, token)
    return token["access_token"]


def customer_of(event):
    """A guess at the customer: the company domain of an invited guest, else the event title."""
    for attendee in event.get("attendees") or []:
        if attendee.get("self") or attendee.get("resource"):
            continue
        domain = (attendee.get("email") or "").rpartition("@")[2].lower()
        if domain and domain not in GENERIC_DOMAINS:
            name = re.sub(r"\.(co|or|ac|go)\.kr$|\.(com|net|io|ai|kr|co|org)$", "", domain).split(".")[-1]
            return name.upper() if len(name) <= 4 else name.capitalize()
    return (event.get("summary") or "").strip()[:200]


def _event(item):
    start, end = item.get("start") or {}, item.get("end") or {}
    if "dateTime" not in start:
        return None  # all-day entries are not meetings
    begins = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
    ends = datetime.fromisoformat((end.get("dateTime") or start["dateTime"]).replace("Z", "+00:00"))
    names = [(a.get("displayName") or a.get("email") or "").strip() for a in item.get("attendees") or []
             if not a.get("self") and not a.get("resource")]
    return {"id": item.get("id", ""), "title": (item.get("summary") or "(제목 없음)")[:200],
            "start": begins.timestamp(), "minutes": max(5, min(480, round((ends - begins).total_seconds() / 60))),
            "attendees": [name for name in names if name][:10], "customer": customer_of(item)}


def upcoming(account_id, http=None):
    """Today's and the next CALENDAR_DAYS days' timed events, soonest first. [] when not connected."""
    http = http or httpx.Client(timeout=15)
    access = _access_token(account_id, http)
    if not access:
        return None
    now = datetime.now(timezone.utc).astimezone()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    response = http.get(EVENTS_URL, headers={"Authorization": f"Bearer {access}"}, params={
        "timeMin": day_start.isoformat(), "timeMax": (day_start + timedelta(days=settings.CALENDAR_DAYS + 1)).isoformat(),
        "singleEvents": "true", "orderBy": "startTime", "maxResults": "50"})
    if response.status_code == 401:
        return None
    if response.status_code != 200:
        raise CalendarError("캘린더 일정을 불러오지 못했어요.")
    return [event for event in map(_event, response.json().get("items", [])) if event]


def disconnect(account_id, http=None):
    """Withdraw the grant at Google and forget the tokens."""
    path = _token_file(account_id)
    try:
        token = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        token = {}
    path.unlink(missing_ok=True)
    value = token.get("refresh_token") or token.get("access_token")
    if value:
        try:
            (http or httpx.Client(timeout=10)).post(REVOKE_URL, data={"token": value})
        except httpx.HTTPError:
            pass  # the file is gone; the person can also withdraw it in their Google account
