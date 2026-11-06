"""Meeting lifecycle, goal items, notes and the snapshot a reopened page loads. The result
screen and Markdown export come in S4."""

import json
import time
import uuid

from server import answer_tracking, db, notice, settings


class NotFound(LookupError):
    pass


def create(account_id, customer="", title="", language="ko", translate=False, coaching=True,
           deck_ids=(), notice_ok=False, goals=(), planned_minutes=60, calendar_event_id=""):
    if not notice_ok:
        raise ValueError("참석자에게 큐비 사용을 알렸는지 확인해 주세요.")
    if language not in settings.LANGUAGE_CODES:
        raise ValueError("지원하지 않는 미팅 언어예요.")
    meeting_id = uuid.uuid4().hex[:12]
    now = time.time()
    items = answer_tracking.normalize_goals(goals)  # none given: the default five (01 F4)
    with db.account(account_id) as connection:
        known = {row["id"] for row in connection.execute("SELECT id FROM decks")}
        decks = [deck for deck in deck_ids if deck in known]
        connection.execute(
            "INSERT INTO meetings(id, customer, title, language, translate, coaching, deck_ids, started, status,"
            " planned_minutes, calendar_event_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (meeting_id, customer[:200], title[:200], language, int(bool(translate) and language != "ko"),
             int(bool(coaching)), json.dumps(decks), now, "live", max(5, min(int(planned_minutes), 480)),
             str(calendar_event_id)[:200]))
        answer_tracking.create(connection, meeting_id, items)
        answer_tracking.create_keypoints(connection, meeting_id, decks)
    with db.control() as connection:
        connection.execute("INSERT INTO notice_acceptances(account, meeting, version, at) VALUES (?,?,?,?)",
                           (account_id, meeting_id, notice.VERSION, now))
    return meeting_id


def get(account_id, meeting_id):
    with db.account(account_id) as connection:
        row = connection.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if not row:
        raise NotFound(meeting_id)
    meeting = dict(row)
    meeting["deck_ids"] = json.loads(meeting["deck_ids"])
    meeting["translate"], meeting["coaching"] = bool(meeting["translate"]), bool(meeting["coaching"])
    return meeting


def live(account_id, meeting_id):
    meeting = get(account_id, meeting_id)
    if meeting["status"] != "live":
        raise NotFound(meeting_id)
    return meeting


def update(account_id, meeting_id, **values):
    allowed = {key: int(bool(value)) for key, value in values.items() if key in {"translate", "coaching"}}
    if not allowed:
        return
    live(account_id, meeting_id)
    with db.account(account_id) as connection:
        for key, value in allowed.items():
            connection.execute(f"UPDATE meetings SET {key} = ? WHERE id = ?", (value, meeting_id))


def end(account_id, meeting_id):
    live(account_id, meeting_id)
    with db.account(account_id) as connection:
        connection.execute("UPDATE meetings SET status = 'ended', ended = ? WHERE id = ?", (time.time(), meeting_id))


def add_note(account_id, meeting_id, t, text):
    live(account_id, meeting_id)
    with db.account(account_id) as connection:
        connection.execute("INSERT INTO notes(meeting, t, text) VALUES (?,?,?)", (meeting_id, float(t), text[:2000]))


def snapshot(account_id, meeting_id):
    meeting = get(account_id, meeting_id)
    with db.account(account_id) as connection:
        turns = db.rows(connection.execute(
            "SELECT seq, t_start, t_end, text, lang, tags, translation, translation_lang FROM turns"
            " WHERE meeting = ? ORDER BY seq", (meeting_id,)))
        cards = db.rows(connection.execute(
            "SELECT id, heard_seq, verdict, lines, follow, pages, created, dropped FROM cards"
            " WHERE meeting = ? ORDER BY created", (meeting_id,)))
        notes = db.rows(connection.execute("SELECT t, text FROM notes WHERE meeting = ? ORDER BY t", (meeting_id,)))
    for card in cards:
        card["lines"], card["pages"] = json.loads(card["lines"]), json.loads(card["pages"])
    goals = answer_tracking.load(account_id, meeting_id)
    return {"meeting": meeting, "turns": turns, "cards": cards, "notes": notes, "goals": goals,
            "gauge": answer_tracking.gauge(goals), "keypoints": answer_tracking.load_keypoints(account_id, meeting_id)}


def replace_goals(account_id, meeting_id, items):
    """New goal items for a finished meeting (a lite one's [결과 만들기], or another try)."""
    goals = answer_tracking.normalize_goals(items)
    with db.account(account_id) as connection:
        connection.execute("DELETE FROM goals WHERE meeting = ?", (meeting_id,))
        answer_tracking.create(connection, meeting_id, goals)


def _end_forgotten(connection):
    """A meeting left open (the tab closed without 종료) ends at its last sign of life once it
    has been quiet for MEETING_STALE_S, so it gets a result and stops counting as in progress."""
    cutoff = time.time() - settings.MEETING_STALE_S
    for row in connection.execute(
            "SELECT m.id, MAX(m.started, COALESCE(m.last_token, 0), COALESCE((SELECT MAX(received) FROM turns t"
            " WHERE t.meeting = m.id), 0)) AS last FROM meetings m WHERE m.status = 'live'").fetchall():
        if row["last"] < cutoff:
            connection.execute("UPDATE meetings SET status = 'ended', ended = ? WHERE id = ?", (row["last"], row["id"]))


def listing(account_id, limit=30):
    """Recent meetings for the home screen, with how many goals were secured."""
    with db.account(account_id) as connection:
        _end_forgotten(connection)
        rows = db.rows(connection.execute(
            "SELECT id, customer, title, started, ended, status, coaching FROM meetings ORDER BY started DESC LIMIT ?",
            (limit,)))
        for row in rows:
            goals = connection.execute("SELECT status FROM goals WHERE meeting = ?", (row["id"],)).fetchall()
            row["secured"] = sum(1 for goal in goals if goal["status"] == "secured")
            row["goals"] = len(goals)
            row["coaching"] = bool(row["coaching"])
    return rows


def _month_start():
    now = time.localtime()
    return time.mktime((now.tm_year, now.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def minutes_this_month(account_id):
    """Meeting time this month (01 F13): start to end, or to the last sentence of a meeting
    left open, at most MEETING_MAX_MINUTES each."""
    total = 0.0
    with db.account(account_id) as connection:
        for row in connection.execute(
                "SELECT m.started, m.ended, (SELECT MAX(received) FROM turns t WHERE t.meeting = m.id) AS last"
                " FROM meetings m WHERE m.started >= ?", (_month_start(),)):
            end = row["ended"] or row["last"] or row["started"]
            total += min(max(0.0, end - row["started"]) / 60, settings.MEETING_MAX_MINUTES)
    return total


def minutes_limit(account_id):
    with db.control() as connection:
        row = connection.execute("SELECT minutes_limit FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return (row["minutes_limit"] if row and row["minutes_limit"] else settings.MONTHLY_MINUTES)


def may_listen(account_id, meeting_id):
    """Why a meeting may not take a transcription token now (02 4.5), or None."""
    if minutes_this_month(account_id) >= minutes_limit(account_id):
        return "이번 달 사용 시간을 다 썼어요. 운영자에게 문의해 주세요."
    with db.account(account_id) as connection:
        busy = connection.execute("SELECT 1 FROM meetings WHERE status = 'live' AND id != ? AND last_token > ?",
                                  (meeting_id, time.time() - settings.LIVE_MEETING_IDLE_S)).fetchone()
        if busy:
            return "다른 미팅이 진행 중이에요. 그 미팅을 끝낸 뒤 시작해 주세요."
        connection.execute("UPDATE meetings SET last_token = ? WHERE id = ?", (time.time(), meeting_id))
    return None


def in_progress(account_id):
    """How many of the account's meetings are listening now (took a token recently)."""
    with db.account(account_id) as connection:
        return connection.execute("SELECT COUNT(*) FROM meetings WHERE status = 'live' AND last_token > ?",
                                  (time.time() - settings.LIVE_MEETING_IDLE_S,)).fetchone()[0]


def purge(account_id, days):
    """Ended meetings older than ``days`` go (01 N3 자동 삭제). Returns how many."""
    cutoff = time.time() - days * 86400
    with db.account(account_id) as connection:
        old = [row["id"] for row in connection.execute(
            "SELECT id FROM meetings WHERE status = 'ended' AND ended < ?", (cutoff,))]
    for meeting_id in old:
        delete(account_id, meeting_id)
    if old:
        with db.account(account_id) as connection:
            connection.execute("VACUUM")
    return len(old)


def delete(account_id, meeting_id):
    get(account_id, meeting_id)
    with db.account(account_id) as connection:
        connection.execute("BEGIN")
        for table in ("turns", "cards", "notes", "events", "goals", "keypoints"):
            connection.execute(f"DELETE FROM {table} WHERE meeting = ?", (meeting_id,))
        connection.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        connection.execute("COMMIT")
        # secure_delete zeroed the rows in the file; the write-ahead log still has the old pages
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
