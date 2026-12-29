"""Optional model help that may quote retrieved text and nothing else."""
from __future__ import annotations

import json

import httpx

from app.core.config import settings
from app.services.factcheck.text import normalize


def grounded_quote(excerpt: str | None, question: str) -> str | None:
    """Return a model-selected quote only when it is an exact span of the excerpt."""
    if not excerpt or not excerpt.strip():
        return None
    base = settings.research_llm_base_url.strip()
    key = settings.research_llm_api_key.strip()
    model = settings.research_llm_model.strip()
    if not (base and key and model):
        return excerpt
    prompt = (
        "Quote one contiguous span from SOURCE TEXT that bears on the QUESTION. "
        "Reply with JSON {\"quote\": \"...\"} and nothing else. "
        "If nothing in the source bears on the question, reply {\"quote\": \"\"}.\n\n"
        f"QUESTION: {question}\n\nSOURCE TEXT:\n{excerpt}"
    )
    try:
        response = httpx.post(
            base.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            },
            timeout=settings.factcheck_timeout_seconds,
        )
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        quote = (parsed.get("quote") or "").strip()
    except Exception:
        return excerpt
    if not quote:
        return excerpt
    if quote not in excerpt and normalize(quote) not in normalize(excerpt):
        return None
    if quote not in excerpt:
        # Keep the original retrieved excerpt rather than a rewritten span.
        return excerpt
    return quote
