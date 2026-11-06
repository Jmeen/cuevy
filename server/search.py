"""Page search without vectors (02 7.2-7.3): character n-gram BM25 over deck pages.

Knowledge small enough goes into the answer whole and is not searched at all. Indexes are
built in memory from page text on demand; decks are tens to a few hundred pages.
"""

import math
import re
import unicodedata
from collections import Counter

from server import settings

K1, B = 1.2, 0.75
WORD = re.compile(r"[a-z0-9]+|[^\sa-z0-9]+")


def tokens(text):
    """Latin and digit runs stay whole (``SOC 2`` also as ``soc2``); other runs become character
    bigrams and trigrams, so Korean matches without a morphological analyser."""
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    out = []
    words = WORD.findall(text)
    for index, word in enumerate(words):
        if re.fullmatch(r"[a-z0-9]+", word):
            out.append(word)
            if index + 1 < len(words) and re.fullmatch(r"\d+", words[index + 1]):
                out.append(word + words[index + 1])
            continue
        word = re.sub(r"[^\w]", "", word)
        if len(word) == 1:
            out.append(word)
        out.extend(word[i:i + 2] for i in range(len(word) - 1))
        out.extend(word[i:i + 3] for i in range(len(word) - 2))
    return out


class Index:
    def __init__(self, docs):
        """``docs``: list of dicts with ``text``; returned as they are."""
        self.docs = docs
        # A page is found by its text and by the questions the deck brief expects it to answer
        # (02 7.2: the bridge when a customer says it in other words).
        self.terms = [Counter(tokens(doc["text"] + " " + " ".join(doc.get("questions", ())))) for doc in docs]
        self.lengths = [sum(counts.values()) for counts in self.terms]
        self.average = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        frequency = Counter()
        for counts in self.terms:
            frequency.update(counts.keys())
        total = len(docs)
        self.idf = {term: math.log(1 + (total - n + 0.5) / (n + 0.5)) for term, n in frequency.items()}

    def search(self, query, limit):
        wanted = Counter(tokens(query))
        scored = []
        for index, counts in enumerate(self.terms):
            score = 0.0
            for term, weight in wanted.items():
                tf = counts.get(term)
                if not tf:
                    continue
                norm = K1 * (1 - B + B * self.lengths[index] / (self.average or 1))
                score += weight * self.idf[term] * tf * (K1 + 1) / (tf + norm)
            if score > 0:
                scored.append((score, index))
        scored.sort(reverse=True)
        return [(round(score, 3), self.docs[index]) for score, index in scored[:limit]]


def estimated_tokens(pages):
    return sum(len(page["text"]) for page in pages) / settings.CHARS_PER_TOKEN


def context_pages(pages, question, previous="", index=None):
    """Pages for an answer and the best search score. Knowledge small enough goes in whole.
    ``index``: the meeting's prebuilt index of ``pages``, so a turn does not rebuild it."""
    if not pages:
        return [], 0.0
    index = index or Index(pages)
    query = question
    if re.match(r"^\s*(?:그|그건|그거|그럼|그러면|그것|이건|저건|that|it)\b", question, re.I) and previous:
        query = previous + " " + question
    if estimated_tokens(pages) <= settings.WHOLE_CONTEXT_TOKENS:
        best = index.search(query, 1)
        return pages, (best[0][0] if best else 0.0)
    found = index.search(query, settings.SEARCH_PAGES)
    return [page for _, page in found], (found[0][0] if found else 0.0)
