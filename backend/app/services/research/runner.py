"""Run a queued evidence search and store mapped findings.

A job is completed only after at least one catalog search actually ran.
Found sources go through the existing source checks. Nothing here marks a
claim or source Verified, and a search hit is not treated as proof.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.claim import Claim
from app.models.debate import Debate
from app.models.evidence import Citation, ClaimEvidence, EvidenceStance, Source, SourceType
from app.models.knowledge import DossierSource, ResearchJob, ResearchJobEvent, ResearchJobStatus
from app.models.research import ResearchFinding, ResearchSearch
from app.services.claim_confidence import assess_claim
from app.services.evidence_scoring import score_source
from app.services.factcheck.http import get_transport
from app.services.factcheck.runner import run_source_checks
from app.services.factcheck.status import findability_for_source
from app.services.factcheck.text import extract_text, jaccard
from app.services.research.catalogs import PRIMARY_KINDS, CatalogHit, contradict_query, search_catalogs
from app.services.research.excerpt import scope_note, stance_for, verbatim_excerpt

BLOCKED_MARKERS = (
    "request access",
    "captcha",
    "access denied",
    "enable javascript",
    "are you a robot",
    "cf-browser-verification",
    "this site uses cookies",
    "unblock#handlesubmit",
    "please log in",
    "sign up 0 0",
)
GENERIC_SNIPPETS = {
    "also available in digital form.",
    "also available in digital form",
    "microfilmed for preservation also available in digital form.",
}
from app.services.research.grounding import grounded_quote

KIND_TO_TYPE = {
    "primary_law": SourceType.primary_law,
    "government_record": SourceType.government_record,
    "official_data": SourceType.official_data,
    "archival": SourceType.unknown,
    "peer_reviewed": SourceType.peer_reviewed,
    "unknown": SourceType.unknown,
}


def _event(db: Session, job: ResearchJob, percent: int, step: str, message: str) -> None:
    job.progress_percent = max(job.progress_percent, percent)
    job.current_step = step
    db.add(ResearchJobEvent(job_id=job.id, progress_percent=job.progress_percent, step=step, message=message))


def _scope_fields(db: Session, job: ResearchJob) -> tuple[str | None, str | None, str | None]:
    if job.claim_id:
        claim = db.get(Claim, job.claim_id)
        if claim is not None:
            return claim.scope_geography, claim.scope_timeframe, claim.scope_population
    if job.debate_id:
        debate = db.get(Debate, job.debate_id)
        if debate is not None:
            return debate.question_geography, debate.question_timeframe, debate.question_population
    return None, None, None


def _source_for_hit(db: Session, hit: CatalogHit) -> Source:
    url = (hit.url or "").strip() or None
    if url:
        existing = db.query(Source).filter(Source.url == url).one_or_none()
        if existing is not None:
            return existing
    if hit.identifier:
        existing = db.query(Source).filter(Source.document_reference == hit.identifier).one_or_none()
        if existing is not None:
            return existing
    source_type = KIND_TO_TYPE.get(hit.source_kind, SourceType.unknown)
    quality, rationale = score_source(source_type, hit.publisher, hit.author)
    published = datetime(hit.year, 1, 1) if hit.year else None
    source = Source(
        title=hit.title[:500],
        url=url,
        document_reference=None if url else (hit.identifier or hit.title[:200]),
        publisher=hit.publisher,
        author=hit.author,
        publication_date=published,
        source_type=source_type,
        source_type_reviewed=False,
        quality_score=quality,
        quality_rationale=rationale,
    )
    db.add(source)
    db.flush()
    return source


def _usable_text(text: str | None) -> str | None:
    if not text or not text.strip():
        return None
    folded = text.casefold()
    if any(marker in folded for marker in BLOCKED_MARKERS):
        return None
    if folded.strip() in GENERIC_SNIPPETS:
        return None
    return text


def _fetch_text(transport, hit: CatalogHit) -> tuple[str | None, str | None]:
    snippet = _usable_text(hit.snippet)
    if snippet:
        return snippet, hit.retrieved_from
    if not hit.url:
        return None, hit.retrieved_from
    response = transport.request("GET", hit.url)
    if response.error or response.status is None or response.status >= 400:
        return None, hit.url
    extracted = _usable_text(extract_text(response.body, response.content_type))
    return extracted, response.url


def _relevant(query: str, hit: CatalogHit) -> bool:
    from app.services.factcheck.text import tokens

    blob = " ".join(part for part in (hit.title, hit.snippet) if part)
    needed = {token for token in tokens(query) if len(token) > 3}
    found = tokens(blob)
    if not needed:
        return True
    key = {token for token in needed if len(token) >= 7}
    if key and not (key & found):
        return False
    return len(needed & found) >= min(2, len(needed)) or jaccard(query, blob) >= 0.12


def _link_claim(db: Session, job: ResearchJob, source: Source, excerpt: str, stance: str) -> tuple[int | None, int | None]:
    if not job.claim_id or not excerpt:
        return None, None
    claim = db.get(Claim, job.claim_id)
    if claim is None:
        return None, None
    citation = Citation(source_id=source.id, locator="automated research excerpt", excerpt=excerpt, accessed_at=utcnow())
    db.add(citation)
    db.flush()
    existing = (
        db.query(ClaimEvidence)
        .filter(ClaimEvidence.claim_id == claim.id, ClaimEvidence.citation_id == citation.id)
        .one_or_none()
    )
    if existing is not None:
        return citation.id, existing.id
    stance_enum = {
        "supports": EvidenceStance.supports,
        "contradicts": EvidenceStance.contradicts,
        "contextualizes": EvidenceStance.contextualizes,
    }.get(stance, EvidenceStance.contextualizes)
    link = ClaimEvidence(
        claim_id=claim.id,
        citation_id=citation.id,
        stance=stance_enum,
        claim_supported=claim.body,
        relevance_score=0.5,
        note="Found by automated research. A search hit is not proof. The source type is not reviewed.",
    )
    db.add(link)
    db.flush()
    assess_claim(db, claim.id)
    return citation.id, link.id


def _store_search(db: Session, job: ResearchJob, result) -> ResearchSearch:
    row = ResearchSearch(
        job_id=job.id,
        catalog=result.catalog,
        catalog_label=result.catalog_label,
        query=result.query,
        direction=result.direction,
        status=result.status,
        http_status=result.http_status,
        result_count=len(result.hits),
        error_message=result.error_message,
        retrieved_at=utcnow(),
        request_url=result.request_url,
    )
    db.add(row)
    db.flush()
    return row


def _kind_rank(kind: str) -> int:
    order = ["primary_law", "government_record", "official_data", "archival", "peer_reviewed", "unknown"]
    return order.index(kind) if kind in order else len(order)


def run_research_job(job_id: int, transport=None) -> None:
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        job = db.get(ResearchJob, job_id)
        if not job or job.status == ResearchJobStatus.cancelled:
            return
        if job.status == ResearchJobStatus.queued:
            job.status = ResearchJobStatus.running
            job.claimed_at = utcnow()
        client = transport or get_transport()
        _event(db, job, 5, "Searching public records", "Searching official, archival, statistical, and scholarly catalogs.")
        db.commit()

        search_query = job.query
        if search_query.lower().startswith("new point, not yet researched:"):
            search_query = search_query.split(":", 1)[1].strip() or job.query
        queries = [("question", search_query), ("contradicting", contradict_query(search_query))]
        searches = []
        hits: list[tuple[str, CatalogHit]] = []
        seen = set()
        for direction, query in queries:
            for result in search_catalogs(client, query, direction):
                searches.append(result)
                stored_job = db.get(ResearchJob, job_id)
                if stored_job is None or stored_job.status == ResearchJobStatus.cancelled:
                    db.rollback()
                    return
                _store_search(db, stored_job, result)
                db.commit()
                for hit in result.hits:
                    key = (hit.url or hit.identifier or hit.title).casefold()
                    if key in seen:
                        continue
                    seen.add(key)
                    hits.append((direction, hit))

        job = db.get(ResearchJob, job_id)
        if job is None or job.status == ResearchJobStatus.cancelled:
            return
        ran = [item for item in searches if item.status in {"ok", "empty"}]
        failed = [item for item in searches if item.status == "failed"]
        catalogs = []
        for item in searches:
            label = item.catalog_label
            if label not in catalogs:
                catalogs.append(label)
        job.searched_catalogs = "; ".join(catalogs)

        if not ran:
            job.status = ResearchJobStatus.failed
            job.outcome = "failed"
            job.error_message = "Every catalog search failed. No sources were retrieved."
            job.result_summary = job.error_message
            job.completed_at = None
            _event(db, job, job.progress_percent, "Search failed", job.error_message)
            db.commit()
            return

        _event(db, job, 55, "Reading retrieved records", "Collecting verbatim excerpts from the records that came back.")
        db.commit()

        geography, timeframe, population = _scope_fields(db, job)
        findings_stored = 0
        hits.sort(key=lambda item: _kind_rank(item[1].source_kind))
        for direction, hit in hits:
            job = db.get(ResearchJob, job_id)
            if job is None or job.status == ResearchJobStatus.cancelled:
                return
            if not _relevant(search_query, hit):
                continue
            text, retrieved_from = _fetch_text(client, hit)
            excerpt = verbatim_excerpt(text, search_query) if text else None
            excerpt_note = None
            if excerpt:
                grounded = grounded_quote(excerpt, search_query)
                if grounded is None:
                    excerpt_note = "A model reply was discarded because it was not a quote from the retrieved source."
                    excerpt = verbatim_excerpt(text, job.query)
                else:
                    excerpt = grounded
            elif text:
                excerpt_note = "The retrieved text had no sentence that could be quoted."
            else:
                excerpt_note = "The source text was not accessible. The catalog listing is stored, and no passage was invented."
            stance, overlap = stance_for(search_query, excerpt, hit.title)
            if direction == "contradicting" and stance == "supports" and overlap < 0.35:
                stance = "contextualizes"
            source = _source_for_hit(db, hit)
            if job.dossier_id:
                already = (
                    db.query(DossierSource)
                    .filter(DossierSource.dossier_id == job.dossier_id, DossierSource.source_id == source.id)
                    .first()
                )
                if already is None:
                    db.add(DossierSource(dossier_id=job.dossier_id, source_id=source.id, note="Found by automated research."))
            db.commit()
            try:
                run_source_checks(db, source.id, transport=client)
            except Exception as exc:
                check_status = f"check_failed: {exc}"[:40]
            else:
                source = db.get(Source, source.id)
                check_status = findability_for_source(db, source.id) if source is not None else "not_checked"
            citation_id, link_id = (None, None)
            if excerpt and job.claim_id and overlap >= 0.12:
                citation_id, link_id = _link_claim(db, job, source, excerpt, stance)
            finding = ResearchFinding(
                job_id=job.id,
                subject_type=job.subject_type or "query",
                subject_id=job.subject_id or job.id,
                source_id=source.id,
                citation_id=citation_id,
                claim_evidence_id=link_id,
                catalog=hit.catalog,
                catalog_label=hit.catalog_label,
                query=search_query if direction == "question" else contradict_query(search_query),
                title=hit.title[:500],
                url=hit.url,
                identifier=hit.identifier,
                excerpt=excerpt,
                excerpt_note=excerpt_note,
                stance=stance,
                overlap_score=overlap,
                source_kind=hit.source_kind,
                retrieved_at=utcnow(),
                retrieved_from=retrieved_from or hit.retrieved_from,
                check_status=str(check_status)[:40] if check_status else None,
                scope_note=scope_note(excerpt, geography, timeframe, population),
            )
            db.add(finding)
            findings_stored += 1
            db.commit()

        job = db.get(ResearchJob, job_id)
        if job is None or job.status == ResearchJobStatus.cancelled:
            return
        supporting = db.query(ResearchFinding).filter(ResearchFinding.job_id == job.id, ResearchFinding.stance == "supports").count()
        contradicting = db.query(ResearchFinding).filter(ResearchFinding.job_id == job.id, ResearchFinding.stance == "contradicts").count()
        primary = db.query(ResearchFinding).filter(ResearchFinding.job_id == job.id, ResearchFinding.source_kind.in_(PRIMARY_KINDS)).count()
        if findings_stored == 0 and not failed:
            outcome = "no_results"
            summary = "The search ran and found no records for this topic."
        elif findings_stored == 0 and failed:
            outcome = "partial"
            summary = (
                f"The search ran. {len(failed)} catalog search(es) failed, and no records were kept."
            )
        elif failed:
            outcome = "partial"
            summary = (
                f"Found {findings_stored} record(s), including {primary} primary or official record(s). "
                f"{supporting} bear toward the statement and {contradicting} bear against it. "
                f"{len(failed)} catalog search(es) failed. A search hit is not proof."
            )
        else:
            outcome = "found"
            summary = (
                f"Found {findings_stored} record(s), including {primary} primary or official record(s). "
                f"{supporting} bear toward the statement and {contradicting} bear against it. "
                "A search hit is not proof, and nothing here is marked Verified."
            )
        job.status = ResearchJobStatus.completed
        job.outcome = outcome
        job.progress_percent = 100
        job.current_step = "Search finished"
        job.result_summary = summary
        job.error_message = None if outcome != "partial" else f"{len(failed)} catalog search(es) failed."
        job.completed_at = utcnow()
        _event(db, job, 100, "Search finished", summary)
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(ResearchJob, job_id)
        if job and job.status != ResearchJobStatus.cancelled:
            job.status = ResearchJobStatus.failed
            job.outcome = "failed"
            job.error_message = str(exc)[:2000]
            job.completed_at = None
            db.add(ResearchJobEvent(
                job_id=job.id,
                progress_percent=job.progress_percent,
                step="Search failed",
                message=job.error_message,
            ))
            db.commit()
        raise
    finally:
        db.close()
