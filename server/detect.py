"""Sentence checks before any model call (02 5.2, 6.1). No speaker is known: one room
microphone hears the seller and the customer alike.

S1 has the screen-text signal ``S``. The goal-question ``G``, product-explanation ``D`` and
near-voice ``N`` signals come with goal tracking in S2.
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


def tags(text, shown_texts):
    found = []
    if read_off_screen(text, shown_texts):
        found.append("S")
    return found


def answer_candidate(text, turn_tags, best_search_score):
    """Whether the sentence goes to ``answer`` at all. A strong question always does; a 요
    sentence only when it touches the knowledge; anything the seller read off the screen never."""
    if "S" in turn_tags or not worth_reading(text):
        return False
    form = question_form(text)
    if form == "strong":
        return True
    return form == "yo" and best_search_score >= settings.SEARCH_FLOOR
