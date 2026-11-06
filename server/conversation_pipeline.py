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

from server import db, deck, detect, events, llm, meetings, rag, search, settings, tasks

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
    showed lately (signal ``S``), running work, answer rate."""

    def __init__(self, pages):
        self.pages = pages
        self.index = search.Index(pages) if pages else None
        self.shown = deque()        # (time, text) the page reported as on screen
        self.tasks = set()
        self.answer_times = deque()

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
        _live[key] = Live(deck.meeting_pages(account_id, meeting["deck_ids"]))
    return _live[key]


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
    """Seconds since the question ended, or None when it cannot be told. With ``clock_offset``
    (server clock minus the page's) the end is put on the server's clock, so time on the
    network counts too; without it, the time until the page sent the turn (``sent_at``, page
    clock) plus an assumed network time. A turn with neither gets no card by itself."""
    if clock_offset is not None:
        return max(0.0, time.time() - (float(t_end) + float(clock_offset)))
    if sent_at is not None:
        return max(0.0, float(sent_at) - float(t_end)) + settings.UNMEASURED_NETWORK_S
    return None


async def receive_turn(account_id, meeting_id, seq, text, t_start, t_end, rms_db=None, sent_at=None,
                       clock_offset=None):
    """Store one finished sentence. Returns False for a sequence number already stored."""
    meeting = meetings.live(account_id, meeting_id)
    text = detect.normalized(text)[:2000]
    if not text:
        return False
    state = _state(account_id, meeting)
    turn_tags = detect.tags(text, state.recent_shown())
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
    if meeting["coaching"] and state.pages:
        _maybe_answer(account_id, meeting, state, turn, forced=False, waited=_waited(t_end, sent_at, clock_offset))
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

    def store(card_id, heard_seq, verdict, lines, follow, sources, dropped):
        with db.account(account_id) as connection:
            connection.execute(
                "INSERT INTO cards(id, meeting, kind, heard_seq, verdict, lines, follow, pages, created, done, dropped)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, meeting["id"], "answer", heard_seq, verdict, json.dumps(lines, ensure_ascii=False),
                 follow, json.dumps(sources, ensure_ascii=False), time.time(), time.time(), dropped))

    async def publish(name, data):
        await hub.publish(key, name, data)

    async def run():
        context = [item for item in recent if item["seq"] <= turn["seq"]]
        card, seconds = await rag.answer(store, publish, turn["seq"], turn["text"], pages, context, deadline=deadline)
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
