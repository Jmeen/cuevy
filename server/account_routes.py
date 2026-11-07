"""Routes for signing in, the account and its settings, the notice and the calendar (01 F1,
F12). The meeting and deck routes are in app.py; both use ``account`` below.
"""

import asyncio
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from server import auth, calendar, meetings, notice, settings

router = APIRouter()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Strict):
    token: str = Field(max_length=200)


def account(request: Request):
    found = auth.account_of(request.cookies.get(settings.SESSION_COOKIE, ""))
    if found:
        return found
    raise HTTPException(401, "로그인이 필요해요.")


def _signed_in(response, account_id):
    response.set_cookie(settings.SESSION_COOKIE, auth.new_session(account_id), httponly=True, secure=True,
                        samesite="lax", max_age=settings.SESSION_DAYS * 24 * 3600)


@router.get("/v1/auth/options")
def sign_in_options():
    return {"google": auth.google_configured(), "dev": bool(settings.DEV_TOKENS), "replay": settings.TEST_TOOLS}


@router.post("/v1/login")
def login(body: Login, response: Response):
    account_id = auth.dev_login(body.token)
    if not account_id:
        raise HTTPException(401, "토큰이 맞지 않아요.")
    _signed_in(response, account_id)
    return {"account": account_id}


GOOGLE_STATE_COOKIE = "cuevy_google_state"


@router.get("/v1/auth/google/start")
def google_start():
    if not auth.google_configured():
        raise HTTPException(404, "이 서버에는 Google 로그인이 설정되지 않았어요.")
    url, state = auth.google_start()
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(GOOGLE_STATE_COOKIE, state, httponly=True, secure=True, samesite="lax", max_age=600)
    return response


@router.get("/v1/auth/google/callback")
async def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    expected = request.cookies.get(GOOGLE_STATE_COOKIE, "")
    target, account_id = "/?login=denied", None
    if not error and code and expected and secrets.compare_digest(expected, state):
        try:
            account_id = await asyncio.to_thread(auth.google_finish, code)
            target = "/"
        except auth.AuthError:
            target = "/?login=refused"
    response = RedirectResponse(target, status_code=302)
    response.delete_cookie(GOOGLE_STATE_COOKIE)
    if account_id:
        _signed_in(response, account_id)
    return response


@router.post("/v1/logout", status_code=204)
def logout(request: Request, response: Response):
    auth.end_session(request.cookies.get(settings.SESSION_COOKIE, ""))
    response.delete_cookie(settings.SESSION_COOKIE)


@router.get("/v1/me")
def me(account_id: str = Depends(account)):
    found = auth.info(account_id) or {}
    return {"account": account_id, "email": found.get("email"), "retention_days": found.get("retention_days"),
            "theme": found.get("theme") or "",
            "minutes_used": round(meetings.minutes_this_month(account_id)),
            "minutes_limit": meetings.minutes_limit(account_id), "calendar": calendar.configured()}


class AccountSettings(Strict):
    retention_days: int | None = None
    theme: Literal["", "light", "dark"] | None = None


@router.post("/v1/settings", status_code=204)
def account_settings(body: AccountSettings, account_id: str = Depends(account)):
    # Each setting changes only when it is sent (a null retention means "until I delete").
    if "retention_days" in body.model_fields_set:
        try:
            auth.set_retention(account_id, body.retention_days)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    if body.theme is not None:
        auth.set_theme(account_id, body.theme)


@router.delete("/v1/account", status_code=204)
async def delete_account(response: Response, account_id: str = Depends(account)):
    await asyncio.to_thread(auth.delete_account, account_id)
    response.delete_cookie(settings.SESSION_COOKIE)


@router.get("/v1/notice")
def notice_text():
    return notice.current()


CALENDAR_STATE_COOKIE = "cuevy_calendar_state"


@router.get("/v1/calendar")
async def calendar_events(account_id: str = Depends(account)):
    """Whether the calendar can be and is connected, and the coming events when it is."""
    if not calendar.configured():
        return {"configured": False, "connected": False, "events": None}
    try:
        events_ = await asyncio.to_thread(calendar.upcoming, account_id)
    except calendar.CalendarError as exc:
        return {"configured": True, "connected": True, "events": None, "error": str(exc)}
    return {"configured": True, "connected": events_ is not None, "events": events_}


@router.get("/v1/calendar/connect")
def calendar_connect(account_id: str = Depends(account)):
    if not calendar.configured():
        raise HTTPException(404, "이 서버에는 캘린더 연결이 설정되지 않았어요.")
    url, state = calendar.start()
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(CALENDAR_STATE_COOKIE, state, httponly=True, secure=True, samesite="lax", max_age=600)
    return response


@router.get("/v1/calendar/callback")
async def calendar_callback(request: Request, code: str = "", state: str = "", error: str = "",
                            account_id: str = Depends(account)):
    """Google sends the browser back here. The state must be the one this browser was given."""
    expected = request.cookies.get(CALENDAR_STATE_COOKIE, "")
    if error or not code or not expected or not secrets.compare_digest(expected, state):
        outcome = "calendar=denied"
    else:
        try:
            await asyncio.to_thread(calendar.finish, account_id, code)
            outcome = "calendar=connected"
        except calendar.CalendarError:
            outcome = "calendar=failed"
    response = RedirectResponse(f"/?{outcome}", status_code=302)
    response.delete_cookie(CALENDAR_STATE_COOKIE)
    return response


@router.post("/v1/calendar/disconnect", status_code=204)
async def calendar_disconnect(account_id: str = Depends(account)):
    await asyncio.to_thread(calendar.disconnect, account_id)
