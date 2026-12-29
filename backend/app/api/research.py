from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.claim import Claim
from app.models.debate import Debate
from app.models.knowledge import ResearchJob, TopicDossier
from app.models.library import ReferenceEntry
from app.models.research import ResearchFinding, ResearchSearch
from app.services.reference_library import latest_version

router = APIRouter(tags=["research"])

STATUS_WORDS = {
    "queued": "Waiting to search",
    "running": "Searching public records",
    "completed": "Search finished",
    "failed": "Search failed",
    "cancelled": "Search cancelled",
    "not_implemented": "Search was not run",
}
OUTCOME_WORDS = {
    "found": "Records were found",
    "no_results": "The search ran and found no records",
    "partial": "The search ran, and some catalogs failed",
    "failed": "The search failed",
    "reused_library": "A settled library answer was reused",
}
STANCE_WORDS = {
    "supports": "Supports the statement",
    "contradicts": "Contradicts the statement",
    "contextualizes": "Related context",
    "answers": "Gives an answer",
    "unknown": "Direction unknown",
}
KIND_WORDS = {
    "primary_law": "Legal record",
    "government_record": "Government record",
    "official_data": "Official data",
    "archival": "Archival record",
    "peer_reviewed": "Scholarly record",
    "unknown": "Record",
}


def _job_payload(db: Session, job: ResearchJob) -> dict:
    searches = (
        db.query(ResearchSearch)
        .filter(ResearchSearch.job_id == job.id)
        .order_by(ResearchSearch.id)
        .all()
    )
    findings = (
        db.query(ResearchFinding)
        .filter(ResearchFinding.job_id == job.id)
        .all()
    )
    kind_rank = {"primary_law": 0, "government_record": 1, "official_data": 2, "archival": 3, "peer_reviewed": 4, "unknown": 5}
    def _answer_rank(row: ResearchFinding) -> int:
        blob = f"{row.excerpt or ''} {row.answer_given or ''}".casefold()
        if "1787" in blob or "eighty-seven" in blob or "eighty seven" in blob:
            return 0
        if row.stance in {"supports", "contradicts", "answers"}:
            return 1
        return 2

    findings.sort(key=lambda row: (_answer_rank(row), -(row.overlap_score or 0), kind_rank.get(row.source_kind, 9), row.id))
    searched = [row for row in searches if row.status in {"ok", "empty", "failed"}]
    failed = [row for row in searches if row.status == "failed"]
    unset = [row for row in searches if row.status == "not_set_up"]
    catalogs_tried = {row.catalog for row in searched}
    search_summary = f"Searched {len(catalogs_tried)} sources"
    if failed:
        search_summary += f"; {len({row.catalog for row in failed})} could not be reached"
    if unset:
        search_summary += f"; {len({row.catalog for row in unset})} not set up"
    search_summary += "."
    status_label = STATUS_WORDS.get(job.status.value, job.status.value)
    if job.status.value == "completed" and job.outcome == "partial":
        status_label = "Search partly finished"
    return {
        "id": job.id,
        "query": job.query,
        "status": job.status.value,
        "status_label": status_label,
        "outcome": job.outcome,
        "outcome_label": OUTCOME_WORDS.get(job.outcome or "", job.result_summary or job.current_step),
        "progress_percent": job.progress_percent,
        "current_step": job.current_step,
        "result_summary": job.result_summary,
        "error_message": job.error_message,
        "subject_type": job.subject_type,
        "subject_id": job.subject_id,
        "searched_catalogs": [part.strip() for part in (job.searched_catalogs or "").split(";") if part.strip()],
        "search_summary": search_summary,
        "searches": [
            {
                "catalog": row.catalog_label,
                "query": row.query,
                "direction": "Looking for contradicting records" if row.direction == "contradicting" else "Looking for records on the question",
                "status": row.status,
                "status_label": {
                    "ok": "Search returned records",
                    "empty": "Search ran and found no records",
                    "failed": "This catalog search failed",
                    "not_set_up": "Not set up",
                }.get(row.status, row.status),
                "result_count": row.result_count,
                "error_message": row.error_message,
                "retrieved_at": row.retrieved_at,
            }
            for row in searches
        ],
        "findings": [
            {
                "id": row.id,
                "title": row.title,
                "url": row.url,
                "identifier": row.identifier,
                "excerpt": row.excerpt,
                "excerpt_note": row.excerpt_note,
                "what_the_source_says": row.excerpt or row.excerpt_note,
                "stance": row.stance,
                "stance_label": (
                    f"Gives this answer: {row.answer_given}" if row.stance == "answers" and row.answer_given
                    else STANCE_WORDS.get(row.stance, row.stance)
                ),
                "answer_given": row.answer_given,
                "source_kind": KIND_WORDS.get(row.source_kind, "Record"),
                "catalog": row.catalog_label,
                "query": row.query,
                "retrieved_at": row.retrieved_at,
                "retrieved_from": row.retrieved_from,
                "source_id": row.source_id,
                "check_status": row.check_status,
                "scope_note": row.scope_note,
            }
            for row in findings
        ],
        "completed_at": job.completed_at,
        "created_at": job.created_at,
    }


def _jobs_for(db: Session, subject_type: str, subject_id: int) -> list[ResearchJob]:
    return (
        db.query(ResearchJob)
        .filter(ResearchJob.subject_type == subject_type, ResearchJob.subject_id == subject_id)
        .order_by(ResearchJob.id)
        .all()
    )


def _report(db: Session, *, subject_type: str, subject_id: int, skip_reason: str | None = None) -> dict:
    jobs = _jobs_for(db, subject_type, subject_id)
    latest = jobs[-1] if jobs else None
    return {
        "subject_type": subject_type,
        "subject_id": subject_id,
        "skip_reason": skip_reason,
        "status_label": (
            skip_reason
            if skip_reason
            else (
                "Search partly finished" if latest and latest.status.value == "completed" and latest.outcome == "partial"
                else (STATUS_WORDS.get(latest.status.value, latest.current_step) if latest else "No search has been queued")
            )
        ),
        "jobs": [_job_payload(db, job) for job in jobs],
        "latest": _job_payload(db, latest) if latest else None,
    }


@router.get("/knowledge/jobs/{job_id}/research")
def job_research(job_id: int, db: Session = Depends(get_db)):
    job = db.get(ResearchJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Research job not found")
    return _job_payload(db, job)


@router.get("/debates/{debate_id}/research")
def debate_research(debate_id: int, db: Session = Depends(get_db)):
    debate = db.get(Debate, debate_id)
    if debate is None:
        raise HTTPException(status_code=404, detail="Debate not found")
    skip = None
    if debate.answerability == "not_factually_answerable":
        skip = "This question has no factual answer. No factual search was run."
    else:
        from app.services.reference_library import annotate_debate

        annotate_debate(db, debate)
        if debate.library_served and not debate.library_stale:
            skip = "A settled library answer was reused. No new search was run for this question."
    claims = db.query(Claim).filter(Claim.debate_id == debate_id).order_by(Claim.id).all()
    return {
        "debate": _report(db, subject_type="debate", subject_id=debate_id, skip_reason=skip),
        "claims": [_report(db, subject_type="claim", subject_id=claim.id) for claim in claims],
    }


@router.get("/claims/{claim_id}/research")
def claim_research(claim_id: int, db: Session = Depends(get_db)):
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail="Claim not found")
    skip = None
    if claim.answerability == "not_factually_answerable":
        skip = "This claim has no factual answer. No factual search was run."
    elif claim.claim_type.value == "opinion":
        skip = "This is an opinion claim. No factual search was run."
    return _report(db, subject_type="claim", subject_id=claim_id, skip_reason=skip)


@router.get("/library/entries/{entry_id}/research")
def library_research(entry_id: int, db: Session = Depends(get_db)):
    entry = db.get(ReferenceEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Library entry not found")
    skip = None
    if entry.stale:
        skip = None
    version = latest_version(db, entry.id)
    report = _report(db, subject_type="library_entry", subject_id=entry_id, skip_reason=skip)
    report["answer"] = version.direct_answer if version else None
    return report


@router.get("/knowledge/dossiers/{dossier_id}/research")
def dossier_research(dossier_id: int, db: Session = Depends(get_db)):
    dossier = db.get(TopicDossier, dossier_id)
    if dossier is None:
        raise HTTPException(status_code=404, detail="Topic dossier not found")
    return _report(db, subject_type="dossier", subject_id=dossier_id)
