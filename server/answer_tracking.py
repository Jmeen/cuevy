"""Goal answers (01 기능 3, 02 5.4, 6.3): which of the meeting's goal items the customer has
answered, with a one-line summary and the turn it came from.

The model proposes (``track`` during the meeting, ``wrapup`` at the end); the code decides.
A proposal changes a goal only if its evidence is a real turn that says what is quoted, was
not the seller's own talk (tags S, G, D), is no praise or supposition, does not just repeat a
number the seller said, and is not the goal question itself. A status never goes down, and a
goal the person edited is left alone.

Knows nothing of HTTP or the provider: it gets turns and model text, and returns changes.
"""

import json
import re
import time

from server import db, detect, settings

STATUSES = ("open", "partial", "secured")
SELLER_TAGS = set("SGD")
# 01 2.1 기본 세트: what a first meeting needs, used when the person sets no goals.
DEFAULT_GOALS = [
    ("budget", "예산", "올해 이 영역 예산은 어느 정도로 보고 계세요?", "금액 범위나 예산 확보 여부를 고객이 말함"),
    ("timeline", "도입 시기", "언제쯤 도입을 생각하고 계세요?", "도입 목표 시점이나 일정을 고객이 말함"),
    ("decision", "결정 과정", "도입 결정은 어떤 과정으로, 누가 하세요?", "결정권자나 승인 단계를 고객이 말함"),
    ("current_tool", "현재 쓰는 도구", "지금은 이 일을 어떻게, 어떤 도구로 하고 계세요?", "지금 쓰는 도구나 방식을 고객이 말함"),
    ("pain", "가장 큰 문제", "지금 방식에서 가장 불편한 점이 뭐예요?", "고객이 겪는 구체적인 문제를 말함"),
]
# 01 2.2: praise, backchannel and supposition are no answers (현행 evidence_allowed).
NOT_EVIDENCE = re.compile(r"^(?:네|예|아|오)?[,\s]*(?:좋(?:네요|아요|습니다|겠네요)|훌륭|멋지|대단|감사|그렇군요|알겠습니다)"
                          r"|만약|[가-힣][다라]면(?![가-힣])|\bif\b|\bsuppose\b|\bwould be nice\b", re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9+\-]{1,}")


def normalize_goals(items):
    """The person's goal items, or the default set when there are none."""
    goals = []
    for position, item in enumerate(items or []):
        label = detect.normalized(item.get("label", ""))[:40]
        question = detect.normalized(item.get("question", ""))[:120]
        if not (label or question):
            continue
        goals.append({"id": f"g{position + 1}", "label": label or question[:20], "question": question or label,
                      "done_when": detect.normalized(item.get("done_when", ""))[:120]})
    if not goals:
        goals = [{"id": key, "label": label, "question": question, "done_when": done}
                 for key, label, question, done in DEFAULT_GOALS]
    return goals[: settings.MAX_GOALS]


def create(connection, meeting_id, goals):
    for position, goal in enumerate(goals):
        connection.execute("INSERT INTO goals(meeting, id, position, label, question, done_when) VALUES (?,?,?,?,?,?)",
                           (meeting_id, goal["id"], position, goal["label"], goal["question"], goal["done_when"]))


def create_keypoints(connection, meeting_id, deck_ids):
    """The decks' keypoints (checked ones first), at most KEYPOINTS_MAX for the meeting."""
    found = []
    for deck_id in deck_ids:
        row = connection.execute("SELECT name, brief FROM decks WHERE id = ?", (deck_id,)).fetchone()
        for item in (json.loads(row["brief"]) if row and row["brief"] else {}).get("keypoints", []):
            page = f"{row['name']} p.{item['page']}" if item.get("page") else ""
            found.append((not item.get("verified"), item["text"], page))
    for position, (_, text, page) in enumerate(sorted(found, key=lambda item: item[0])[: settings.KEYPOINTS_MAX]):
        connection.execute("INSERT INTO keypoints(meeting, id, position, text, page) VALUES (?,?,?,?,?)",
                           (meeting_id, f"k{position + 1}", position, text, page))


def load_keypoints(account_id, meeting_id):
    with db.account(account_id) as connection:
        return db.rows(connection.execute("SELECT id, text, page, covered_seq, quote FROM keypoints WHERE meeting = ?"
                                          " ORDER BY position", (meeting_id,)))


def _key_words(text):
    """What makes a keypoint recognisable in talk: names, numbers and Korean content words."""
    from server.grounding import _content_words
    return {w.lower() for w in LATIN.findall(text)} | set(NUMBER.findall(text)) | set(_content_words(text))


def apply_keypoints(account_id, meeting_id, proposals, turns):
    """Keypoints the talk covered (01 2.2 "대화에서 다뤄짐": anyone may have said it). The
    quote must be in the turn and share a key word with the keypoint. Returns covered ids."""
    keypoints = {item["id"]: item for item in load_keypoints(account_id, meeting_id)}
    by_seq = {turn["seq"]: turn for turn in turns}
    covered = []
    with db.account(account_id) as connection:
        for proposal in proposals if isinstance(proposals, list) else []:
            if not isinstance(proposal, dict):
                continue
            keypoint = keypoints.get(str(proposal.get("id", "")))
            try:
                turn = by_seq.get(int(proposal.get("seq")))
            except (TypeError, ValueError):
                turn = None
            quote = detect.normalized(proposal.get("quote", ""))
            if not keypoint or keypoint["covered_seq"] or not turn or not quote:
                continue
            if _compact(quote) not in _compact(turn["text"]):
                continue
            if not any(word in quote.lower() for word in _key_words(keypoint["text"])):
                continue
            connection.execute("UPDATE keypoints SET covered_seq = ?, quote = ? WHERE meeting = ? AND id = ?",
                               (turn["seq"], quote[:200], meeting_id, keypoint["id"]))
            covered.append(keypoint["id"])
    return covered


def load(account_id, meeting_id):
    with db.account(account_id) as connection:
        rows = db.rows(connection.execute("SELECT * FROM goals WHERE meeting = ? ORDER BY position", (meeting_id,)))
    for row in rows:
        row.pop("meeting", None)
        row["user_edited"], row["final"] = bool(row["user_edited"]), bool(row["final"])
    return rows


def gauge(goals):
    secured = sum(1 for goal in goals if goal["status"] == "secured")
    return {"secured": secured, "total": len(goals), "percent": round(100 * secured / len(goals)) if goals else 0}


def parse(text):
    """The model's JSON, tolerating a code fence around it. Anything else is no proposal."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _compact(text):
    return re.sub(r"[\s.,!?~·\"'“”‘’]+", "", detect.normalized(text).lower())


def _echoed(quote, turn, turns):
    """A number in the quote that a seller turn (S, D) said shortly before: the customer only
    said it back ("월 50만원이요?"). Quantities are compared with their unit and scale: "1분기"
    is not the "1년간" the seller said (11-06 실측 refused a real answer that way)."""
    numbers = _quantities(quote)
    if not numbers:
        return False
    for earlier in turns:
        if earlier["seq"] >= turn["seq"] or turn["t_start"] - earlier["t_start"] > settings.ECHO_WINDOW_S:
            continue
        if set(earlier.get("tags") or "") & set("SD") and numbers & _quantities(earlier["text"]):
            return True
    return False


def _quantities(text):
    """Number, scale and unit together, the rest of the word cut off (50만원이요 → 50만원);
    a number without a known unit keeps the Korean word it is written with (1분기)."""
    found = set()
    for match in re.finditer(r"(\d+(?:[.,]\d+)*)\s*(천|만|억|조)?\s*([가-힣A-Za-z%$]*)", detect.normalized(text)):
        number, scale, word = match.group(1).replace(",", ""), match.group(2) or "", match.group(3)
        unit = next((u for u in ("원", "달러", "%", "명", "개월", "년", "분기", "주", "일", "시간", "배") if word.startswith(u)), word)
        found.add(f"{number}{scale}{unit}")
    return found


def check(proposal, goal, turns):
    """One proposed goal update after the 6.3 checks: the update to apply, or None with why.
    ``turns`` are the turns the model saw, by order."""
    status = proposal.get("status")
    if status not in STATUSES or status == "open":
        return None, "no_status"
    by_seq = {turn["seq"]: turn for turn in turns}
    try:
        seq = int(proposal.get("seq"))
    except (TypeError, ValueError):
        return None, "no_seq"
    turn = by_seq.get(seq)
    if turn is None:
        return None, "unknown_seq"
    quote = detect.normalized(proposal.get("quote", ""))
    if not quote or _compact(quote) not in _compact(turn["text"]):
        return None, "quote_not_in_turn"
    tags = set(turn.get("tags") or "")
    if tags & SELLER_TAGS:
        return None, "seller_turn"
    if goal.get("asked_seq") == seq or detect.containment(quote, goal.get("question", "")) >= settings.GOAL_MATCH:
        return None, "goal_question"  # the question itself, even where G was missed
    if NOT_EVIDENCE.search(quote):
        return None, "not_evidence"
    if _echoed(quote, turn, turns):
        return None, "echoed_number"
    if "N" in tags and status == "secured":  # a near voice may be the seller: at most partial
        status = "partial"
    summary = detect.normalized(proposal.get("summary", ""))[: settings.SUMMARY_CHARS + 10]
    words = {n.replace(",", "") for n in NUMBER.findall(summary)} | {w.lower() for w in LATIN.findall(summary)}
    # The summary is Korean; for a turn in another language its translation holds the same
    # numbers in Korean form ("$50,000" → "5만 달러").
    source = f"{quote} {turn.get('translation') or ''}"
    held = {n.replace(",", "") for n in NUMBER.findall(source)} | {w.lower() for w in LATIN.findall(source)}
    if not summary or not words <= held:
        summary = quote[: settings.SUMMARY_CHARS]
    return {"status": status, "summary": summary, "seq": seq, "quote": quote[:200]}, None


def apply(account_id, meeting_id, proposals, turns, final=False):
    """Check and store the proposals. Returns (changed goal ids, dropped reasons)."""
    goals = {goal["id"]: goal for goal in load(account_id, meeting_id)}
    changed, dropped = [], []
    now = time.time()
    with db.account(account_id) as connection:
        for proposal in proposals if isinstance(proposals, list) else []:
            if not isinstance(proposal, dict):
                continue
            goal = goals.get(str(proposal.get("id", "")))
            if goal is None or goal["user_edited"]:
                continue
            update, reason = check(proposal, goal, turns)
            if update is None:
                if reason not in {"no_status"}:
                    dropped.append(reason)
                continue
            if STATUSES.index(update["status"]) < STATUSES.index(goal["status"]):
                continue  # never down: secured stays secured
            if (update["status"], update["seq"]) == (goal["status"], goal["seq"]):
                continue
            connection.execute("UPDATE goals SET status = ?, summary = ?, seq = ?, quote = ?, updated = ?, final = ?"
                               " WHERE meeting = ? AND id = ?",
                               (update["status"], update["summary"], update["seq"], update["quote"], now, int(final),
                                meeting_id, goal["id"]))
            changed.append(goal["id"])
        if final:
            connection.execute("UPDATE goals SET final = 1 WHERE meeting = ?", (meeting_id,))
    return changed, dropped


def store_next_questions(account_id, meeting_id, items):
    """What to ask next time, for goals not secured (wrapup)."""
    goals = {goal["id"]: goal for goal in load(account_id, meeting_id)}
    with db.account(account_id) as connection:
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            goal = goals.get(str(item.get("goal", "")))
            question = detect.normalized(item.get("question", ""))[:120]
            if goal and question and goal["status"] != "secured":
                connection.execute("UPDATE goals SET next_question = ? WHERE meeting = ? AND id = ?",
                                   (question, meeting_id, goal["id"]))


def edit(account_id, meeting_id, goal_id, status=None, summary=None):
    """The person corrected a goal. It is not overwritten afterwards."""
    if status is not None and status not in STATUSES:
        raise ValueError("bad status")
    with db.account(account_id) as connection:
        row = connection.execute("SELECT id FROM goals WHERE meeting = ? AND id = ?", (meeting_id, goal_id)).fetchone()
        if not row:
            return False
        if status is not None:
            connection.execute("UPDATE goals SET status = ? WHERE meeting = ? AND id = ?", (status, meeting_id, goal_id))
        if summary is not None:
            connection.execute("UPDATE goals SET summary = ? WHERE meeting = ? AND id = ?",
                               (detect.normalized(summary)[:80], meeting_id, goal_id))
        connection.execute("UPDATE goals SET user_edited = 1, updated = ? WHERE meeting = ? AND id = ?",
                           (time.time(), meeting_id, goal_id))
    return True


def mark_asked(account_id, meeting_id, goal_ids, seq):
    """The seller asked these goal questions (tag G, or read the suggested one aloud)."""
    with db.account(account_id) as connection:
        for goal_id in goal_ids:
            connection.execute("UPDATE goals SET asked_seq = ? WHERE meeting = ? AND id = ? AND asked_seq IS NULL",
                               (seq, meeting_id, goal_id))


# The model calls -----------------------------------------------------------------------------

TURN_COLUMNS = "seq, t_start, text, tags, translation"


def _record(account_id, meeting_id, name, value):
    from server import events
    events.record(account_id, meeting_id, name, value)


async def track_once(account_id, meeting_id, after_seq):
    """One ``track`` call on the turns after ``after_seq`` (with the minute before them as
    context). Returns None when there is nothing new, else what changed and the model's next
    question: {"seq": last seq seen, "changed": bool, "next": {...} or None}."""
    from server import llm, tasks
    with db.account(account_id) as connection:
        new = db.rows(connection.execute(f"SELECT {TURN_COLUMNS} FROM turns WHERE meeting = ? AND seq > ? ORDER BY seq",
                                         (meeting_id, after_seq)))
        if not new:
            return None
        window = db.rows(connection.execute(
            f"SELECT {TURN_COLUMNS} FROM turns WHERE meeting = ? AND seq <= ? AND t_start >= ? ORDER BY seq",
            (meeting_id, after_seq, new[0]["t_start"] - settings.TRACK_OVERLAP_S))) + new
    started = time.monotonic()
    goals = load(account_id, meeting_id)
    keypoints = load_keypoints(account_id, meeting_id)
    reply = parse(await llm.complete(tasks.track(goals, window, new[0]["seq"], keypoints), 800))
    changed, dropped = apply(account_id, meeting_id, reply.get("goals"), window)
    changed = changed + apply_keypoints(account_id, meeting_id, reply.get("keypoints"), window)
    _record(account_id, meeting_id, "track_s", time.monotonic() - started)
    for reason in dropped:  # by reason, to see which check refuses (e.g. track_dropped_echoed_number)
        _record(account_id, meeting_id, f"track_dropped_{reason}", 1)
    return {"seq": new[-1]["seq"], "changed": bool(changed), "next": reply.get("next")}


async def wrapup(account_id, meeting_id):
    """Every goal judged again on the whole talk, with the same checks; next questions stored.
    True when it ran."""
    from server import llm, tasks
    goals = load(account_id, meeting_id)
    with db.account(account_id) as connection:
        turns = db.rows(connection.execute(f"SELECT {TURN_COLUMNS} FROM turns WHERE meeting = ? ORDER BY seq",
                                           (meeting_id,)))
    if not goals or not turns:
        return False
    started = time.monotonic()
    try:
        reply = parse(await llm.complete(tasks.wrapup(goals, turns, load_keypoints(account_id, meeting_id)), 1500))
    except Exception:  # noqa: BLE001 - the meeting's own judgement stays
        _record(account_id, meeting_id, "wrapup_failed", 1)
        return False
    apply(account_id, meeting_id, reply.get("goals"), turns, final=True)
    apply_keypoints(account_id, meeting_id, reply.get("keypoints"), turns)
    store_next_questions(account_id, meeting_id, reply.get("next_questions"))
    _record(account_id, meeting_id, "wrapup_s", time.monotonic() - started)
    return True
