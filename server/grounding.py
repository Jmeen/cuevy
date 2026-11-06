"""Whether an answer line says what its page says (02 5.2 줄 검증). Code, not a model: the
last line of defence against a wrong number or a dropped condition reaching the customer.

Each clause of the line must lean on one clause of the page. A clause that only sets a
condition or an exception ("Basic을 제외하고", "계약을 체결하면") stays with the clause it
governs. A line clause leans on a page clause when:
- its numbers and Latin names are in it, and a number with a unit keeps unit and scale
  (100원 is not 100만원, "1 year" is 1년), next to the words the line puts before it;
- the things that turn a claim around are the same on both sides, both ways: negation,
  "only" (에서만), "except" (제외), a condition (계약 시, 경우), free or paid, and the period
  of a price (월 100만원 is not 연 100만원). The line may not drop one the page clause has nor
  add one it lacks, and what it restricts or conditions is what the page does;
- every Korean word of it is there too, as such or said the same way (SAME_MEANING). A word
  the page does not have cannot be checked, so the line fails; the answer prompt asks for the
  deck's own wording for this reason. In another language each Korean word must be backed by
  a page word through a small glossary, and the line needs a number or name to stand on.

Returns the passage the line leans on, or None. What it cannot catch: a paraphrase that keeps
every checked token and still changes the meaning. That is measured on the golden set (S2).
"""

import re

from server.detect import normalized

HANGUL = re.compile(r"[가-힣]")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9+\-]*")
TOKEN = re.compile(r"[가-힣]+|[A-Za-z][A-Za-z0-9+\-]*|\d+(?:[.,]\d+)*")
QUANTITY = re.compile(r"\d+(?:[.,]\d+)*(?:\s*(?:천|만|억|조|(?:k|m|b)(?![a-z])))?\s*(?:원|달러|\$|%|퍼센트|명|개월|개|건|회|"
                      r"시간|분|초|일|주|달|년|배|gb|tb|mb|users?|seats?|days?|hours?|months?|years?)?", re.I)
# A comma between digits (1,000) belongs to the number.
CLAUSE_END = re.compile(r"(?:,(?!\d)|(?<!\d),|[;，、])\s*|\s+(?:및|그리고|and|but)\s+"
                        r"|(?:(?<=하며)|(?<=되며)|(?<=이며)|(?<=으며)|(?<=하고)|(?<=되고)|(?<=이고)|(?<=않고)|(?<=없고)"
                        r"|(?<=지만)|(?<=으나))\s+", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n+|\s*[•·|]\s*")
LINE_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n+")
NOT_HANGUL_BEFORE = r"(?<![0-9가-힣])"
NOT_HANGUL_AFTER = r"(?![가-힣])"
# What turns a claim around. Each must be the same in the line and the clause it leans on.
TURNS = {
    "neg": re.compile(r"없|않|불가|미지원|미제공|미포함|(?<![가-힣])못\s?[가-힣]|지\s?못|(?<![가-힣])안\s?(?:되|돼|됨|합|해|함|하)"
                      r"|\bnot\b|\bno\b|n't|unsupported|\bwithout\b|\bcannot\b", re.I),
    "only": re.compile(r"에서만|에만|만\s?(?:지원|가능|제공|사용|해당)|한정|전용|\bonly\b|\bexclusive(?:ly)?\b", re.I),
    "except": re.compile(r"제외|외에는|말고|\bexcept\b|\bexcluding\b|\bother than\b", re.I),
    "cond": re.compile(r"경우|조건|" + NOT_HANGUL_BEFORE + r"시(?:에는|에)?" + NOT_HANGUL_AFTER
                       + r"|(?:할|일|될)\s?때|(?:하|되|이|으|시|라)면(?=\s|,|$)|(?<![가-힣])단[,\s]"
                       r"|\bif\b|\bwhen\b|\bunless\b|\bprovided\b|\bupon\b", re.I),
    "free": re.compile(r"무료|무상|공짜|\bfree\b|\bno charge\b", re.I),
    "paid": re.compile(r"유료|유상|과금|(?:별도|추가)\s?(?:비용|요금)|\bpaid\b|\bextra (?:cost|charge|fee)\b", re.I),
}
MARKED = ("only", "except", "cond")  # what these restrict must be what the page restricts
# "No cost" is free, not a negation: 비용 없이 이용 가능 and 무료로 이용 가능 say the same.
NO_COST = re.compile(r"(?:추가\s?|별도\s?)?(?:비용|요금)(?:은|이|도)?\s?(?:없이|없습니다|없어요|없음|없고|없으며|들지\s?않[가-힣]*)"
                     r"|\bno (?:extra |additional )?(?:cost|charge|fee)\b|\bat no cost\b", re.I)
PERIODS = {
    "month": re.compile(NOT_HANGUL_BEFORE + r"월" + NOT_HANGUL_AFTER + r"|월간|매월|매달|월별|\bmonthly\b|per month|/mo(?:nth)?\b", re.I),
    "year": re.compile(NOT_HANGUL_BEFORE + r"연" + NOT_HANGUL_AFTER + r"|연간|매년|" + NOT_HANGUL_BEFORE + r"년간"
                       r"|\bannual(?:ly)?\b|\byearly\b|per year|/y(?:ea)?r\b", re.I),
    "week": re.compile(NOT_HANGUL_BEFORE + r"주간|매주|\bweekly\b|per week", re.I),
    "day": re.compile(NOT_HANGUL_BEFORE + r"일간|매일|\bdaily\b|per day", re.I),
}
UNIT_NAMES = [("years", "년"), ("year", "년"), ("months", "개월"), ("month", "개월"), ("달", "개월"),
              ("days", "일"), ("day", "일"), ("hours", "시간"), ("hour", "시간"), ("users", "명"), ("user", "명"),
              ("seats", "명"), ("seat", "명"), ("퍼센트", "%"), ("$", "달러")]
# Endings and particles cut from a Korean word before it is looked up, longest first.
SUFFIXES = sorted(["입니다", "합니다", "됩니다", "습니다", "드립니다", "했습니다", "됐습니다", "하여", "해서", "하며",
                   "되며", "되고", "하는", "되는", "하실", "되실", "된다", "한다", "된", "해", "해요", "돼요", "이에요", "예요", "에서만",
                   "에서는", "에서", "에게", "으로는", "으로", "로는", "에는", "에도", "에만", "까지", "부터", "하고",
                   "이고", "이며", "할", "될", "만", "은", "는", "이", "가", "을", "를", "도", "의", "에", "와", "과",
                   "로", "요", "고"], key=len, reverse=True)
ENDINGS_ALONE = {"입니다", "합니다", "됩니다", "습니다", "있습니다", "드립니다", "해요", "돼요", "예요", "이에요", "있어요",
                 "있으며", "있고", "까지", "부터", "으로", "에서", "에게", "처럼",
                 "현재",  # says nothing about the product
                 # negation is checked as a turn, not as a word
                 "않습니다", "않아요", "않고", "않으며", "못합니다", "못해요", "없습니다", "없어요", "없이", "없고", "없으며"}
# The same thing said another way in an answer line and on a page.
SAME_MEANING = {"가능": ["할 수", "수 있", "가능"], "다른": ["그 외", "기타", "다른"], "보유": ["취득", "획득", "보유"],
                "제공": ["제공", "드립", "포함"], "걸립": ["소요", "걸립"], "소요": ["걸립", "소요"],
                "받을": ["제공", "받"], "받으실": ["제공", "받"], "이용": ["이용", "사용", "쓸 수"], "사용": ["사용", "이용"],
                "무료": ["무료", "무상", "비용 없", "비용은 없", "비용이 없", "요금 없", "요금은 없"], "최대": ["최대", "까지"],
                "기간": ["기간", "년간", "개월간", "일간", "동안"]}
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


def _content_words(line):
    """Korean words that carry meaning: units of a quantity (1개월, 100만원) and bare verb
    endings left after it are not among them."""
    rest = QUANTITY.sub(" ", normalized(line))
    words = [stem(word) for word in re.findall(r"[가-힣]+", rest)]
    return [word for word in words if len(word) >= 2 and word not in ENDINGS_ALONE]


def sentences(text):
    """Sentences, cut before the whitespace is normalised: a line break on the page (after a
    heading, between items) ends a sentence too."""
    parts = [normalized(part) for line in str(text or "").splitlines() for part in SENTENCE_END.split(line)]
    return [part for part in parts if len(part) >= 2] or [normalized(text)]


def _governs(part):
    """The part belongs with what follows: it only sets a condition or exception for it
    (제외하고, 체결하면), or it is one item of a list ("Salesforce, HubSpot과 연동")."""
    words = part.split()
    return bool(words) and (len(words) == 1 or bool(TURNS["except"].search(words[-1]) or TURNS["cond"].search(words[-1])))


def clauses(sentence):
    """The sentence cut where one claim ends; a part that governs the next stays with it."""
    merged = []
    for part in (part.strip() for part in CLAUSE_END.split(sentence)):
        if not part:
            continue
        if merged and _governs(merged[-1]):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


def turns(text):
    """What in the text turns a claim around, and the period of a price in it."""
    text = NO_COST.sub(" 무료 ", text)
    found = {name for name, pattern in TURNS.items() if pattern.search(text)}
    return found, {name for name, pattern in PERIODS.items() if pattern.search(text)}


def _units(page_text):
    """The page's clauses, each with the sentence it is from. Words of two clauses never make
    one claim, even when both say the same kind of thing ("SSO의 보관 기간은 1년이며 SCIM의
    보관 기간은 2년" gives no "SSO … 2년")."""
    return [(part, sentence) for sentence in sentences(page_text) for part in (clauses(sentence) or [sentence])]


def _contains(passage, token):
    passage = passage.lower()
    if re.fullmatch(r"[a-z0-9+\-.]+", token):
        return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", passage) is not None
    return token in passage


def _before(text, position, latin_only=False):
    """The (up to) two words the text puts right before ``position``, in the same clause and
    not counting another quantity ("월 100만원이며, 최대 50명" gives 최대 for 50명, not 만원)."""
    prefix = QUANTITY.sub(" ", CLAUSE_END.split(text[:position])[-1])
    found = [m.group(0) for m in TOKEN.finditer(prefix) if not NUMBER.fullmatch(m.group(0))]
    words = [stem(w) for w in found if (LATIN.fullmatch(w) or len(stem(w)) >= 2)
             and (not latin_only or LATIN.fullmatch(w))]
    return words[-2:]


def _neighbours(line, position, latin_only):
    """The two words before a quantity; the one right after if there are none.
    "기본 가격은 100원" gives 기본, 가격."""
    before = _before(line, position, latin_only)
    if before:
        return before
    after = [stem(w) for w in TOKEN.findall(line[position:]) if not NUMBER.fullmatch(w)
             and (LATIN.fullmatch(w) or len(stem(w)) >= 2) and (not latin_only or LATIN.fullmatch(w))]
    return after[:1]


def _quantities_bound(line, page_text, same_language):
    """Each quantity sits in one page clause with the words the line puts before it."""
    page_clauses = [clause for sentence in sentences(page_text) for clause in clauses(sentence)]
    page = normalized(page_text)
    for match in QUANTITY.finditer(line):
        quantity = _quantity(match.group(0))
        # Only words the page has bind: a paraphrase word (가용성 for SLA) binds nothing, a
        # page word from another clause (기본 next to 추가 가격의 100원) does.
        words = [w for w in _neighbours(line, match.start(), latin_only=not same_language) if _contains(page, w)]
        holders = [c for c in page_clauses if quantity in _quantities(c) or quantity in _numbers(c)]
        if not any(all(_contains(c, word) for word in words) for c in holders):
            return False
    return True


def _turns_agree(clause, unit, page):
    """Negation, only, except, condition, free or paid: the same on both sides. A price's
    period too; a clause without a number may leave the period out."""
    line_turns, line_periods = turns(clause)
    unit_turns, unit_periods = turns(unit)
    if line_turns != unit_turns:
        return False
    if _numbers(clause) and line_periods != unit_periods:
        return False
    if not line_periods <= unit_periods:
        return False
    # What the line restricts or conditions (Basic 플랜에서만, 연간 계약 시) is what this clause
    # of the page does: the words before the marker, where the page has them, are in it.
    for name in MARKED:
        for match in TURNS[name].finditer(clause):
            if not all(_contains(unit, word) for word in _before(clause, match.start()) if _contains(page, word)):
                return False
    return True


def _backed(unit, words):
    """Every Korean word of the clause is in the unit, as such or said the same way. Half of
    them was not enough: "SSO는 해지 가능" leaned on "SSO는 연동 가능"."""
    return all(any(_contains(unit, form) for form in SAME_MEANING.get(word, [word])) for word in words)


def _unit_for(clause, units, page, same_language):
    """The page clause (or sentence) a clause of the answer leans on, and its sentence."""
    for unit, sentence in units:
        if not all(_contains(unit, word) for word in _words(clause)):
            continue
        if not _numbers(clause) <= _numbers(unit):
            continue
        if not _turns_agree(clause, unit, page):
            continue
        words = _content_words(clause)
        if same_language:
            if not _backed(unit, words):
                continue
        elif not all(any(_contains(unit, english) for english in GLOSSARY.get(word, ())) for word in words):
            continue
        return sentence
    return None


def _line_clauses(line):
    parts = [part.strip() for part in LINE_SENTENCE_END.split(line) if part.strip()]
    return [clause for part in parts for clause in clauses(part.rstrip(".!?。"))] or [line]


def grounded(line, page_text):
    line = normalized(line)
    if not line:
        return None
    page = normalized(page_text)
    if not _numbers(line) <= _numbers(page):
        return None
    if any(q not in _quantities(page_text) for q in _quantities(line) if not q.replace(".", "").isdigit()):
        return None
    # Same language here means both are Korean or neither is: a Korean line full of English
    # product names is still a Korean line, and its Korean words can only be checked on a
    # Korean page.
    same_language = bool(HANGUL.search(line)) == bool(HANGUL.search(page_text))
    if not _quantities_bound(line, page_text, same_language):
        return None
    if not same_language:
        anchors = (len(_numbers(line)) + len(_words(line))
                   + sum(1 for q in _quantities(line) if not q.replace(".", "").isdigit()))
        if anchors < MIN_ANCHORS_ACROSS_LANGUAGES:
            return None
    # Each clause of the line leans on one page clause: two clauses' words never mix into one
    # claim ("도입은 무료" from "도입은 2주" and "교육은 무료"), and a negation or condition
    # of one never counts for another ("SSO는 지원하며 SCIM은 지원하지 않습니다").
    units = _units(page_text)
    leaned = []
    for clause in _line_clauses(line):
        sentence = _unit_for(clause, units, page, same_language)
        if sentence is None:
            return None
        if sentence not in leaned:
            leaned.append(sentence)
    return " ".join(leaned)
