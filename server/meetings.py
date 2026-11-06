"""Meeting lifecycle, goal items, notes and the snapshot a reopened page loads. The result
screen and Markdown export come in S4."""

import json
import time
import uuid

from server import answer_tracking, db, settings

NOTICE_VERSION = "2026-11-s1"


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
                           (account_id, meeting_id, NOTICE_VERSION, now))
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


def delete(account_id, meeting_id):
    get(account_id, meeting_id)
    with db.account(account_id) as connection:
        connection.execute("BEGIN")
        for table in ("turns", "cards", "notes", "events", "goals", "keypoints"):
            connection.execute(f"DELETE FROM {table} WHERE meeting = ?", (meeting_id,))
        connection.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        connection.execute("COMMIT")
