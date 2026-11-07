"""HTTP routes of meetings and decks, and the event stream (sign-in and account routes are in
account_routes.py). Logic lives in the modules; this file
only turns requests into calls and errors into status codes.

Run: ``python -m uvicorn server.app:app --port 8000``
"""

import asyncio
import json
import logging
import mimetypes
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from server import answer_tracking, db, deck, events, meetings, settings, tokens, training
from server import conversation_pipeline as pipeline
from server.account_routes import Strict, account
from server.account_routes import router as account_router

HEARTBEAT_S = 15


async def _purge_every_hour():
    """Accounts that chose 30, 90 or 365 days lose ended meetings older than that (01 N3)."""
    while True:
        with db.control() as connection:
            chosen = [(row["id"], row["retention_days"]) for row in connection.execute(
                "SELECT id, retention_days FROM accounts WHERE retention_days IS NOT NULL")]
        for account_id, days in chosen:
            try:
                await asyncio.to_thread(meetings.purge, account_id, days)
            except Exception:  # noqa: BLE001 - one account's failure does not stop the others
                logging.getLogger(__name__).warning("purge failed for an account")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_app):
    if settings.PUBLIC and settings.DEV_TOKENS:
        raise RuntimeError("CUEVY_DEV_TOKENS must be empty on a public (https) server")
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    purging = asyncio.create_task(_purge_every_hour())
    yield
    purging.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# The page loads only its own files and talks only to this server and Gemini Live (02 9).
CONTENT_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
                  "media-src 'self' blob:; worker-src 'self' blob:; "
                  "connect-src 'self' wss://generativelanguage.googleapis.com; object-src 'none'; "
                  "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
SECURITY_HEADERS = {"Content-Security-Policy": CONTENT_POLICY, "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "same-origin", "Permissions-Policy": "microphone=(self), camera=()"}
QUIET_PATHS = {"/v1/health", "/v1/time"}
mimetypes.add_type("font/woff2", ".woff2")  # not in every system's table (Windows)
_requests = logging.getLogger("uvicorn.error")  # uvicorn's own handler; its access log is off


@app.middleware("http")
async def web_headers(request: Request, call_next):
    """Security headers on everything. The page's own files are checked again on every load
    (ETag, so usually a 304): a new version reaches every open browser instead of a cached old
    module next to a new server."""
    started = time.perf_counter()
    response = await call_next(request)
    if request.url.path.startswith("/v1/") and request.url.path not in QUIET_PATHS:
        # Method, path (ids only) and status: never a query string, a body or a header (02 9).
        _requests.info("%s %s %d %.0fms", request.method, request.url.path, response.status_code,
                       (time.perf_counter() - started) * 1000)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.path.startswith("/fonts/"):  # versioned in the file name
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif not request.url.path.startswith("/v1/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-cache"
    return response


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


app.include_router(account_router)


@app.exception_handler(meetings.NotFound)
async def _not_found(_request, _exc):
    return JSONResponse({"detail": "찾을 수 없어요."}, status_code=404)


@app.exception_handler(deck.DeckError)
async def _deck_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.get("/v1/health")
def health():
    """For the container's health check and the update script: the data disk answers."""
    with db.control() as connection:
        connection.execute("SELECT 1")
    return {"ok": True}


@app.get("/v1/time")
def server_time():
    """The server's clock, for the page to measure the offset of its own."""
    return {"now": time.time()}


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


@app.get("/v1/meetings")
def meeting_list(account_id: str = Depends(account)):
    return meetings.listing(account_id)


class Result(Strict):
    goals: list[GoalIn] = Field(default_factory=list, max_length=settings.MAX_GOALS)


@app.post("/v1/meetings/{meeting_id}/result")
async def make_result(meeting_id: str, body: Result, account_id: str = Depends(account)):
    """[결과 만들기] after a meeting: these goals judged on the whole transcript (01 2.3)."""
    if meetings.get(account_id, meeting_id)["status"] == "live":
        raise HTTPException(409, "미팅을 끝낸 뒤에 결과를 만들 수 있어요.")
    meetings.replace_goals(account_id, meeting_id, [goal.model_dump() for goal in body.goals])
    made = await answer_tracking.wrapup(account_id, meeting_id)
    return {"made": made, **meetings.snapshot(account_id, meeting_id)}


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
    refused = meetings.may_listen(account_id, meeting_id)
    if refused:
        raise HTTPException(429, refused)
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
