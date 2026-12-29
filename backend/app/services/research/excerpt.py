"""Pick a verbatim excerpt from retrieved text. Never invent a passage."""
from __future__ import annotations

import re

from app.services.factcheck.text import jaccard, tokens

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
NEGATION = {
    "not",
    "no",
    "never",
    "neither",
    "nor",
    "without",
    "failed",
    "fails",
    "failure",
    "against",
    "contrary",
    "disproved",
    "refuted",
    "unlikely",
    "absent",
    "lack",
    "lacks",
    "lacking",
    "unable",
    "cannot",
    "denied",
    "deny",
}


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    parts = [part.strip() for part in _SENTENCE.split(cleaned) if part.strip()]
    return parts or [cleaned]


def verbatim_excerpt(text: str | None, query: str, limit: int = 420) -> str | None:
    """Return a sentence that actually appears in the retrieved text."""
    if not text or not text.strip():
        return None
    sentences = split_sentences(text)
    ranked = sorted(sentences, key=lambda sentence: jaccard(sentence, query), reverse=True)
    chosen = ranked[0] if ranked else None
    if not chosen:
        snippet = text.strip()[:limit]
        return snippet if snippet and snippet in text else None
    if chosen not in text and chosen not in re.sub(r"\s+", " ", text):
        # Keep only text that is present in the retrieved body.
        compact = re.sub(r"\s+", " ", text)
        if chosen not in compact:
            return compact[:limit] if compact else None
    if len(chosen) > limit:
        clipped = chosen[:limit].rsplit(" ", 1)[0]
        compact = re.sub(r"\s+", " ", text)
        if clipped and (clipped in text or clipped in compact):
            return clipped
        return chosen[:limit]
    return chosen


def stance_for(query: str, excerpt: str | None, title: str | None) -> tuple[str, float]:
    """Classify direction from the retrieved words. A hit is not proof."""
    blob = " ".join(part for part in (excerpt, title) if part)
    overlap = jaccard(query, blob)
    query_tokens = tokens(query)
    excerpt_tokens = tokens(blob)
    negated = bool(excerpt_tokens & NEGATION) and bool(query_tokens & excerpt_tokens)
    query_negated = bool(query_tokens & NEGATION)
    if overlap < 0.12:
        return "contextualizes", overlap
    if negated and not query_negated:
        return "contradicts", overlap
    if query_negated and not negated and overlap >= 0.2:
        return "contradicts", overlap
    if overlap >= 0.22:
        return "supports", overlap
    return "contextualizes", overlap


def scope_note(excerpt: str | None, geography: str | None, timeframe: str | None, population: str | None) -> str | None:
    notes = []
    blob = (excerpt or "").casefold()
    if geography and geography.strip() and geography.strip().casefold() not in blob:
        notes.append(f"The retrieved text does not mention the entered geography ({geography.strip()}).")
    if timeframe and timeframe.strip() and timeframe.strip().casefold() not in blob:
        notes.append(f"The retrieved text does not mention the entered timeframe ({timeframe.strip()}).")
    if population and population.strip() and population.strip().casefold() not in blob:
        notes.append(f"The retrieved text does not mention the entered population ({population.strip()}).")
    if not notes:
        return None
    return "Scope mismatch needs review. " + " ".join(notes)
