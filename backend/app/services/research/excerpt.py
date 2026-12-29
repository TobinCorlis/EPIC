"""Pick a complete passage that bears on the point. Never invent a quote."""
from __future__ import annotations

import re

from app.services.factcheck.text import jaccard
from app.services.research.query import addresses_point, term_keys

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_ABBREV = re.compile(
    r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|v|U\.S|U\.K|E\.U|e\.g|i\.e|etc|No|Fig|al)\.",
    re.I,
)
_TIMESTAMP = re.compile(r"\b\d{1,2}:\d{2}:\d{2}\b")


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    protected = _ABBREV.sub(lambda match: match.group(0).replace(".", "\u2024"), cleaned)
    parts = [part.replace("\u2024", ".").strip() for part in _SENTENCE.split(protected) if part.strip()]
    return parts


def complete_passage(text: str) -> bool:
    passage = (text or "").strip()
    if len(passage) < 40 or len(passage.split()) < 8:
        return False
    if passage[-1] not in ".!?":
        return False
    if passage.endswith("?") and "." not in passage and "!" not in passage:
        return False
    if _TIMESTAMP.search(passage):
        return False
    if re.fullmatch(r"[\d:.\sAPMapm/-]+", passage):
        return False
    letters = sum(ch.isalpha() for ch in passage)
    if letters < 24 or letters / max(len(passage), 1) < 0.55:
        return False
    if passage.count("{") + passage.count("}") >= 2:
        return False
    return True


def _windows(text: str) -> list[str]:
    sentences = split_sentences(text)
    windows = []
    for index, sentence in enumerate(sentences):
        for width in (1, 2, 3):
            chunk = sentences[index:index + width]
            if len(chunk) < width:
                continue
            passage = " ".join(chunk)
            if complete_passage(passage):
                windows.append(passage)
    return windows


def bearing_passage(text: str | None, query: str, limit: int = 700, title: str | None = None) -> str | None:
    """Return a verbatim passage of one to three sentences that addresses the point."""
    if not text or not text.strip():
        return None
    compact = re.sub(r"\s+", " ", text)
    candidates = []
    for passage in _windows(text):
        if passage not in text and passage not in compact:
            continue
        if title and passage.strip().casefold() == title.strip().casefold():
            continue
        if not addresses_point(query, passage, title):
            continue
        candidates.append(passage)
    if not candidates:
        return None
    needed = term_keys(query)

    def rank(passage: str) -> tuple:
        covered = len(needed & term_keys(passage))
        return (covered, jaccard(passage, query), -len(passage))

    chosen = max(candidates, key=rank)
    if len(chosen) <= limit:
        return chosen
    clipped = chosen[:limit].rsplit(" ", 1)[0]
    if clipped and (clipped in text or clipped in compact) and complete_passage(clipped + "."):
        return clipped
    return chosen if chosen in text or chosen in compact else None


def direction_for(query: str, passage: str | None, title: str | None = None) -> tuple[str, float]:
    """Without a model, direction stays unknown. A keyword is not a judgment."""
    overlap = jaccard(query, passage)
    return "unknown", overlap


def answer_given(query: str, passage: str | None) -> str | None:
    """An open question is not answered by the mere presence of a date."""
    return None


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
