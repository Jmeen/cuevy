"""Sentence checks before any model call (02 5.2, 6.1). No speaker is known: one room
microphone hears the seller and the customer alike.

Four signals mark what is probably the seller's own talk (02 6.1), so it is never taken for
the customer's question or answer:
- ``S`` the seller read out what the screen showed (a card line, a suggested question);
- ``G`` the seller asked one of the goal questions;
- ``D`` the seller explained the product: much of the turn is deck text, said as "저희 제품…";
- ``N`` a near voice: the louder of the meeting's two loudness groups (off unless S0 T2 says
  the room splits that way).
"""

import re
import unicodedata

from server import settings

BACKCHANNEL = re.compile(r"^(?:네+|예|아+|어+|음+|응|그렇죠|그쵸|맞아요|맞습니다|좋아요|좋네요|알겠습니다|"
                         r"감사합니다|오케이|okay|ok|yes|yeah|right|sure|i see|はい|そうですね)[.!?~ ]*$", re.I)
QUESTION_END = re.compile(r"(?:나요|까요|가요|죠|는요|은요|습니까|ㅂ니까|인가요|던가요|을까요|ㄹ까요|"
                          r"되나요|돼요\?|있나요|없나요|건가요|거예요\?|어때요|어떤가요)[?.!~ ]*$")
QUESTION_WORD = re.compile(r"(?:뭐|무엇|무슨|어떻게|어떤|얼마|언제|어디|왜|몇|누가|어느|"
                           r"\bwhat\b|\bhow\b|\bwhen\b|\bwhere\b|\bwhy\b|\bwhich\b|\bwho\b|\bcan you\b|"
                           r"\bdo you\b|\bdoes it\b|\bis there\b|\bare there\b|ですか|ますか|でしょうか)", re.I)
REQUEST = re.compile(r"(?:궁금|알려\s?주|설명해\s?주|말씀해\s?주|보여\s?주|가능할까|가능한가)")
YO_END = re.compile(r"요[.!~ ]*$")


def normalized(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text or ""))).strip()


def language(text):
    """ko, en, ja or und, as the existing pipeline decides (core/conversation_pipeline.py)."""
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    korean = len(re.findall(r"[가-힣]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if korean and korean >= latin / 2:
        return "ko"
    if latin >= 2:
        return "en"
    return "und"


def worth_reading(text):
    """Not a backchannel and long enough to mean something."""
    compact = normalized(text)
    return len(compact.replace(" ", "")) >= settings.MIN_SENTENCE_CHARS and not BACKCHANNEL.match(compact)


def question_form(text):
    """``strong``: a clear question; ``yo``: ends in 요 only, a question only in context; or None."""
    compact = normalized(text)
    if "?" in compact or QUESTION_END.search(compact) or QUESTION_WORD.search(compact) or REQUEST.search(compact):
        return "strong"
    if YO_END.search(compact):
        return "yo"
    return None


def grams(text, n=3):
    compact = re.sub(r"[\s.,!?~·]+", "", normalized(text).lower())
    if len(compact) < n:
        return {compact} if compact else set()
    return {compact[i:i + n] for i in range(len(compact) - n + 1)}


def containment(turn, shown):
    """Share of the turn's character trigrams found in a text that was on the screen."""
    mine = grams(turn)
    return len(mine & grams(shown)) / len(mine) if mine else 0.0


def read_off_screen(text, shown_texts):
    """Signal ``S``: the seller said something the screen had just suggested."""
    return any(containment(text, shown) >= settings.SHOWN_MATCH for shown in shown_texts if shown)


FIRST_PERSON = re.compile(r"저희\s?(?:제품|솔루션|서비스|플랫폼|툴|쪽에서)|저희가\s?(?:제공|지원|드리)|저희\s?\S+(?:은|는)\s?\S*(?:지원|제공)"
                          r"|\bwe (?:offer|provide|support)\b|\bour (?:product|platform|solution|service)\b", re.I)


def asked_goals(text, goals):
    """Signal ``G``: the goal items whose question the turn says (the seller asking it)."""
    return [goal["id"] for goal in goals
            if goal.get("question") and containment(text, goal["question"]) >= settings.GOAL_MATCH]


def deck_grams(pages):
    found = set()
    for page in pages:
        found |= grams(page["text"])
    return found


def explains_product(text, deck_trigrams):
    """Signal ``D``: the turn is mostly deck text, said as the seller's own product."""
    mine = grams(text)
    if not mine or not deck_trigrams or len(mine) < 6:
        return False
    overlap = len(mine & deck_trigrams) / len(mine)
    return overlap >= settings.DECK_OVERLAP_ALONE or (overlap >= settings.DECK_OVERLAP and bool(FIRST_PERSON.search(text)))


def near_voice(rms_db, earlier_rms):
    """Signal ``N``: louder than the midpoint of the meeting's two loudness groups."""
    values = [value for value in earlier_rms if value is not None]
    if not settings.NEAR_VOICE or rms_db is None or len(values) < settings.NEAR_VOICE_MIN_TURNS:
        return False
    low, high = min(values), max(values)
    for _ in range(10):  # two-means on one dimension
        middle = (low + high) / 2
        quiet = [v for v in values if v < middle] or [low]
        loud = [v for v in values if v >= middle] or [high]
        low, high = sum(quiet) / len(quiet), sum(loud) / len(loud)
    return high - low >= 6.0 and rms_db >= (low + high) / 2


def tags(text, shown_texts, goals=(), deck_trigrams=None, rms_db=None, earlier_rms=()):
    """The signals of one turn, and the goal items it asked (for ``G``)."""
    found = []
    if read_off_screen(text, shown_texts):
        found.append("S")
    asked = asked_goals(text, goals)
    if asked:
        found.append("G")
    if explains_product(text, deck_trigrams):
        found.append("D")
    if near_voice(rms_db, earlier_rms):
        found.append("N")
    return found, asked


def answer_candidate(text, turn_tags, best_search_score):
    """Whether the sentence goes to ``answer`` at all. A strong question always does; a 요
    sentence only when it touches the knowledge; what the seller read off the screen or a goal
    question the seller asked never."""
    if set(turn_tags) & set("SG") or not worth_reading(text):
        return False
    form = question_form(text)
    if form == "strong":
        return True
    return form == "yo" and best_search_score >= settings.SEARCH_FLOOR
