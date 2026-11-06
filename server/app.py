"""HTTP routes, the session cookie and the event stream. Logic lives in the modules; this file
only turns requests into calls and errors into status codes.

Run: ``python -m uvicorn server.app:app --port 8000``
"""

import asyncio
import hashlib
import json
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from server import conversation_pipeline as pipeline
from server import answer_tracking, calendar, db, deck, events, meetings, settings, tokens, training

HEARTBEAT_S = 15


@asynccontextmanager
async def lifespan(_app):
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def revalidate_web_files(request: Request, call_next):
    """The page's own files are checked again on every load (ETag, so usually a 304): a new
    version reaches every open browser instead of a cached old module next to a new server."""
    response = await call_next(request)
    if not request.url.path.startswith("/v1/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-cache"
    return response


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Strict):
    token: str = Field(max_length=200)


class GoalIn(Strict):
    label: str = Field(default="", max_length=40)
    question: str = Field(default="", max_length=120)
    done_when: str = Field(default="", max_length=120)


class GoalEdit(Strict):
    status: str | None = Field(default=None, pattern="^(open|partial|secured)$")
    summary: str | None = Field(default=None, max_length=80)


class NewMeeting(Strict):
    goals: list[GoalIn] = Field(default_factory=list, max_length=settings.MAX_GOALS)
    planned_minutes: int = Field(default=60, ge=5, le=480)
    customer: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=200)
    language: str = "ko"
    translate: bool = False
    coaching: bool = True
    deck_ids: list[str] = Field(default_factory=list, max_length=10)
    calendar_event_id: str = Field(default="", max_length=200)
    notice_ok: bool = False


class Turn(Strict):
    seq: int = Field(ge=0)
    text: str = Field(max_length=4000)
    t_start: float
    t_end: float
    rms_db: float | None = None
    sent_at: float | None = None
    clock_offset: float | None = Field(default=None, ge=-86400, le=86400)


class Shown(Strict):
    texts: list[str] = Field(max_length=10)


class Ask(Strict):
    seq: int = Field(ge=0)


class Switches(Strict):
    translate: bool | None = None
    coaching: bool | None = None


class Note(Strict):
    t: float
    text: str = Field(min_length=1, max_length=2000)


class Event(Strict):
    name: str = Field(max_length=64)
    value: float


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def account(request: Request):
    token = request.cookies.get(settings.SESSION_COOKIE, "")
    if token:
        oldest = time.time() - settings.SESSION_DAYS * 24 * 3600
        with db.control() as connection:
            connection.execute("DELETE FROM sessions WHERE created < ?", (oldest,))
            row = connection.execute("SELECT account FROM sessions WHERE token_hash = ?", (_hash(token),)).fetchone()
        if row:
            return row["account"]
    raise HTTPException(401, "로그인이 필요해요.")


@app.exception_handler(meetings.NotFound)
async def _not_found(_request, _exc):
    return JSONResponse({"detail": "찾을 수 없어요."}, status_code=404)


@app.exception_handler(deck.DeckError)
async def _deck_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.post("/v1/login")
def login(body: Login, response: Response):
    given = body.token.encode()
    account_id = next((value for key, value in settings.DEV_TOKENS.items()
                       if secrets.compare_digest(key.encode(), given)), None)
    if not account_id:
        raise HTTPException(401, "토큰이 맞지 않아요.")
    db.account_dir(account_id)  # validates the id
    session = secrets.token_urlsafe(32)
    with db.control() as connection:
        connection.execute("INSERT OR IGNORE INTO accounts(id, created) VALUES (?, ?)", (account_id, time.time()))
        connection.execute("INSERT INTO sessions(token_hash, account, created) VALUES (?,?,?)",
                           (_hash(session), account_id, time.time()))
    response.set_cookie(settings.SESSION_COOKIE, session, httponly=True, secure=True, samesite="lax",
                        max_age=settings.SESSION_DAYS * 24 * 3600)
    return {"account": account_id}


@app.get("/v1/time")
def server_time():
    """The server's clock, for the page to measure the offset of its own."""
    return {"now": time.time()}


@app.get("/v1/me")
def me(account_id: str = Depends(account)):
    return {"account": account_id}


CALENDAR_STATE_COOKIE = "cuevy_calendar_state"


@app.get("/v1/calendar")
async def calendar_events(account_id: str = Depends(account)):
    """Whether the calendar can be and is connected, and the coming events when it is."""
    if not calendar.configured():
        return {"configured": False, "connected": False, "events": None}
    try:
        events_ = await asyncio.to_thread(calendar.upcoming, account_id)
    except calendar.CalendarError as exc:
        return {"configured": True, "connected": True, "events": None, "error": str(exc)}
    return {"configured": True, "connected": events_ is not None, "events": events_}


@app.get("/v1/calendar/connect")
def calendar_connect(account_id: str = Depends(account)):
    if not calendar.configured():
        raise HTTPException(404, "이 서버에는 캘린더 연결이 설정되지 않았어요.")
    url, state = calendar.start()
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(CALENDAR_STATE_COOKIE, state, httponly=True, secure=True, samesite="lax", max_age=600)
    return response


@app.get("/v1/calendar/callback")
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


@app.post("/v1/calendar/disconnect", status_code=204)
async def calendar_disconnect(account_id: str = Depends(account)):
    await asyncio.to_thread(calendar.disconnect, account_id)


@app.put("/v1/decks")
async def upload_deck(request: Request, name: str = "deck.pdf", account_id: str = Depends(account)):
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > settings.MAX_DECK_BYTES:
        raise deck.DeckError("50MB 이하 파일만 올릴 수 있어요.")
    data = bytearray()
    async for piece in request.stream():  # stop at the limit, not after reading everything
        data += piece
        if len(data) > settings.MAX_DECK_BYTES:
            raise deck.DeckError("50MB 이하 파일만 올릴 수 있어요.")
    deck_id, new = await asyncio.to_thread(deck.add, account_id, name, bytes(data))
    if new:  # page_read and the brief run after the answer; the page shows "읽는 중" meanwhile
        task = asyncio.get_running_loop().create_task(training.prepare(account_id, deck_id, bytes(data)))
        _background.add(task)
        task.add_done_callback(_background.discard)
    return {"id": deck_id}


_background = set()


@app.get("/v1/decks/{deck_id}/file")
def deck_file(deck_id: str, account_id: str = Depends(account)):
    path = deck.file(account_id, deck_id)
    if path is None:
        raise meetings.NotFound(deck_id)
    return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "private, no-store"})


@app.get("/v1/decks")
def decks(account_id: str = Depends(account)):
    return deck.listing(account_id)


@app.delete("/v1/decks/{deck_id}", status_code=204)
def delete_deck(deck_id: str, account_id: str = Depends(account)):
    if not deck.delete(account_id, deck_id):
        raise meetings.NotFound(deck_id)


@app.get("/v1/goals/default")
def default_goals(account_id: str = Depends(account)):
    """The set a meeting gets when no goals are given (01 2.1), to start the editor from."""
    return answer_tracking.normalize_goals([])


@app.get("/v1/goals/suggested")
def suggested_goals(customer: str = "", decks: str = "", account_id: str = Depends(account)):
    """Goals to start the editor from: last meeting's unanswered ones with this customer, the
    brief's, then the default set."""
    return training.suggested_goals(account_id, customer[:200], [d for d in decks.split(",") if d][:10])


@app.post("/v1/meetings")
def new_meeting(body: NewMeeting, account_id: str = Depends(account)):
    try:
        return {"id": meetings.create(account_id, **body.model_dump())}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/v1/meetings/{meeting_id}")
def meeting(meeting_id: str, account_id: str = Depends(account)):
    return {**meetings.snapshot(account_id, meeting_id), "suggestion": pipeline.suggestion(account_id, meeting_id)}


@app.post("/v1/meetings/{meeting_id}/goals/{goal_id}", status_code=204)
async def edit_goal(meeting_id: str, goal_id: str, body: GoalEdit, account_id: str = Depends(account)):
    meetings.get(account_id, meeting_id)
    if not answer_tracking.edit(account_id, meeting_id, goal_id, body.status, body.summary):
        raise meetings.NotFound(goal_id)
    await pipeline.goals_edited(account_id, meeting_id)


@app.post("/v1/meetings/{meeting_id}/token")
async def live_token(meeting_id: str, account_id: str = Depends(account)):
    found = meetings.live(account_id, meeting_id)
    try:
        return await tokens.issue(found["language"])
    except RuntimeError as exc:
        raise HTTPException(503, f"전사를 시작할 수 없어요: {exc}") from None


@app.post("/v1/meetings/{meeting_id}/turns", status_code=204)
async def turn(meeting_id: str, body: Turn, account_id: str = Depends(account)):
    await pipeline.receive_turn(account_id, meeting_id, body.seq, body.text, body.t_start, body.t_end,
                                body.rms_db, body.sent_at, body.clock_offset)


@app.post("/v1/meetings/{meeting_id}/shown", status_code=204)
def shown(meeting_id: str, body: Shown, account_id: str = Depends(account)):
    pipeline.shown(account_id, meeting_id, body.texts)


@app.post("/v1/meetings/{meeting_id}/ask")
async def ask(meeting_id: str, body: Ask, account_id: str = Depends(account)):
    return {"started": await pipeline.ask(account_id, meeting_id, body.seq)}


@app.post("/v1/meetings/{meeting_id}/switches", status_code=204)
def switches(meeting_id: str, body: Switches, account_id: str = Depends(account)):
    meetings.update(account_id, meeting_id, **{k: v for k, v in body.model_dump().items() if v is not None})


@app.post("/v1/meetings/{meeting_id}/notes", status_code=204)
def note(meeting_id: str, body: Note, account_id: str = Depends(account)):
    meetings.add_note(account_id, meeting_id, body.t, body.text)


@app.post("/v1/meetings/{meeting_id}/events", status_code=204)
def event(meeting_id: str, body: Event, account_id: str = Depends(account)):
    meetings.get(account_id, meeting_id)
    try:
        events.record(account_id, meeting_id, body.name, body.value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/v1/meetings/{meeting_id}/end", status_code=204)
async def end(meeting_id: str, account_id: str = Depends(account)):
    meetings.end(account_id, meeting_id)
    pipeline.close(account_id, meeting_id)
    pipeline.finish(account_id, meeting_id)


@app.delete("/v1/meetings/{meeting_id}", status_code=204)
def delete_meeting(meeting_id: str, account_id: str = Depends(account)):
    pipeline.close(account_id, meeting_id)
    meetings.delete(account_id, meeting_id)


@app.get("/v1/meetings/{meeting_id}/stream")
async def stream(meeting_id: str, request: Request, account_id: str = Depends(account)):
    meetings.get(account_id, meeting_id)
    key = (account_id, meeting_id)
    queue = pipeline.hub.subscribe(key)

    async def body():
        try:
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                try:
                    name, data = await asyncio.wait_for(queue.get(), HEARTBEAT_S)
                except asyncio.TimeoutError:
                    yield ": alive\n\n"
                    continue
                yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        finally:
            pipeline.hub.unsubscribe(key, queue)

    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/")
def index():
    return FileResponse(settings.WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=settings.WEB_DIR), name="web")
