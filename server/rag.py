"""Deck-grounded answer card (01 기능 5, 02 5.2): verdict first, then the source page, two
answer lines and a follow-up question, streamed line by line. A line reaches the screen only
after the code checked it against the cited page (server/grounding.py); a line that fails
turns the card into "덱에 없음".

Knows nothing of HTTP: it gets a ``publish`` function for events.
"""

import asyncio
import re
import time
import uuid

from server import llm, settings, tasks
from server.grounding import grounded

VERDICTS = {"answer", "none", "notq", "mine"}
FINISHED = re.compile(r"(?:다|요|죠|음|함|됨|[.!?。])[.!?。]?\s*$")
NONE_LINE = "덱에 없음 · 확인 후 회신"


class Card:
    """One answer card being produced. Every outcome is stored and published exactly once."""

    def __init__(self, store, publish, heard_seq, heard_text, pages):
        self.id = uuid.uuid4().hex[:12]
        self.store, self.publish = store, publish
        self.heard_seq, self.heard_text = heard_seq, heard_text
        self.pages = {page["id"]: page for page in pages}
        self.verdict = None
        self.page = None
        self.answer_lines = []
        self.follow = ""
        self.quote = ""
        self.held = ""              # an unfinished answer line waiting for the one that ends it
        self.refused = ""           # the line the grounding check refused, kept to see why
        self.started = False
        self.finished = False

    async def line(self, raw):
        """Handle one model line. Returns False once the card is over."""
        tag, _, value = raw.partition(":")
        tag, value = tag.strip().upper(), value.strip()
        if self.verdict is None:
            verdict = value.lower() if tag == "V" else ""
            if verdict not in VERDICTS:
                return await self.end("dropped", "format")
            self.verdict = verdict
            if verdict in {"notq", "mine"}:
                return await self.end("dropped", verdict)
            self.started = True
            await self.publish("card_start", {"id": self.id, "heard_seq": self.heard_seq,
                                              "heard": self.heard_text, "verdict": verdict})
            if verdict == "none":
                await self.publish("card_line", {"id": self.id, "kind": "answer", "text": NONE_LINE})
            return True
        if tag == "P" and self.verdict == "answer" and self.page is None:
            page = self.pages.get(value.split()[0] if value else "")
            if page is None:
                return await self.end("none", "source")
            self.page = page
            await self.publish("card_line", {"id": self.id, "kind": "page", "text": page["label"],
                                             "deck": page.get("deck"), "no": page.get("no")})
        elif tag == "A" and self.verdict == "answer" and value:
            if len("".join(self.answer_lines) + self.held + value) > settings.ANSWER_CHARS * 1.3 \
                    or len(self.answer_lines) >= 2:
                return True  # extra or overlong lines are left out, not shown
            claim = f"{self.held} {value}" if self.held else value
            sentence = grounded(claim, self.page["text"]) if self.page else None
            if sentence is None:
                # Half a sentence ("설치형은 Enterprise" / "플랜에서만 제공…") is checked with the
                # line that finishes it, not alone.
                if not self.held and not FINISHED.search(value):
                    self.held = value
                    return True
                self.refused = claim
                return await self.end("none", "grounding")
            for text in [self.held, value] if self.held else [value]:
                if self.page.get("source") == "ai" and re.search(r"\d", text):
                    # A number the model read off a picture is not shown as an answer (02 5.2).
                    text = f"수치는 {self.page['label']}에서 확인해 주세요."
                self.answer_lines.append(text)
                await self.publish("card_line", {"id": self.id, "kind": "answer", "text": text})
            self.held = ""
            if not self.quote:  # the page's own words, next to the chip
                self.quote = sentence[:160]
                await self.publish("card_line", {"id": self.id, "kind": "quote", "text": self.quote})
        elif tag == "F" and not self.follow and value and len(value) <= settings.FOLLOW_UP_CHARS * 1.3:
            self.follow = value
            await self.publish("card_line", {"id": self.id, "kind": "follow", "text": value})
        return True

    def _source(self):
        """What a reopened page needs to show the chip and open the page."""
        return {"id": self.page["id"], "label": self.page["label"], "deck": self.page.get("deck"),
                "no": self.page.get("no"), "quote": self.quote}

    async def end(self, status, reason=""):
        if self.finished:
            return False
        self.finished = True
        if status == "done" and self.verdict == "answer" and not self.answer_lines:
            status, reason = "none", "grounding" if self.held else "empty"
            self.refused = self.refused or self.held
        lines = [NONE_LINE] if status == "none" or self.verdict == "none" else self.answer_lines
        self.store(self.id, self.heard_seq, self.verdict, lines, self.follow,
                   [self._source()] if self.page and status == "done" else [],
                   None if status == "done" else f"{status}:{reason}", self.refused)
        if self.started or status == "none":
            if not self.started:  # the verdict said answer but nothing could be shown: say so
                await self.publish("card_start", {"id": self.id, "heard_seq": self.heard_seq,
                                                  "heard": self.heard_text, "verdict": "none"})
            await self.publish("card_end", {"id": self.id, "status": status, "reason": reason,
                                            "none_line": NONE_LINE if status == "none" else ""})
        return False


async def answer(store, publish, heard_seq, question, pages, turns, goals=(), deadline=None):
    """Run one answer card to its end within ``deadline`` seconds (what is left of the 8 s
    counted from the end of the question)."""
    card = Card(store, publish, heard_seq, question, pages)
    prompt = tasks.answer(pages, turns, question, goals, settings.ANSWER_CHARS, settings.FOLLOW_UP_CHARS)
    started = time.monotonic()

    async def run():
        buffer = ""
        async for piece in llm.stream(prompt, max_tokens=300):
            buffer += piece
            while "\n" in buffer:
                raw, buffer = buffer.split("\n", 1)
                if raw.strip() and not await card.line(raw):
                    return
        if buffer.strip() and not await card.line(buffer):
            return
        await card.end("done")

    try:
        await asyncio.wait_for(run(), settings.CARD_DEADLINE_S if deadline is None else deadline)
    except asyncio.TimeoutError:
        await card.end("dropped", "timeout")
    except asyncio.CancelledError:
        await card.end("dropped", "cancelled")
        raise
    except Exception:  # noqa: BLE001 - provider failure: the card is dropped, the meeting goes on
        await card.end("dropped", "provider")
    return card, time.monotonic() - started
