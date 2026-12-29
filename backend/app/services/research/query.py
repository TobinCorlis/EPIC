"""Turn a question or claim into a subject search.

Short meaningful terms are kept. Word forms and a small set of ordinary
synonyms are treated as the same term. Nothing here is tied to one topic.
"""
from __future__ import annotations

import re

STOP = {
    "the", "and", "for", "that", "this", "with", "from", "was", "were", "are", "is",
    "did", "does", "do", "what", "when", "where", "who", "whom", "which", "why",
    "how", "can", "could", "would", "should", "has", "have", "had", "been", "being",
    "into", "onto", "than", "then", "them", "they", "their", "there", "about",
    "after", "before", "over", "under", "between", "through", "during", "without",
    "a", "an", "of", "to", "in", "on", "by", "or", "as", "at", "it", "its",
    "not", "no", "yes", "will", "shall", "may", "might", "must",
}
SYNONYMS = {
    "vaccine": {"vaccination", "vaccinated", "immunization", "immunisation", "immunized", "immunised"},
    "prevent": {"prevention", "prevents", "preventing", "prevented"},
    "infect": {"infection", "infections", "infected", "infectious"},
    "sign": {"signed", "signing", "signature"},
    "publish": {"published", "publication", "publishes"},
    "decide": {"decided", "decision", "decides"},
    "lower": {"lowered", "lowers", "cut", "cuts", "reduced", "reduce", "decreased", "decrease"},
    "raise": {"raised", "raises", "increase", "increased", "increases"},
    "court": {"courts"},
    "law": {"laws", "legal"},
}
OPEN_START = re.compile(r"^\s*(when|where|who|whom|whose|what|which|how)\b", re.I)
TOKEN = re.compile(r"[a-z0-9]+")


def stem(token: str) -> str:
    word = token.casefold()
    for suffix in ("ations", "ation", "ments", "ment", "ingly", "ing", "ied", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            base = word[: -len(suffix)]
            if suffix in {"ied", "ies"}:
                return base + "y"
            return base
    return word


def _canonical(token: str) -> str:
    folded = token.casefold()
    stemmed = stem(folded)
    for root, words in SYNONYMS.items():
        group = {root, stem(root), *(stem(word) for word in words), *words}
        if folded in group or stemmed in group:
            return root
    return stemmed


def content_terms(text: str) -> list[str]:
    ordered = []
    seen = set()
    for token in TOKEN.findall((text or "").casefold()):
        if token in STOP or token in seen:
            continue
        if len(token) < 3 and not token.isdigit():
            continue
        seen.add(token)
        ordered.append(token)
    return ordered


def term_keys(text: str) -> set[str]:
    return {_canonical(token) for token in content_terms(text)}


def is_open_question(text: str) -> bool:
    return bool(OPEN_START.search(text or ""))


def subject_query(text: str) -> str:
    terms = content_terms(text)
    return " ".join(terms[:10]) if terms else (text or "").strip()


def counter_query(text: str) -> str:
    """Rewrite a claim into its negation when the wording allows it."""
    raw = (text or "").strip()
    if not raw or is_open_question(raw):
        return subject_query(raw)
    if re.search(r"\b(does not|do not|did not|is not|are not|was not|were not|cannot|can't)\b", raw, re.I):
        return re.sub(r"\b(does not|do not|did not|is not|are not|was not|were not)\b", "", raw, count=1, flags=re.I)
    question = re.match(
        r"^(did|does|do)\s+(.+?)\s+(requires?|prevents?|causes?|lowers?|raises?|reduces?|increases?|prohibits?|allows?)\b(.*)$",
        raw.rstrip("?"),
        re.I,
    )
    if question:
        auxiliary = "did not" if question.group(1).lower() == "did" else "does not"
        return f"{question.group(2)} {auxiliary} {question.group(3)}{question.group(4)}"
    verbs = {
        "prevents": "prevent", "prevent": "prevent", "causes": "cause", "cause": "cause",
        "lowers": "lower", "lower": "lower", "raises": "raise", "raise": "raise",
        "reduces": "reduce", "reduce": "reduce", "increases": "increase", "increase": "increase",
        "requires": "require", "require": "require", "prohibits": "prohibit", "prohibit": "prohibit",
        "allows": "allow", "allow": "allow", "published": "publish", "publishes": "publish",
    }

    def negate(match: re.Match) -> str:
        return "does not " + verbs[match.group(1).casefold()]

    rewritten = re.sub(
        r"\b(" + "|".join(verbs) + r")\b",
        negate,
        raw,
        count=1,
        flags=re.I,
    )
    if rewritten != raw:
        return rewritten
    return f"{raw.rstrip('.')} is not the case"


def repeated_keys(text: str) -> set[str]:
    counts: dict[str, int] = {}
    for token in TOKEN.findall((text or "").casefold()):
        if token in STOP or (len(token) < 3 and not token.isdigit()):
            continue
        key = _canonical(token)
        counts[key] = counts.get(key, 0) + 1
    return {key for key, count in counts.items() if count > 1}


def addresses_point(query: str, passage: str | None, title: str | None = None) -> bool:
    """True when the passage covers the point, using word forms and synonyms."""
    if not passage or not passage.strip():
        return False
    needed = term_keys(query)
    if not needed:
        return False
    passage_keys = term_keys(passage)
    title_keys = term_keys(title or "")
    if not (needed & passage_keys):
        return False
    repeated = repeated_keys(query)
    if repeated and not repeated <= passage_keys:
        return False
    covered = needed & (passage_keys | title_keys)
    if len(needed) == 1:
        return True
    return len(covered) >= max(2, (len(needed) + 1) // 2)
