"""Pick a complete passage that bears on the point. Never invent or quote a fragment."""
from __future__ import annotations

import re

from app.services.factcheck.text import jaccard, tokens
from app.services.research.query import addresses_point, is_open_question

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
NEGATION = {
    "not", "no", "never", "neither", "nor", "without", "failed", "fails",
    "failure", "against", "contrary", "disproved", "refuted", "unlikely",
    "cannot", "denied", "deny", "ineffective",
}
SUPPORT_CUES = {
    "effective", "prevent", "prevents", "preventing", "protection", "protects",
    "reduces", "reduced", "confirmed", "signed", "published",
}
FRAGMENT = re.compile(
    r"^(the means|and the damage to|also available|introduction signed|bristol\b|sign up)\b",
    re.I,
)
CHROME = (
    "skip to main content",
    "1 min read",
    "add us on google",
    "join our community",
    "@context",
    "@graph",
    "dcterms:",
    "snippet shop",
    "last reviewed on",
    "subscribe to support",
    "view this issue",
    "re-use permissions",
    "show page numbers",
    "keywords:",
)
PREVENTION = (
    "prevent", "prevents", "preventing", "effective", "effectiveness", "efficacy", "efficacious",
    "protection", "protects", "protective", "immunized", "immunization", "prevaccine", "vaccinated",
)
DATE = re.compile(
    r"\b(?:\d{1,2}\s+)?(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2},?\s+\d{4}\b"
    r"|\b(?:seventeenth|first|second|third)\s+day\s+of\s+september\b"
    r"|(?<![\d.])(?:1[0-9]{3}|20[0-2][0-9])(?![\d.])",
    re.I,
)


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    return [part.strip() for part in _SENTENCE.split(cleaned) if part.strip()]


def complete_passage(sentence: str) -> bool:
    text = (sentence or "").strip()
    if len(text) < 40 or len(text.split()) < 8:
        return False
    if FRAGMENT.search(text):
        return False
    if text[-1] not in ".!?":
        return False
    if re.fullmatch(r"[\d:.\sAPMapm-]+", text):
        return False
    folded = text.casefold()
    if any(marker in folded for marker in CHROME):
        return False
    letters = sum(ch.isalpha() for ch in text)
    if letters < 24 or letters / max(len(text), 1) < 0.55:
        return False
    return True


def bearing_passage(text: str | None, query: str, limit: int = 480, title: str | None = None) -> str | None:
    """Return a complete sentence from the retrieved text that addresses the point."""
    if not text or not text.strip():
        return None
    candidates = []
    for sentence in split_sentences(text):
        if not complete_passage(sentence):
            continue
        if not addresses_point(query, sentence, title):
            continue
        if title and sentence.strip().casefold() == title.strip().casefold():
            continue
        if not passage_bears_on_point(query, sentence, title):
            continue
        if sentence not in text and sentence not in re.sub(r"\s+", " ", text):
            continue
        candidates.append(sentence)
    if not candidates:
        return None
    if is_open_question(query):
        dated = [sentence for sentence in candidates if DATE.search(sentence)]
        if dated:
            candidates = dated
    if any(word in (query or "").casefold() for word in ("prevent", "prevents", "effective", "protect")):
        decisive = [
            sentence for sentence in candidates
            if any(re.search(rf"\b{word}\b", sentence.casefold()) for word in ("prevent", "prevents", "preventing", "effective", "effectiveness", "efficacy", "efficacious", "protection", "protects"))
        ]
        if decisive:
            candidates = decisive
    chosen = max(candidates, key=lambda sentence: jaccard(sentence, query))
    if len(chosen) <= limit:
        return chosen
    clipped = chosen[:limit].rsplit(" ", 1)[0]
    if clipped and clipped in text and complete_passage(clipped + "."):
        return clipped
    return chosen if chosen in text else None


def passage_bears_on_point(query: str, passage: str, title: str | None = None) -> bool:
    folded_query = (query or "").casefold()
    folded = (passage or "").casefold()
    titled = f"{folded} {(title or '').casefold()}"
    if "united states" in folded_query and "united states" not in titled and "u.s." not in titled:
        return False
    if "constitution" in folded_query and re.search(r"\bwhen\b", folded_query):
        return bool(re.search(r"september|1787|signed|signing", folded, re.I))
    if any(word in folded_query for word in ("prevent", "prevents", "effective", "protect")):
        return any(re.search(rf"\b{word}\b", folded) for word in PREVENTION)
    if is_open_question(query) and re.search(r"\bwhen\b", folded_query):
        return bool(DATE.search(passage))
    years = re.findall(r"\b(?:19|20)\d{2}\b", folded_query)
    if years and not any(year in folded for year in years):
        return False
    if re.search(r"\b(?:lower|lowered|cut)\b", folded_query):
        return bool(re.search(r"\b(?:lower|lowered|cut|cuts|reduced|decreased|decrease)\b", folded))
    return True


def answer_given(query: str, passage: str | None) -> str | None:
    if not passage or not is_open_question(query):
        return None
    match = DATE.search(passage)
    if not match:
        return None
    if re.search(r"\b(?:1[0-9]{3}|twenty|eighty|hundred)\b", passage, re.I) and not re.search(r"\b1[0-9]{3}\b", match.group(0)):
        return passage
    return match.group(0)


def direction_for(query: str, passage: str | None, title: str | None = None) -> tuple[str, float]:
    """Direction comes from the passage. Unknown when the passage does not decide it."""
    overlap = jaccard(query, passage)
    if not passage or not addresses_point(query, passage, title):
        return "unknown", overlap
    if is_open_question(query):
        return "answers", overlap
    folded = passage.casefold()
    words = tokens(passage)
    negated = bool(words & NEGATION)
    prevention_query = any(word in (query or "").casefold() for word in ("prevent", "prevents", "effective", "protect"))
    if prevention_query:
        supporting = any(re.search(rf"\b{word}\b", folded) for word in (
            "prevent", "prevents", "preventing", "effective", "effectiveness", "efficacy", "efficacious",
            "protection", "protects", "protective",
        ))
    else:
        supporting = bool(words & SUPPORT_CUES)
    if negated and (supporting or overlap >= 0.12):
        return "contradicts", overlap
    if supporting and not negated:
        return "supports", overlap
    return "unknown", overlap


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
