"""Turn a raw question or claim into a subject search.

The catalog query uses the subject and the point being asked. It is not the
raw sentence, and a counter-search is not the words "evidence against"
plus that sentence.
"""
from __future__ import annotations

import re

from app.services.factcheck.text import tokens

STOP = {
    "the", "and", "for", "that", "this", "with", "from", "was", "were", "are", "is",
    "did", "does", "do", "what", "when", "where", "who", "whom", "which", "why",
    "how", "can", "could", "would", "should", "has", "have", "had", "been", "being",
    "into", "onto", "than", "then", "them", "they", "their", "there", "about",
    "after", "before", "over", "under", "between", "through", "during", "without",
    "a", "an", "of", "to", "in", "on", "by", "or", "as", "at", "it", "its",
    "not", "no", "yes",
}
WEAK = {
    "prevent", "prevents", "preventing", "infection", "infections", "publish",
    "published", "remain", "cause", "causes", "make", "makes", "made", "show",
    "shows", "shown", "say", "says", "said", "claim", "claims", "decide",
    "decided", "decision", "lower", "lowered", "raise", "raised",
}
OPEN_START = re.compile(r"^\s*(when|where|who|whom|whose|what|which|how)\b", re.I)


def content_terms(text: str) -> list[str]:
    ordered = []
    seen = set()
    for token in re.findall(r"[a-z0-9]+", (text or "").casefold()):
        if len(token) < 4 or token in STOP or token in seen:
            continue
        seen.add(token)
        ordered.append(token)
    return ordered


def distinctive_terms(text: str) -> list[str]:
    terms = [term for term in content_terms(text) if term not in WEAK]
    return terms or content_terms(text)


def is_open_question(text: str) -> bool:
    return bool(OPEN_START.search(text or ""))


def subject_query(text: str) -> str:
    terms = distinctive_terms(text)
    return " ".join(terms[:8]) if terms else (text or "").strip()


def counter_query(text: str) -> str:
    terms = distinctive_terms(text)
    if not terms:
        return (text or "").strip()
    if is_open_question(text):
        return " ".join(terms[:8])
    return " ".join(terms[:6] + ["does", "not"])


def addresses_point(query: str, passage: str | None, title: str | None = None) -> bool:
    """True when the passage itself addresses the point being asked."""
    if not passage or not passage.strip():
        return False
    needed = distinctive_terms(query)
    if not needed:
        return False
    passage_tokens = tokens(passage)
    title_tokens = tokens(title)
    key = [term for term in needed if len(term) >= 7] or [term for term in needed if len(term) >= 6] or needed
    passage_hits = [term for term in needed if term in passage_tokens]
    if is_open_question(query):
        if not any(term in passage_tokens or term in title_tokens for term in key):
            return False
        if passage_hits:
            return True
        return bool(re.search(r"\b1[0-9]{3}\b|\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\b", passage, re.I))
    return all(term in passage_tokens for term in key)
