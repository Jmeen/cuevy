"""Deck PDF → pages (02 7.1). The text layer is read with pypdf; pages with almost no text are
``thin`` until the model reads them (server/training.py): then ``ai`` (AI가 읽음), ``unread``
(읽지 못함) or ``empty`` (빈 쪽). A new deck is ``reading`` until that and its brief are done.

PPTX is not accepted: the person exports a PDF (01 N5).
"""

import hashlib
import io
import json
import re
import time
import uuid

from server import db, settings


DECK_ID = re.compile(r"^[0-9a-f]{12}$")


class DeckError(ValueError):
    """A deck that cannot be used, with the reason to show (Korean)."""


def _lines(raw):
    """A page's text with the line breaks that mean something: after a heading or a short
    item, and after a finished sentence. A line the layout merely wrapped is joined to the next,
    so a sentence stays one sentence; a heading never runs into the first sentence under it."""
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    out = ""
    for line in filter(None, lines):
        if out and not out.endswith("\n"):
            out += " "
        out += line
        if len(line) < SHORT_LINE or line[-1] in ".!?:。)":
            out += "\n"
    return out.strip()


SHORT_LINE = 20  # characters: a line this short is a heading or an item, not a wrapped sentence


def _pages(data):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DeckError("암호가 걸린 PDF는 읽을 수 없어요. 암호를 해제한 파일을 올려주세요.")
        count = len(reader.pages)
        if count == 0:
            raise DeckError("페이지가 없는 PDF예요.")
        if count > settings.MAX_PAGES:
            raise DeckError(f"PDF가 {count}쪽이에요. {settings.MAX_PAGES}쪽 이하로 나눠서 올려주세요.")
        pages, characters = [], 0
        for page in reader.pages:
            text = _lines(page.extract_text() or "")
            characters += len(text)
            if characters > settings.MAX_DOC_CHARS:
                raise DeckError(f"글이 너무 많아요. {settings.MAX_DOC_CHARS:,}자 이하로 나눠서 올려주세요.")
            pages.append(text)
        return pages
    except DeckError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError, RecursionError, AttributeError):
        raise DeckError("PDF를 읽지 못했어요. 손상되었거나 지원하지 않는 형식일 수 있어요.") from None


def add(account_id, name, data):
    """Store and read a deck: (deck id, True if it is new and still has to be prepared). Same
    bytes twice: the deck already there is returned."""
    if not data.startswith(b"%PDF"):
        raise DeckError("PDF만 올릴 수 있어요. PowerPoint·Keynote는 PDF로 내보내서 올려주세요.")
    if len(data) > settings.MAX_DECK_BYTES:
        raise DeckError("50MB 이하 파일만 올릴 수 있어요.")
    digest = hashlib.sha256(data).hexdigest()
    with db.account(account_id) as connection:
        found = connection.execute("SELECT id FROM decks WHERE sha256 = ?", (digest,)).fetchone()
        if found:
            return found["id"], False
    texts = _pages(data)
    deck_id = uuid.uuid4().hex[:12]
    folder = db.account_dir(account_id) / "files"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{deck_id}.pdf").write_bytes(data)
    thin = sum(len(text) < settings.THIN_PAGE_CHARS for text in texts)
    warning = (f"{len(texts)}쪽 중 {thin}쪽은 글이 거의 없어 답의 근거로 쓰지 못해요."
               if thin / len(texts) > settings.THIN_WARN_RATIO else None)
    with db.account(account_id) as connection:
        connection.execute("BEGIN")
        connection.execute(
            "INSERT INTO decks(id, name, sha256, page_count, status, warning, created) VALUES (?,?,?,?,?,?,?)",
            (deck_id, name[:200] or "deck.pdf", digest, len(texts), "reading", warning, time.time()))
        connection.executemany(
            "INSERT INTO pages(deck_id, no, label, text, source, status) VALUES (?,?,?,?,?,?)",
            [(deck_id, no, f"p.{no}", text, "text", "text" if len(text) >= settings.THIN_PAGE_CHARS else "thin")
             for no, text in enumerate(texts, start=1)])
        connection.execute("COMMIT")
    return deck_id, True


def listing(account_id):
    with db.account(account_id) as connection:
        decks = db.rows(connection.execute(
            "SELECT id, name, page_count, status, error, warning, created, brief FROM decks ORDER BY created DESC"))
        for item in decks:
            item["brief"] = json.loads(item["brief"]) if item["brief"] else None
            item["pages"] = dict(connection.execute(
                "SELECT status, COUNT(*) FROM pages WHERE deck_id = ? GROUP BY status", (item["id"],)).fetchall())
    return decks


def _file(account_id, deck_id):
    """The stored PDF of a deck this account has. Only ids found in its own database become paths."""
    if not DECK_ID.match(deck_id or ""):
        return None
    with db.account(account_id) as connection:
        if not connection.execute("SELECT 1 FROM decks WHERE id = ?", (deck_id,)).fetchone():
            return None
    return db.account_dir(account_id) / "files" / f"{deck_id}.pdf"


def file(account_id, deck_id):
    path = _file(account_id, deck_id)
    return path if path and path.exists() else None


def delete(account_id, deck_id):
    path = _file(account_id, deck_id)
    if path is None:
        return False
    with db.account(account_id) as connection:
        connection.execute("BEGIN")
        connection.execute("DELETE FROM pages WHERE deck_id = ?", (deck_id,))
        connection.execute("DELETE FROM decks WHERE id = ?", (deck_id,))
        connection.execute("COMMIT")
    path.unlink(missing_ok=True)
    return True


def meeting_pages(account_id, deck_ids):
    """Pages usable as answer sources, with short ids the model cites (``d1-12``)."""
    pages = []
    with db.account(account_id) as connection:
        for position, deck_id in enumerate(deck_ids, start=1):
            deck = connection.execute("SELECT name, brief FROM decks WHERE id = ?", (deck_id,)).fetchone()
            if not deck:
                continue
            expected = {}  # page → questions the brief expects it to answer (a search bridge, 02 7.2)
            for item in (json.loads(deck["brief"]) if deck["brief"] else {}).get("questions", []):
                if item.get("page"):
                    expected.setdefault(item["page"], []).append(item["question"])
            for row in connection.execute(
                    "SELECT no, text, source FROM pages WHERE deck_id = ? AND status IN ('text', 'ai') ORDER BY no",
                    (deck_id,)):
                pages.append({"id": f"d{position}-{row['no']}", "label": f"{deck['name']} p.{row['no']}",
                              "text": row["text"], "deck": deck_id, "no": row["no"], "source": row["source"],
                              "questions": expected.get(row["no"], [])})
    return pages
