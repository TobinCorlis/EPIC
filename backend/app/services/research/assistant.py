"""Outside researcher handoff.

The assistant works asynchronously. EPIC parks the job, the assistant submits
sources, and EPIC fetches each source itself before accepting a quote.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import socket
import threading
import time
import unicodedata
from datetime import timedelta
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.claim import Claim
from app.models.debate import Debate
from app.models.knowledge import ResearchJob, ResearchJobEvent, ResearchJobStatus
from app.models.research import ResearchFinding, ResearchRejection
from app.services.factcheck.http import get_transport
from app.services.factcheck.runner import run_source_checks
from app.services.factcheck.status import findability_for_source
from app.services.factcheck.text import extract_text
from app.services.research.catalogs import CatalogHit
from app.services.research.excerpt import scope_note
from app.services.research.runner import _link_claim, _scope_fields, _source_for_hit

JUDGED = {"supports", "contradicts", "answers", "contextualizes"}
SOURCE_KINDS = {
    "primary_law",
    "government_record",
    "official_data",
    "archival",
    "company_filing",
    "peer_reviewed",
    "reputable_news",
    "expert_analysis",
    "advocacy",
    "user_generated",
    "unknown",
}
_pending_jobs: list[int] = []
_notify_lock = threading.Lock()
_notify_timer: threading.Timer | None = None


def park_for_assistant(db: Session, job: ResearchJob) -> None:
    job.status = ResearchJobStatus.waiting
    job.current_step = "Waiting for the research assistant"
    job.progress_percent = max(job.progress_percent, 5)
    job.assistant_waiting_at = job.assistant_waiting_at or utcnow()
    job.outcome = None
    db.add(ResearchJobEvent(
        job_id=job.id,
        progress_percent=job.progress_percent,
        step=job.current_step,
        message="The research assistant has been asked to look for evidence.",
    ))
    db.commit()
    schedule_notification(job.id)


def job_payload(db: Session, job: ResearchJob) -> dict:
    geography = timeframe = population = None
    if job.claim_id:
        claim = db.get(Claim, job.claim_id)
        if claim is not None:
            geography, timeframe, population = claim.scope_geography, claim.scope_timeframe, claim.scope_population
    elif job.debate_id:
        debate = db.get(Debate, job.debate_id)
        if debate is not None:
            geography, timeframe, population = debate.question_geography, debate.question_timeframe, debate.question_population
    return {
        "job_id": job.id,
        "question": job.query,
        "subject_type": job.subject_type,
        "subject_id": job.subject_id,
        "debate_id": job.debate_id,
        "claim_id": job.claim_id,
        "library_entry_id": job.library_entry_id,
        "dossier_id": job.dossier_id,
        "scope": {"geography": geography, "timeframe": timeframe, "population": population},
        "status": job.status.value,
        "claimed_by": job.assistant_claimed_by,
        "related_findings": _related_findings(db, job),
        "gap": _gap_for_job(db, job),
    }


def _finding_brief(finding) -> dict:
    return {
        "finding_id": finding.id,
        "job_id": finding.job_id,
        "title": finding.title,
        "url": finding.url,
        "quote": finding.excerpt,
        "point": finding.point or finding.query,
        "direction": finding.stance,
        "direction_judged_against": finding.point or finding.query,
        "researched_at": finding.retrieved_at.isoformat() if finding.retrieved_at else None,
    }


def _related_findings(db: Session, job: ResearchJob) -> list[dict]:
    from app.models.research import ResearchFinding
    from app.services.research.reuse import linked_findings

    rows = []
    seen = set()
    if job.subject_type and job.subject_id:
        for finding in linked_findings(db, job.subject_type, job.subject_id):
            rows.append(_finding_brief(finding))
            seen.add(finding.id)
    ids = [int(part) for part in (job.related_job_ids or "").split(",") if part.strip().isdigit()]
    for job_id in ids:
        for finding in db.query(ResearchFinding).filter(ResearchFinding.job_id == job_id).limit(5):
            if finding.id in seen:
                continue
            rows.append(_finding_brief(finding))
            seen.add(finding.id)
    return rows


def _gap_for_job(db: Session, job: ResearchJob) -> str | None:
    from app.services.research.reuse import gap_description, linked_findings

    if not job.subject_type or not job.subject_id:
        return None
    linked = linked_findings(db, job.subject_type, job.subject_id)
    if not linked:
        return None
    from app.services.research.reuse import scope_for

    scope = scope_for(db, debate_id=job.debate_id, claim_id=job.claim_id)
    return gap_description(job.query, linked, db=db, scope=scope)


def list_waiting(db: Session) -> list[dict]:
    jobs = (
        db.query(ResearchJob)
        .filter(ResearchJob.status == ResearchJobStatus.waiting)
        .order_by(ResearchJob.id)
        .all()
    )
    return [job_payload(db, job) for job in jobs]


def take_job(db: Session, job_id: int, assistant_id: str) -> dict:
    job = db.get(ResearchJob, job_id)
    if job is None or job.status != ResearchJobStatus.waiting:
        raise ValueError("That job is not waiting for the research assistant.")
    if job.assistant_claimed_by and job.assistant_claimed_by != assistant_id:
        raise ValueError("Another research assistant already took that job.")
    job.assistant_claimed_by = assistant_id
    db.commit()
    return job_payload(db, job)


def normalize_quote(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text or "")
    replacements = {
        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
        "\u2013": "-", "\u2014": "-", "\u00a0": " ",
    }
    for source, target in replacements.items():
        folded = folded.replace(source, target)
    folded = folded.replace("\u00ad", "")
    folded = re.sub(r"(\w)-\s+(\w)", r"\1\2", folded)
    return " ".join(folded.split()).casefold()


def _internal_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified:
        return True
    private_nets = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
    return any(address in ipaddress.ip_network(network) for network in private_nets)


def public_url(url: str) -> str | None:
    parsed = urlparse(url or "")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "The source address is not a public web address."
    host = parsed.hostname
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        return "The source address points at a private or internal host."
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return "The source host could not be resolved."
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if _internal_address(address):
            return "The source address points at a private or internal host."
    return None


def _reject(db: Session, job: ResearchJob, item: dict, reason: str) -> None:
    db.add(ResearchRejection(
        job_id=job.id,
        url=(item.get("url") or None),
        title=(item.get("title") or None),
        quote=(item.get("quote") or None),
        reason=reason,
        created_at=utcnow(),
    ))


def _record_contrary_search(db: Session, job: ResearchJob, payload: dict) -> None:
    report = payload.get("contrary_evidence_search")
    searched = False
    found = None
    note = None
    if isinstance(report, dict):
        searched = bool(report.get("searched"))
        if "found" in report and report.get("found") is not None:
            found = bool(report.get("found"))
        note = str(report.get("note") or "").strip() or None
    elif payload.get("contrary_evidence_searched") is True:
        searched = True
        if payload.get("contrary_evidence_found") is not None:
            found = bool(payload.get("contrary_evidence_found"))
    db.flush()
    contradicted = (
        db.query(ResearchFinding)
        .filter(ResearchFinding.job_id == job.id, ResearchFinding.stance == "contradicts")
        .first()
    )
    if contradicted is not None:
        searched = True
        found = True
    job.contrary_searched = searched
    job.contrary_found = found if searched else None
    job.contrary_note = note
    if searched and job.result_summary:
        if found is False:
            sentence = "The research assistant searched for contrary evidence and found none."
        elif found is True:
            sentence = "The research assistant searched for contrary evidence and recorded what it found."
        else:
            sentence = "The research assistant searched for contrary evidence."
        if note:
            sentence = f"{sentence} {note}"
        job.result_summary = f"{job.result_summary} {sentence}"


def submit_results(db: Session, job_id: int, payload: dict, transport=None) -> dict:
    job = db.get(ResearchJob, job_id)
    if job is None or job.status != ResearchJobStatus.waiting:
        raise ValueError("That job is not waiting for the research assistant.")
    status = str(payload.get("status") or "")
    if status == "failed":
        job.status = ResearchJobStatus.failed
        job.outcome = "failed"
        job.current_step = "Research assistant failed"
        job.result_summary = str(payload.get("error") or "The research assistant reported that the search failed.")
        job.error_message = job.result_summary
        db.commit()
        return {"job_id": job.id, "accepted": 0, "rejected": 0, "status": "failed"}
    if status == "nothing_found":
        job.status = ResearchJobStatus.completed
        job.outcome = "no_results"
        job.current_step = "Search finished"
        job.result_summary = "The research assistant found no relevant records."
        job.completed_at = utcnow()
        job.progress_percent = 100
        _record_contrary_search(db, job, payload)
        db.commit()
        return {"job_id": job.id, "accepted": 0, "rejected": 0, "status": "nothing_found"}

    client = transport or get_transport()
    accepted = 0
    rejected = 0
    geography, timeframe, population = _scope_fields(db, job)
    for item in payload.get("findings") or []:
        url = str(item.get("url") or "").strip()
        quote = str(item.get("quote") or "").strip()
        title = str(item.get("title") or "").strip()
        if not url or not quote or not title:
            _reject(db, job, item, "A submitted source needs a URL, a title, and an exact quote.")
            rejected += 1
            continue
        blocked = public_url(url)
        if blocked:
            _reject(db, job, item, blocked)
            rejected += 1
            continue
        response = client.request("GET", url)
        if response.error or response.status is None or response.status >= 400:
            _reject(db, job, item, "The source page could not be fetched. The quote was not confirmed.")
            rejected += 1
            continue
        text = extract_text(response.body, response.content_type) or ""
        if normalize_quote(quote) not in normalize_quote(text):
            _reject(db, job, item, "The quote was not found in the text EPIC retrieved.")
            rejected += 1
            continue
        direction = str(item.get("direction") or "unknown")
        if direction not in JUDGED | {"unknown"}:
            direction = "unknown"
        answer = str(item.get("answer_given") or "").strip() or None
        if answer and normalize_quote(answer) not in normalize_quote(quote):
            answer = None
        suggested = str(item.get("source_type") or item.get("source_kind") or "unknown").strip()
        if suggested not in SOURCE_KINDS:
            suggested = "unknown"
        hit = CatalogHit(
            catalog="research_assistant",
            catalog_label="Research assistant",
            title=title[:500],
            url=url,
            identifier=item.get("identifier"),
            snippet=quote,
            publisher=item.get("publisher"),
            source_kind=suggested,
            retrieved_from=response.url,
        )
        source = _source_for_hit(db, hit)
        if suggested != "unknown" and not source.source_type_reviewed:
            from app.services.research.runner import KIND_TO_TYPE
            from app.models.evidence import SourceType

            mapped = KIND_TO_TYPE.get(suggested, SourceType.unknown)
            if suggested in {member.value for member in SourceType}:
                mapped = SourceType(suggested)
            if source.source_type == SourceType.unknown and mapped != SourceType.unknown:
                source.source_type = mapped
                source.source_type_reviewed = False
        db.commit()
        try:
            run_source_checks(db, source.id, transport=client)
            check_status = findability_for_source(db, source.id)
        except Exception as exc:
            check_status = f"check_failed: {exc}"[:40]
        citation_id, link_id = (None, None)
        if job.claim_id and direction in JUDGED:
            citation_id, link_id = _link_claim(db, job, source, quote, direction)
        stored = [(quote, direction, answer, str(item.get("point") or job.query), str(item.get("reason") or ""))]
        for extra in item.get("additional_findings") or []:
            extra_quote = str(extra.get("quote") or "").strip()
            extra_point = str(extra.get("point") or "").strip()
            if not extra_quote or not extra_point:
                _reject(db, job, extra, "An additional finding needs an exact quote and the point it addresses.")
                rejected += 1
                continue
            if normalize_quote(extra_quote) not in normalize_quote(text):
                _reject(db, job, extra, "The quote was not found in the text EPIC retrieved.")
                rejected += 1
                continue
            extra_direction = str(extra.get("direction") or "unknown")
            if extra_direction not in JUDGED | {"unknown"}:
                extra_direction = "unknown"
            extra_answer = str(extra.get("answer_given") or "").strip() or None
            if extra_answer and normalize_quote(extra_answer) not in normalize_quote(extra_quote):
                extra_answer = None
            stored.append((extra_quote, extra_direction, extra_answer, extra_point, str(extra.get("reason") or "")))
        from app.services.research.reuse import index_finding, scope_for

        scope = scope_for(db, debate_id=job.debate_id, claim_id=job.claim_id)
        for stored_quote, stored_direction, stored_answer, stored_point, stored_reason in stored:
            finding = ResearchFinding(
                job_id=job.id,
                subject_type=job.subject_type or "query",
                subject_id=job.subject_id or job.id,
                source_id=source.id,
                citation_id=citation_id,
                claim_evidence_id=link_id,
                catalog="research_assistant",
                catalog_label="Found by the research assistant",
                query=str(item.get("query") or job.query),
                title=title[:500],
                url=url,
                identifier=item.get("identifier"),
                excerpt=stored_quote,
                excerpt_note=stored_reason or None,
                answer_given=stored_answer,
                stance=stored_direction,
                overlap_score=0.0,
                source_kind=suggested,
                retrieved_at=utcnow(),
                retrieved_from=response.url,
                check_status=str(check_status)[:40] if check_status else None,
                scope_note=scope_note(stored_quote, geography, timeframe, population),
                point=stored_point,
            )
            db.add(finding)
            db.flush()
            index_finding(db, finding, scope)
            accepted += 1
        db.commit()

    job = db.get(ResearchJob, job_id)
    db.flush()
    rejections = (
        db.query(ResearchRejection)
        .filter(ResearchRejection.job_id == job.id)
        .order_by(ResearchRejection.id)
        .all()
    )
    submitted = {
        (row.url or row.title or "")
        for row in db.query(ResearchFinding).filter(ResearchFinding.job_id == job.id)
    }
    submitted.update(row.url or row.title or "" for row in rejections)
    submitted.discard("")
    source_word = "source" if len(submitted) == 1 else "sources"
    job.searched_catalogs = f"Research assistant submitted {len(submitted)} {source_word}"
    job.status = ResearchJobStatus.completed
    job.current_step = "Search finished"
    job.progress_percent = 100
    job.completed_at = utcnow()
    if accepted:
        job.outcome = "found"
        job.result_summary = (
            f"The research assistant submitted sources. EPIC confirmed {accepted} quote(s) and rejected {rejected}. "
            "A confirmed quote is not proof, and nothing here is marked Verified."
        )
    elif rejected:
        job.outcome = "quotes_rejected"
        job.result_summary = (
            f"Every submitted quote was rejected. EPIC confirmed 0 quotes and rejected {rejected}. "
            "A quote is kept only when EPIC finds it in the retrieved source."
        )
    else:
        job.outcome = "no_results"
        job.result_summary = "The research assistant found no relevant records."
    _record_contrary_search(db, job, payload)
    db.commit()
    return {
        "job_id": job.id,
        "accepted": accepted,
        "rejected": rejected,
        "status": job.outcome,
        "rejections": [
            {"url": row.url, "title": row.title, "quote": row.quote, "reason": row.reason}
            for row in rejections
        ],
    }


def extract_url(url: str, transport=None) -> dict:
    """Fetch a public URL and return the text EPIC uses to confirm quotes."""
    blocked = public_url(url)
    if blocked:
        return {"url": url, "ok": False, "error": blocked, "text": None}
    client = transport or get_transport()
    response = client.request("GET", url)
    if response.error or response.status is None or response.status >= 400:
        return {"url": url, "ok": False, "error": "The source page could not be fetched.", "text": None}
    text = extract_text(response.body, response.content_type) or ""
    return {
        "url": url,
        "final_url": response.url,
        "ok": True,
        "content_type": response.content_type,
        "text": text,
    }


def sign_body(secret: str, body: bytes, timestamp: int | None = None) -> str:
    moment = int(time.time() if timestamp is None else timestamp)
    digest = hmac.new(secret.encode(), f"{moment}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={moment},v1={digest}"


def schedule_notification(job_id: int) -> None:
    if not settings.research_assistant_webhook_url.strip():
        return
    global _notify_timer
    with _notify_lock:
        _pending_jobs.append(job_id)
        if _notify_timer is not None:
            return
        delay = max(0.0, settings.research_assistant_webhook_coalesce_seconds)
        _notify_timer = threading.Timer(delay, flush_notifications)
        _notify_timer.daemon = True
        _notify_timer.start()


def flush_notifications(transport=None) -> dict | None:
    global _notify_timer
    with _notify_lock:
        job_ids = list(dict.fromkeys(_pending_jobs))
        _pending_jobs.clear()
        _notify_timer = None
    if not job_ids or not settings.research_assistant_webhook_url.strip():
        return None
    body = json.dumps({"event": "research_jobs_waiting", "job_ids": job_ids}).encode()
    header = sign_body(settings.research_assistant_webhook_secret, body)
    headers = {
        "Content-Type": "application/json",
        settings.research_assistant_webhook_header or "X-EPIC-Signature": header,
    }
    client = transport or get_transport()
    client.request("POST", settings.research_assistant_webhook_url.strip(), headers=headers, data=body)
    return {"job_ids": job_ids, "signature": header}


def fallback_overdue_jobs() -> list[int]:
    from app.core.database import SessionLocal
    from app.services.research.runner import run_research_job

    db = SessionLocal()
    started = []
    try:
        cutoff = utcnow() - timedelta(seconds=settings.research_assistant_timeout_seconds)
        jobs = (
            db.query(ResearchJob)
            .filter(ResearchJob.status == ResearchJobStatus.waiting, ResearchJob.assistant_waiting_at <= cutoff)
            .all()
        )
        ids = [job.id for job in jobs]
        for job in jobs:
            job.outcome = "assistant_fallback"
            job.status = ResearchJobStatus.queued
            job.current_step = "Research assistant timed out"
        db.commit()
    finally:
        db.close()
    for job_id in ids:
        run_research_job(job_id, builtin=True)
        started.append(job_id)
    return started
