"""Getting a deck ready for meetings (01 기능 1, 02 7.1): pages with no text layer are read by
the model (``page_read``), then one ``deck_brief`` gives keypoints, the questions customers
are likely to ask and goal items particular to this product.

The model proposes, the code checks: a keypoint is "근거 확인" only if its quote is on its
page word for word; a question's page must exist; a goal needs a label and a question. Runs
once per deck (the same file is never read twice) and in the background after the upload.

Knows nothing of HTTP.
"""

import asyncio
import io
import json
import re
import time

from server import answer_tracking, db, detect, llm, settings, tasks

READ_MIN_CHARS = 20   # what the model read off a page; less is "읽지 못함"


def _one_page(data, index):
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    writer.add_page(PdfReader(io.BytesIO(data)).pages[index])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


async def _read_pages(account_id, deck_id, data):
    """Thin pages read by the model, a few at a time. A page it cannot read stays unread."""
    with db.account(account_id) as connection:
        thin = [row["no"] for row in connection.execute(
            "SELECT no FROM pages WHERE deck_id = ? AND status = 'thin' ORDER BY no", (deck_id,))]
    gate = asyncio.Semaphore(settings.PAGE_READ_AT_ONCE)

    async def read(no):
        async with gate:
            try:
                text = await llm.read_pdf(_one_page(data, no - 1), tasks.PAGE_READ)
            except Exception:  # noqa: BLE001 - this page stays "읽지 못함"; the deck is still usable
                return no, None
        text = (text or "").strip()
        return no, (None if text in {"", "(없음)"} else text[: settings.MAX_DOC_CHARS // 10])

    results = await asyncio.gather(*(read(no) for no in thin))
    with db.account(account_id) as connection:
        for no, text in results:
            if text and len(text) >= READ_MIN_CHARS:
                connection.execute("UPDATE pages SET text = ?, source = 'ai', status = 'ai' WHERE deck_id = ? AND no = ?",
                                   (text, deck_id, no))
            else:
                connection.execute("UPDATE pages SET status = ? WHERE deck_id = ? AND no = ?",
                                   ("empty" if text is None else "unread", deck_id, no))


def _compact(text):
    return re.sub(r"[\s.,!?~·\"'“”‘’()\[\]|]+", "", detect.normalized(text).lower())


def check_brief(raw, pages):
    """The brief as the model wrote it, kept only where it holds against the pages."""
    by_no = {page["no"]: page["text"] for page in pages}

    def page_of(value):
        try:
            number = int(str(value).lstrip("p."))
        except (TypeError, ValueError):
            return None
        return number if number in by_no else None

    keypoints = []
    for item in raw.get("keypoints") or []:
        if not isinstance(item, dict) or not detect.normalized(item.get("text", "")):
            continue
        page, quote = page_of(item.get("page")), detect.normalized(item.get("quote", ""))
        verified = bool(page and quote and _compact(quote) in _compact(by_no[page]))
        keypoints.append({"text": detect.normalized(item["text"])[:60], "page": page, "quote": quote[:200],
                          "verified": verified})
    questions = [{"question": detect.normalized(item["question"])[:120], "page": page_of(item.get("page"))}
                 for item in raw.get("questions") or []
                 if isinstance(item, dict) and detect.normalized(item.get("question", ""))]
    defaults = {label for _, label, _, _ in answer_tracking.DEFAULT_GOALS}
    goals = [{"label": detect.normalized(item.get("label", ""))[:40], "question": detect.normalized(item["question"])[:120],
              "done_when": detect.normalized(item.get("done_when", ""))[:120]}
             for item in raw.get("goals") or []
             if isinstance(item, dict) and detect.normalized(item.get("question", ""))
             and detect.normalized(item.get("label", "")) not in defaults]
    return {"keypoints": keypoints[: settings.KEYPOINTS_MAX], "questions": questions[: settings.QUESTIONS_MAX],
            "goals": goals[: settings.GOAL_SUGGESTIONS_MAX]}


async def prepare(account_id, deck_id, data):
    """Read the thin pages, write the brief, and mark the deck ready. Never raises: a failed
    brief leaves a usable deck with the reason shown."""
    started = time.monotonic()
    error = None
    try:
        await _read_pages(account_id, deck_id, data)
        with db.account(account_id) as connection:
            pages = db.rows(connection.execute(
                "SELECT no, text FROM pages WHERE deck_id = ? AND status IN ('text', 'ai') ORDER BY no", (deck_id,)))
        brief = {}
        if pages:
            prompt = tasks.deck_brief(pages, settings.BRIEF_PAGE_CHARS, settings.BRIEF_TOTAL_CHARS)
            brief = check_brief(answer_tracking.parse(await llm.complete(prompt, 2000)), pages)
    except Exception:  # noqa: BLE001 - the deck answers questions without a brief
        brief, error = {}, "브리프를 만들지 못했어요. 덱은 그대로 쓸 수 있어요."
    with db.account(account_id) as connection:
        counts = dict(connection.execute(
            "SELECT status, COUNT(*) FROM pages WHERE deck_id = ? GROUP BY status", (deck_id,)).fetchall())
        unusable = counts.get("unread", 0) + counts.get("empty", 0) + counts.get("thin", 0)
        total = sum(counts.values()) or 1
        warning = (f"{total}쪽 중 {unusable}쪽은 읽지 못해 답의 근거로 쓰지 못해요."
                   if unusable / total > settings.THIN_WARN_RATIO else None)
        connection.execute("UPDATE decks SET status = 'ready', brief = ?, error = ?, warning = ? WHERE id = ?",
                           (json.dumps(brief, ensure_ascii=False), error, warning, deck_id))
    from server import events
    events.record(account_id, None, "deck_ready_s", time.monotonic() - started)


def brief(account_id, deck_id):
    with db.account(account_id) as connection:
        row = connection.execute("SELECT brief FROM decks WHERE id = ?", (deck_id,)).fetchone()
    return json.loads(row["brief"]) if row and row["brief"] else {}


def suggested_goals(account_id, customer="", deck_ids=()):
    """Goal items to start the editor from (01 2.1): what the last meeting with this customer
    left unanswered, then the brief's suggestions, then the default set, at most seven."""
    out, seen = [], set()

    def add(item, source):
        key = item["label"] or item["question"]
        if key and key not in seen and len(out) < settings.MAX_GOALS:
            seen.add(key)
            out.append({**item, "source": source})

    customer = detect.normalized(customer)
    if customer:
        with db.account(account_id) as connection:
            last = connection.execute("SELECT id FROM meetings WHERE customer = ? AND status = 'ended'"
                                      " ORDER BY started DESC LIMIT 1", (customer,)).fetchone()
            if last:
                for row in connection.execute("SELECT label, question, done_when, next_question FROM goals"
                                              " WHERE meeting = ? AND status != 'secured' ORDER BY position", (last["id"],)):
                    add({"label": row["label"], "question": row["next_question"] or row["question"],
                         "done_when": row["done_when"]}, "carry")
    for deck_id in deck_ids:
        for item in brief(account_id, deck_id).get("goals", []):
            add(item, "brief")
    for item in answer_tracking.normalize_goals([]):
        add({"label": item["label"], "question": item["question"], "done_when": item["done_when"]}, "default")
    return out
