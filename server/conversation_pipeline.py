"""Where a finished sentence enters (02 4.2 핵심 경로): store, tag, translate if asked, and
start an answer card if it is a customer question the knowledge may answer. Everything the
screen needs goes out as events through ``hub`` (the SSE stream in app.py).

Turns are written to the account database the moment they arrive, so a server restart loses
no transcript. Model work runs as tasks; a slow card never holds up the next sentence.
"""

import asyncio
import json
import time
from collections import defaultdict, deque

from server import answer_tracking, coach, db, deck, detect, events, llm, meetings, rag, search, settings, tasks

QUEUE_SIZE = 500


class Hub:
    """Subscribers (one queue per open page) of each meeting. A page too slow to keep up gets
    its queue emptied and one ``resync`` event: it reloads the snapshot instead of missing
    events without knowing."""

    def __init__(self):
        self._queues = defaultdict(set)

    def subscribe(self, key):
        queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._queues[key].add(queue)
        return queue

    def unsubscribe(self, key, queue):
        self._queues[key].discard(queue)
        if not self._queues[key]:
            del self._queues[key]

    async def publish(self, key, name, data):
        for queue in list(self._queues.get(key, ())):
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(("resync", {}))
                continue
            queue.put_nowait((name, data))


hub = Hub()


class Live:
    """In-memory helpers of a meeting in progress: pages and their index, what the screen
    showed lately (signal ``S``), running work, answer rate, when goals were last tracked and
    the next-question coach."""

    def __init__(self, pages, planned_end=None):
        self.pages = pages
        self.index = search.Index(pages) if pages else None
        self.deck_trigrams = detect.deck_grams(pages)
        self.shown = deque()        # (time, text) the page reported as on screen
        self.tasks = set()
        self.answer_times = deque()
        self.coach = coach.Coach(planned_end)
        self.last_track = time.monotonic()  # of the last track call; the start counts as one
        self.tracked_seq = 0        # turns up to this one were in a track call
        self.track_times = deque()
        self.tracking = False
        self.lull_at = None         # monotonic time the room counts as quiet, while a waiter runs

    def run(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def recent_shown(self):
        cutoff = time.time() - settings.SHOWN_WINDOW_S
        while self.shown and self.shown[0][0] < cutoff:
            self.shown.popleft()
        return [text for _, text in self.shown]


_live = {}


def _state(account_id, meeting):
    key = (account_id, meeting["id"])
    if key not in _live:
        planned_end = meeting["started"] + 60 * meeting.get("planned_minutes", 60)
        _live[key] = Live(deck.meeting_pages(account_id, meeting["deck_ids"]), planned_end)
    return _live[key]


def suggestion(account_id, meeting_id):
    state = _live.get((account_id, meeting_id))
    return state.coach.current if state else None


def close(account_id, meeting_id):
    state = _live.pop((account_id, meeting_id), None)
    if state:
        for task in list(state.tasks):
            task.cancel()


def shown(account_id, meeting_id, texts):
    """The page reports card lines it actually put on screen (only those count for ``S``)."""
    state = _state(account_id, meetings.live(account_id, meeting_id))
    now = time.time()
    for text in texts:
        if text and text != rag.NONE_LINE:
            state.shown.append((now, str(text)[:300]))
    while len(state.shown) > 200:
        state.shown.popleft()


def _recent(account_id, meeting_id, limit=8):
    with db.account(account_id) as connection:
        rows = db.rows(connection.execute(
            "SELECT seq, text, tags, lang FROM turns WHERE meeting = ? ORDER BY seq DESC LIMIT ?", (meeting_id, limit)))
    return rows[::-1]


def _waited(t_end, sent_at, clock_offset):
    """Seconds since the question ended, on the server's clock, or None when it cannot be
    told. ``clock_offset`` (server clock minus the page's) puts the end on the server's clock,
    so time on the network counts. Without it no bound holds (an assumed network time did not:
    a request 10 s on the way still looked fresh), so the turn gets no card by itself; a tap
    still asks. ``sent_at`` is kept for the record only."""
    if clock_offset is None:
        return None
    return max(0.0, time.time() - (float(t_end) + float(clock_offset)))


async def receive_turn(account_id, meeting_id, seq, text, t_start, t_end, rms_db=None, sent_at=None,
                       clock_offset=None):
    """Store one finished sentence. Returns False for a sequence number already stored."""
    meeting = meetings.live(account_id, meeting_id)
    text = detect.normalized(text)[:2000]
    if not text:
        return False
    state = _state(account_id, meeting)
    goals = answer_tracking.load(account_id, meeting_id)
    with db.account(account_id) as connection:
        earlier_rms = [row[0] for row in connection.execute("SELECT rms_db FROM turns WHERE meeting = ?", (meeting_id,))] \
            if settings.NEAR_VOICE else ()
    turn_tags, asked = detect.tags(text, state.recent_shown(), goals, state.deck_trigrams, rms_db, earlier_rms)
    lang = detect.language(text)
    with db.account(account_id) as connection:
        stored = connection.execute(
            "INSERT OR IGNORE INTO turns(meeting, seq, t_start, t_end, text, lang, rms_db, tags, received)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (meeting_id, int(seq), float(t_start), float(t_end), text, lang, rms_db, "".join(turn_tags), time.time()))
    if not stored.rowcount:
        return False
    turn = {"seq": int(seq), "t_start": t_start, "t_end": t_end, "text": text, "lang": lang, "tags": "".join(turn_tags)}
    await hub.publish((account_id, meeting_id), "turn", turn)
    if meeting["translate"]:
        state.run(_translate(account_id, meeting, turn))
    if not meeting["coaching"]:
        return True
    # The seller asked a goal question, or said the suggested one: mark it asked ("질문함").
    said = state.coach.heard(text)
    if said and said not in asked:
        asked.append(said)
    if asked:
        answer_tracking.mark_asked(account_id, meeting_id, asked, turn["seq"])
        await _publish_board(account_id, meeting_id)
    if said:
        await hub.publish((account_id, meeting_id), "suggest", {})
    if state.pages:
        _maybe_answer(account_id, meeting, state, turn, forced=False, waited=_waited(t_end, sent_at, clock_offset))
    _schedule_track(account_id, meeting_id, state)
    await _emphasis(account_id, meeting_id, state)
    return True


async def _publish_board(account_id, meeting_id, goals=None):
    goals = goals if goals is not None else answer_tracking.load(account_id, meeting_id)
    await hub.publish((account_id, meeting_id), "board", {"goals": goals, "gauge": answer_tracking.gauge(goals)})


async def goals_edited(account_id, meeting_id):
    """The person corrected the board: show it, and drop a suggestion for a goal now settled."""
    goals = answer_tracking.load(account_id, meeting_id)
    await _publish_board(account_id, meeting_id, goals)
    state = _live.get((account_id, meeting_id))
    if state and state.coach.settle(goals):
        await hub.publish((account_id, meeting_id), "suggest", {})


async def _emphasis(account_id, meeting_id, state):
    suggestion_ = state.coach.emphasis(answer_tracking.load(account_id, meeting_id), time.time())
    if suggestion_:
        await hub.publish((account_id, meeting_id), "suggest", suggestion_)


def _schedule_track(account_id, meeting_id, state):
    """``track`` runs 45 s after the last call at the latest, or once the room has been quiet
    for 8 s (a customer's answer ended, or nobody spoke), whichever comes first (02 5.4)."""
    if time.monotonic() - state.last_track >= settings.TRACK_EVERY_S:
        state.run(_track(account_id, meeting_id, state))
        return
    waiting = state.lull_at is not None
    state.lull_at = time.monotonic() + settings.TRACK_LULL_S
    if not waiting:
        state.run(_after_lull(account_id, meeting_id, state))


async def _after_lull(account_id, meeting_id, state):
    def due():  # quiet long enough, and not too soon after the last call
        return max(state.lull_at, state.last_track + settings.TRACK_MIN_GAP_S)
    while state.lull_at is not None and time.monotonic() < due():
        await asyncio.sleep(max(0.01, due() - time.monotonic()))
    state.lull_at = None
    await _track(account_id, meeting_id, state)


async def _track(account_id, meeting_id, state):
    now = time.monotonic()
    if state.tracking or now - state.last_track < settings.TRACK_MIN_GAP_S:
        return
    while state.track_times and now - state.track_times[0] > 3600:
        state.track_times.popleft()
    if len(state.track_times) >= settings.TRACKS_PER_HOUR:
        events.record(account_id, meeting_id, "track_rate_limited", 1)
        return
    try:
        meeting = meetings.live(account_id, meeting_id)
    except meetings.NotFound:
        return
    if not meeting["coaching"]:
        return
    with db.account(account_id) as connection:
        new = db.rows(connection.execute("SELECT seq, t_start, text, tags, translation FROM turns WHERE meeting = ? AND seq > ?"
                                         " ORDER BY seq", (meeting_id, state.tracked_seq)))
        if not new:
            return
        window = db.rows(connection.execute(
            "SELECT seq, t_start, text, tags, translation FROM turns WHERE meeting = ? AND seq <= ? AND t_start >= ? ORDER BY seq",
            (meeting_id, state.tracked_seq, new[0]["t_start"] - settings.TRACK_OVERLAP_S))) + new
    state.tracking, state.last_track = True, now
    state.track_times.append(now)
    started = time.monotonic()
    try:
        goals = answer_tracking.load(account_id, meeting_id)
        reply = answer_tracking.parse(await llm.complete(tasks.track(goals, window, new[0]["seq"]), 800))
        state.tracked_seq = new[-1]["seq"]
        changed, dropped = answer_tracking.apply(account_id, meeting_id, reply.get("goals"), window)
        events.record(account_id, meeting_id, "track_s", time.monotonic() - started)
        if dropped:
            for reason in dropped:  # by reason, to see which check refuses (e.g. track_dropped_echoed_number)
                events.record(account_id, meeting_id, f"track_dropped_{reason}", 1)
        goals = answer_tracking.load(account_id, meeting_id)
        if changed:
            await _publish_board(account_id, meeting_id, goals)
        if state.coach.settle(goals):
            await hub.publish((account_id, meeting_id), "suggest", {})
        offered = state.coach.offer(reply.get("next"), goals, time.time())
        if offered:
            await hub.publish((account_id, meeting_id), "suggest", offered)
    except Exception:  # noqa: BLE001 - the board keeps its last state; the next call tries again
        events.record(account_id, meeting_id, "track_failed", 1)
    finally:
        state.tracking = False


_finishing = set()


def finish(account_id, meeting_id):
    """After the end: ``wrapup`` judges every goal again on the whole transcript (02 5.4). It
    runs apart from the meeting's live work, which the end has cancelled."""
    task = asyncio.get_running_loop().create_task(wrapup(account_id, meeting_id))
    _finishing.add(task)
    task.add_done_callback(_finishing.discard)
    return task


async def wrapup(account_id, meeting_id):
    meeting = meetings.get(account_id, meeting_id)
    if not meeting["coaching"]:
        return False  # a lite meeting makes its result only on request (S4)
    goals = answer_tracking.load(account_id, meeting_id)
    with db.account(account_id) as connection:
        turns = db.rows(connection.execute("SELECT seq, t_start, text, tags, translation FROM turns WHERE meeting = ? ORDER BY seq",
                                           (meeting_id,)))
    if not goals or not turns:
        return False
    started = time.monotonic()
    try:
        reply = answer_tracking.parse(await llm.complete(tasks.wrapup(goals, turns), 1500))
    except Exception:  # noqa: BLE001 - the meeting's own judgement stays
        events.record(account_id, meeting_id, "wrapup_failed", 1)
        return False
    answer_tracking.apply(account_id, meeting_id, reply.get("goals"), turns, final=True)
    answer_tracking.store_next_questions(account_id, meeting_id, reply.get("next_questions"))
    events.record(account_id, meeting_id, "wrapup_s", time.monotonic() - started)
    await _publish_board(account_id, meeting_id)
    return True


async def ask(account_id, meeting_id, seq):
    """The person tapped a caption: find an answer for that sentence whatever the filters said.
    Not in a lite (전사만) meeting: coaching is off there, cards included."""
    meeting = meetings.live(account_id, meeting_id)
    if not meeting["coaching"]:
        return False
    with db.account(account_id) as connection:
        row = connection.execute("SELECT seq, text, tags, lang FROM turns WHERE meeting = ? AND seq = ?",
                                 (meeting_id, int(seq))).fetchone()
    if not row:
        raise meetings.NotFound(seq)
    state = _state(account_id, meeting)
    if not state.pages:
        return False
    return _maybe_answer(account_id, meeting, state, dict(row), forced=True, waited=0.0)


def _maybe_answer(account_id, meeting, state, turn, forced, waited):
    recent = _recent(account_id, meeting["id"])
    previous = next((item["text"] for item in reversed(recent) if item["seq"] < turn["seq"]), "")
    pages, best = search.context_pages(state.pages, turn["text"], previous, state.index)
    if not forced and not detect.answer_candidate(turn["text"], turn["tags"], best):
        return False
    if waited is None:  # when the question ended is unknown: only a tap asks
        events.record(account_id, meeting["id"], "answer_untimed", 1)
        return False
    deadline = settings.CARD_DEADLINE_S - waited
    if deadline <= 0:  # the question ended more than 8 s ago: too late to show anything
        events.record(account_id, meeting["id"], "answer_too_late", waited)
        return False
    now = time.monotonic()
    while state.answer_times and now - state.answer_times[0] > 60:
        state.answer_times.popleft()
    if not forced and len(state.answer_times) >= settings.ANSWERS_PER_MINUTE:
        events.record(account_id, meeting["id"], "answer_rate_limited", 1)
        return False
    state.answer_times.append(now)
    key = (account_id, meeting["id"])

    def store(card_id, heard_seq, verdict, lines, follow, sources, dropped, refused=""):
        with db.account(account_id) as connection:
            connection.execute(
                "INSERT INTO cards(id, meeting, kind, heard_seq, verdict, lines, follow, pages, created, done, dropped,"
                " refused) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, meeting["id"], "answer", heard_seq, verdict, json.dumps(lines, ensure_ascii=False),
                 follow, json.dumps(sources, ensure_ascii=False), time.time(), time.time(), dropped, refused))

    async def publish(name, data):
        await hub.publish(key, name, data)

    pending = [f"{goal['label']}: {goal['question']}" for goal in answer_tracking.load(account_id, meeting["id"])
               if goal["status"] != "secured"]

    async def run():
        context = [item for item in recent if item["seq"] <= turn["seq"]]
        card, seconds = await rag.answer(store, publish, turn["seq"], turn["text"], pages, context, pending,
                                         deadline=deadline)
        events.record(account_id, meeting["id"], f"answer_{card.verdict or 'failed'}_s", seconds)

    state.run(run())
    return True


async def _translate(account_id, meeting, turn):
    source = turn["lang"]
    if source == "und":
        return
    target = "ko" if source != "ko" else meeting["language"]
    if target == source:
        return
    context = " / ".join(item["text"] for item in _recent(account_id, meeting["id"], settings.TRANSLATE_CONTEXT_TURNS + 1)
                         if item["seq"] < turn["seq"])
    started = time.monotonic()
    try:
        text = await asyncio.wait_for(llm.complete(tasks.translate(turn["text"], source, target, context), 200),
                                      settings.TRANSLATE_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - the original stays on screen; the gap is counted
        events.record(account_id, meeting["id"], "translate_failed", 1)
        return
    text = detect.normalized(text)[:2000]
    if not text:
        return
    with db.account(account_id) as connection:
        connection.execute("UPDATE turns SET translation = ?, translation_lang = ? WHERE meeting = ? AND seq = ?",
                           (text, target, meeting["id"], turn["seq"]))
    events.record(account_id, meeting["id"], "translate_s", time.monotonic() - started)
    await hub.publish((account_id, meeting["id"]), "translation", {"seq": turn["seq"], "text": text, "lang": target})
