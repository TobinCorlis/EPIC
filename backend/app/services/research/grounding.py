"""Optional model help. Every kept quote must be an exact span of retrieved text."""
from __future__ import annotations

import json

import httpx

from app.core.config import settings
from app.services.factcheck.text import normalize


def model_configured() -> bool:
    return bool(
        settings.research_llm_base_url.strip()
        and settings.research_llm_api_key.strip()
        and settings.research_llm_model.strip()
    )


def _ask(prompt: str) -> dict | None:
    if not model_configured():
        return None
    try:
        response = httpx.post(
            settings.research_llm_base_url.strip().rstrip("/") + "/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.research_llm_api_key.strip()}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.research_llm_model.strip(),
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            },
            timeout=settings.factcheck_timeout_seconds,
        )
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
        parsed = json.loads(content)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def model_queries(question: str) -> list[str] | None:
    parsed = _ask(
        "Return JSON {\"queries\": [\"...\"]} with one to three search queries for the QUESTION. "
        "Use the subject and the point being asked. Do not add facts that are not in the question.\n\n"
        f"QUESTION: {question}"
    )
    if not parsed:
        return None
    queries = [str(item).strip() for item in (parsed.get("queries") or []) if str(item).strip()]
    return queries[:3] or None


def relevant_window(text: str, question: str, limit: int = 12000) -> str:
    """Give the model the part of a long document that shares the question's terms."""
    if len(text) <= limit:
        return text
    from app.services.research.query import term_keys

    needed = term_keys(question)
    best_start = 0
    best_score = -1
    step = max(1000, limit // 4)
    for start in range(0, max(1, len(text) - limit + 1), step):
        window = text[start:start + limit]
        score = len(needed & term_keys(window))
        if score > best_score:
            best_score = score
            best_start = start
    return text[best_start:best_start + limit]


def judge_record(question: str, text: str, title: str | None = None) -> dict | None:
    """Ask the model to judge one retrieved record.

    Returns None when the model is unavailable or fails, so the caller can fall back.
    A successful reply with relevant false means the record should be dropped.
    """
    if not text or not text.strip():
        return None
    clipped = relevant_window(text, question)
    parsed = _ask(
        "Read SOURCE TEXT. Reply with JSON only: "
        "{\"relevant\": true|false, \"quote\": \"exact span from SOURCE TEXT\", "
        "\"stance\": \"supports\"|\"contradicts\"|\"answers\"|\"unknown\", \"answer\": \"...\"}. "
        "relevant is false if nothing in the source bears on the QUESTION. "
        "quote must be copied exactly from SOURCE TEXT. "
        "stance answers is only for an open question that the quote actually answers. "
        "If the quote does not decide support or contradiction, stance is unknown. "
        "Also return additional findings from the same source when a passage addresses a narrower point: "
        "\"additional\": [{\"quote\": \"exact span\", \"point\": \"the specific point\", \"stance\": \"unknown\", \"answer\": \"\"}]. "
        "Each additional quote must be copied exactly from SOURCE TEXT.\n\n"
        f"QUESTION: {question}\nTITLE: {title or ''}\n\nSOURCE TEXT:\n{clipped}"
    )
    if parsed is None:
        return None
    if parsed.get("relevant") is False:
        return {"relevant": False}
    quote = str(parsed.get("quote") or "").strip()
    if not quote:
        return {"relevant": False}
    if quote not in text and normalize(quote) not in normalize(text):
        return None
    if quote not in text:
        return None
    stance = str(parsed.get("stance") or "unknown")
    if stance not in {"supports", "contradicts", "answers", "unknown"}:
        stance = "unknown"
    answer = str(parsed.get("answer") or "").strip() or None
    if answer and answer not in quote and normalize(answer) not in normalize(quote):
        answer = None
    additional = []
    for item in parsed.get("additional") or []:
        if not isinstance(item, dict):
            continue
        extra = str(item.get("quote") or "").strip()
        extra_point = str(item.get("point") or "").strip()
        if not extra or not extra_point or extra not in text:
            continue
        extra_answer = str(item.get("answer") or "").strip() or None
        if extra_answer and extra_answer not in extra:
            extra_answer = None
        extra_stance = str(item.get("stance") or "unknown")
        if extra_stance not in {"supports", "contradicts", "answers", "unknown"}:
            extra_stance = "unknown"
        additional.append({"quote": extra, "point": extra_point, "stance": extra_stance, "answer": extra_answer})
    point = str(parsed.get("point") or "").strip() or None
    return {"relevant": True, "quote": quote, "stance": stance, "answer": answer, "point": point, "additional": additional}


def grounded_quote(excerpt: str | None, question: str) -> str | None:
    """Compatibility wrapper. Prefer judge_record for a full retrieved text."""
    if not excerpt:
        return None
    judged = judge_record(question, excerpt)
    if judged is None:
        return excerpt
    if not judged.get("relevant"):
        return None
    return judged.get("quote") or excerpt
