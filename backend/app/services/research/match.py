"""Strict question matching for research reuse and the reference library.

Different numbers, dates, places, scope, or negation are different questions.
When the match is not exact, EPIC researches again.
"""
from __future__ import annotations

import hashlib
import re

TOKEN = re.compile(r"[a-z0-9]+")
NEGATION = {"not", "no", "never", "without", "cannot", "neither", "nor"}


def normalize(text: str | None) -> str:
    return " ".join(TOKEN.findall((text or "").lower()))


def numbers(text: str | None) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+(?:\.\d+)?", text or ""))


def negated(text: str | None) -> bool:
    return bool(set(TOKEN.findall((text or "").lower())) & NEGATION)


def scope_text(population: str | None, timeframe: str | None, geography: str | None, metric: str | None = None) -> str:
    return "|".join(normalize(part) for part in (population, timeframe, geography, metric))


def match_key(question: str, scope: str) -> str:
    blob = normalize(question) + "||" + (scope or "")
    return hashlib.sha256(blob.encode()).hexdigest()


def same_question(left: str, right: str, left_scope: str = "", right_scope: str = "") -> bool:
    if (left_scope or "") != (right_scope or ""):
        return False
    if numbers(left) != numbers(right) or negated(left) != negated(right):
        return False
    return bool(normalize(left)) and normalize(left) == normalize(right)


def content_terms(text: str | None) -> set[str]:
    return {token for token in TOKEN.findall((text or "").lower()) if len(token) >= 3 and token not in NEGATION}


def related_question(left: str, right: str) -> bool:
    if normalize(left) == normalize(right):
        return False
    if numbers(left) != numbers(right) or negated(left) != negated(right):
        return False
    a, b = content_terms(left), content_terms(right)
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= 0.5
