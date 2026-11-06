"""Whether an answer line says what its page says (02 5.2 줄 검증). Code, not a model: the
last line of defence against a wrong number or a dropped condition reaching the customer.

A line passes only if each of its clauses leans on one page sentence:
- every number is one of the page's, and a number with a unit keeps unit and scale
  (100원 is not 100만원, "1 year" is 1년);
- each quantity sits in one page clause together with the (up to two) words the line puts
  before it (기본 가격은 100원 needs a clause with 기본, 가격 and 100원);
- each clause of the line leans on one page sentence: its Latin names and numbers are in it,
  and in the page's own language its Korean words are too (as such or said the same way;
  half of them when a number or name already ties the clause to the sentence, all of them
  when nothing does);
- negation agrees with the passage, a restriction there ("에서만", "only") stays one in the
  line, and what the line restricts is what the page restricts (Basic 플랜에서만 needs
  Basic in the sentence that says 에서만);
- a line in another language than the page needs a number or name to stand on, and each of
  its Korean words must be backed by a page word through a small glossary; a Korean word the
  glossary does not know cannot be checked, so such a line fails.

Returns the passage the line leans on, or None. What it cannot catch: a paraphrase that keeps
every checked token and still changes the meaning. That is measured on the golden set (S2).
"""

import re

from server.detect import normalized

HANGUL = re.compile(r"[가-힣]")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9+\-]*")
TOKEN = re.compile(r"[가-힣]+|[A-Za-z][A-Za-z0-9+\-]*|\d+(?:[.,]\d+)*")
NEGATION = re.compile(r"없|않|불가|미지원|미제공|안\s?됩|안\s?돼|\bnot\b|\bno\b|n't|unsupported|\bwithout\b", re.I)
RESTRICTION = re.compile(r"에서만|에만|만\s?(?:지원|가능|제공|사용)|한정|제외|단[,\s]|조건|\bonly\b|\bexcept\b|\bexclusive", re.I)
QUANTITY = re.compile(r"\d+(?:[.,]\d+)*(?:\s*(?:천|만|억|조|(?:k|m|b)(?![a-z])))?\s*(?:원|달러|\$|%|퍼센트|명|개월|개|건|회|"
                      r"시간|분|초|일|주|달|년|배|gb|tb|mb|users?|seats?|days?|hours?|months?|years?)?", re.I)
CLAUSE_END = re.compile(r"[,;，、]\s*|\s+(?:및|그리고|and)\s+", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n+|\s*[•·|]\s*")
UNIT_NAMES = [("years", "년"), ("year", "년"), ("months", "개월"), ("month", "개월"), ("달", "개월"),
              ("days", "일"), ("day", "일"), ("hours", "시간"), ("hour", "시간"), ("users", "명"), ("user", "명"),
              ("seats", "명"), ("seat", "명"), ("퍼센트", "%"), ("$", "달러")]
# Endings and particles cut from a Korean word before it is looked up, longest first.
SUFFIXES = sorted(["입니다", "합니다", "됩니다", "습니다", "드립니다", "했습니다", "됐습니다", "하여", "해서", "하며",
                   "되며", "되고", "하는", "되는", "해", "해요", "돼요", "이에요", "예요", "에서만", "에서는",
                   "에서", "에게", "으로는", "으로", "로는", "에는", "에도", "에만", "까지", "부터", "하고", "이고", "이며",
                   "만", "은", "는", "이", "가", "을", "를", "도", "의", "에", "와", "과", "로", "요", "고"], key=len, reverse=True)
MIN_ANCHORS_ACROSS_LANGUAGES = 1
# Korean words an answer to a non-Korean page may use, with the page words that back them.
# A Korean word not listed here cannot be checked against such a page, so the line fails.
GLOSSARY = {
    "지원": ["support", "supports", "supported", "compatible"], "가능": ["can", "available", "possible", "supports"],
    "제공": ["provide", "provides", "provided", "offer", "offers", "includes"],
    "포함": ["include", "includes", "included"], "플랜": ["plan", "plans", "tier"],
    "요금": ["price", "pricing", "fee", "cost"], "가격": ["price", "pricing", "cost"], "비용": ["cost", "fee", "price"],
    "무료": ["free"], "유료": ["paid"], "보관": ["keep", "kept", "retain", "retained", "retention", "store", "stored"],
    "감사": ["audit"], "로그": ["log", "logs"], "설치형": ["on-prem", "on-premise", "on-premises", "self-hosted"],
    "클라우드": ["cloud"], "연동": ["integration", "integrations", "integrate", "integrates", "connect"],
    "사용자": ["user", "users"], "동시": ["concurrent", "simultaneous"],
    "인증": ["certification", "certified", "authentication", "auth"], "암호화": ["encryption", "encrypted", "encrypt"],
    "백업": ["backup", "backups"], "별도": ["separate", "separately", "additional"],
    "협의": ["negotiate", "negotiated", "negotiation", "discuss"], "기간": ["period", "duration"],
    "버전": ["version"], "방식": ["via", "using", "through"], "최대": ["up", "max", "maximum"],
}


def _numbers(text):
    return {number.replace(",", "") for number in NUMBER.findall(text)}


def _words(text):
    return {word.lower() for word in LATIN.findall(text) if len(word) > 1}


def _quantity(raw):
    quantity = re.sub(r"[\s,]", "", raw).lower()
    for name, canonical in UNIT_NAMES:
        if quantity.endswith(name):
            return quantity[: -len(name)] + canonical
    return quantity


def _quantities(text):
    return {_quantity(match.group(0)) for match in QUANTITY.finditer(normalized(text))}


def stem(word):
    if not re.fullmatch(r"[가-힣]+", word):
        return word.lower()
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 2:
            return word[: -len(suffix)]
    return word


ENDINGS_ALONE = {"입니다", "합니다", "됩니다", "습니다", "있습니다", "드립니다", "해요", "돼요", "예요", "이에요", "있어요",
                 "까지", "부터", "으로", "에서", "에게", "처럼"}
# The same thing said another way in an answer line and on a page.
SAME_MEANING = {"가능": ["할 수", "수 있", "가능"], "다른": ["그 외", "기타", "다른"], "보유": ["취득", "획득", "보유"],
                "제공": ["제공", "드립", "포함"], "걸립": ["소요", "걸립"], "소요": ["걸립", "소요"]}
WORD_SHARE = 0.5  # of an answer line's Korean words that a Korean page must back


def _content_words(line):
    """Korean words that carry meaning: units of a quantity (1개월, 100만원) and bare verb
    endings left after it are not among them."""
    rest = QUANTITY.sub(" ", normalized(line))
    words = [stem(word) for word in re.findall(r"[가-힣]+", rest)]
    return [word for word in words if len(word) >= 2 and word not in ENDINGS_ALONE]


def sentences(text):
    return [part.strip() for part in SENTENCE_END.split(normalized(text)) if len(part.strip()) >= 2] or [normalized(text)]


def _contains(passage, token):
    passage = passage.lower()
    if re.fullmatch(r"[a-z0-9+\-.]+", token):
        return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", passage) is not None
    return token in passage


def _neighbours(line, position, latin_only):
    """The (up to) two words the line puts right before ``position``; the one right after if
    there are none. "기본 가격은 100원" gives 기본, 가격."""
    def words(text):
        found = [m.group(0) for m in TOKEN.finditer(text) if not NUMBER.fullmatch(m.group(0))]
        return [stem(w) for w in found
                if (LATIN.fullmatch(w) or len(stem(w)) >= 2) and (not latin_only or LATIN.fullmatch(w))]
    before = words(line[:position])
    return before[-2:] if before else words(line[position:])[:1]


def clauses(sentence):
    return [part.strip() for part in CLAUSE_END.split(sentence) if part.strip()]


def _quantities_bound(line, page_sentences, same_language):
    """Each quantity sits in one page clause with the words the line puts before it."""
    page_clauses = [clause for sentence in page_sentences for clause in clauses(sentence)]
    page = " ".join(page_sentences)
    for match in QUANTITY.finditer(normalized(line)):
        quantity = _quantity(match.group(0))
        # Only words the page has bind: a paraphrase word (가용성 for SLA) binds nothing, a
        # page word from another clause (기본 next to 추가 가격의 100원) does.
        words = [w for w in _neighbours(normalized(line), match.start(), latin_only=not same_language)
                 if _contains(page, w)]
        holders = [c for c in page_clauses if quantity in _quantities(c) or quantity in _numbers(c)]
        if not any(all(_contains(c, word) for word in words) for c in holders):
            return False
    return True


def _restriction_bound(line, page_sentences):
    match = RESTRICTION.search(line)
    if not match:
        return True
    words = [word for word in TOKEN.findall(line[:match.start()]) if not NUMBER.fullmatch(word)]
    restricted = [stem(word) for word in words if LATIN.fullmatch(word) or len(stem(word)) >= 2][-2:]
    holders = [s for s in page_sentences if RESTRICTION.search(s)]
    return any(all(_contains(s, word) for word in restricted) for s in holders)


def _backed(sentence, words, anchored):
    """The clause's Korean words are in the sentence (as such or said the same way): at least
    WORD_SHARE of them when a number or name already ties the clause to it, all of them when
    nothing does. A clause made of words the page never uses fails."""
    if not words:
        return True
    found = sum(1 for word in words if any(_contains(sentence, form) for form in SAME_MEANING.get(word, [word])))
    return found / len(words) >= (WORD_SHARE if anchored else 1.0)


def _sentence_for(clause, page_sentences, same_language):
    """The page sentence a clause of the answer leans on, or None."""
    for sentence in page_sentences:
        if not all(_contains(sentence, word) for word in _words(clause)):
            continue
        if not _numbers(clause) <= _numbers(sentence):
            continue
        if bool(NEGATION.search(clause)) != bool(NEGATION.search(sentence)):
            continue
        words = _content_words(clause)
        if same_language:
            if not _backed(sentence, words, anchored=bool(_words(clause) or _numbers(clause))):
                continue
        elif not all(any(_contains(sentence, english) for english in GLOSSARY.get(word, ())) for word in words):
            continue
        return sentence
    return None


def grounded(line, page_text):
    line = normalized(line)
    if not line:
        return None
    page_sentences = sentences(page_text)
    page = normalized(page_text).lower()
    if not _numbers(line) <= _numbers(page):
        return None
    if any(q not in _quantities(page_text) for q in _quantities(line) if not q.replace(".", "").isdigit()):
        return None
    # Same language here means both are Korean or neither is: a Korean line full of English
    # product names is still a Korean line, and its Korean words can only be checked on a
    # Korean page.
    same_language = bool(HANGUL.search(line)) == bool(HANGUL.search(page_text))
    if not _quantities_bound(line, page_sentences, same_language) or not _restriction_bound(line, page_sentences):
        return None
    if not same_language:
        anchors = (len(_numbers(line)) + len(_words(line))
                   + sum(1 for q in _quantities(line) if not q.replace(".", "").isdigit()))
        if anchors < MIN_ANCHORS_ACROSS_LANGUAGES:
            return None
    # Each clause of the line leans on one page sentence: two sentences' words never mix
    # into one claim ("도입은 무료" from "도입은 2주" and "교육은 무료").
    leaned = []
    for clause in clauses(line) or [line]:
        sentence = _sentence_for(clause, page_sentences, same_language)
        if sentence is None:
            return None
        if sentence not in leaned:
            leaned.append(sentence)
    if any(RESTRICTION.search(sentence) for sentence in leaned) and not RESTRICTION.search(line):
        return None
    return " ".join(leaned)
