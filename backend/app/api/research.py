from fastapi import APIRouter, Depends, Header, HTTPException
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
    "waiting": "Waiting for the research assistant",
}
OUTCOME_WORDS = {
    "found": "Records were found",
    "no_results": "The search ran and found no records",
    "quotes_rejected": "Every submitted quote was rejected",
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
    "company_filing": "Company filing",
    "peer_reviewed": "Scholarly record",
    "reputable_news": "News report",
    "expert_analysis": "Expert analysis",
    "advocacy": "Advocacy source",
    "user_generated": "User-generated source",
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
    findings.sort(key=lambda row: (-(row.overlap_score or 0), kind_rank.get(row.source_kind, 9), row.id))
    searched = [row for row in searches if row.status in {"ok", "empty", "failed"}]
    failed = [row for row in searches if row.status == "failed"]
    unset = [row for row in searches if row.status == "not_set_up"]
    catalogs_tried = {row.catalog for row in searched}
    if (job.searched_catalogs or "").startswith("Research assistant submitted"):
        search_summary = job.searched_catalogs
    else:
        source_word = "source" if len(catalogs_tried) == 1 else "sources"
        search_summary = f"Searched {len(catalogs_tried)} {source_word}"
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
                "point": row.point or row.query,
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


def _subject_question(db: Session, subject_type: str, subject_id: int) -> tuple[str, str]:
    from app.services.research.reuse import scope_for

    if subject_type == "debate":
        debate = db.get(Debate, subject_id)
        if debate is not None:
            return debate.fixed_question, scope_for(db, debate_id=debate.id, claim_id=None)
    if subject_type == "claim":
        claim = db.get(Claim, subject_id)
        if claim is not None:
            return claim.body, scope_for(db, debate_id=None, claim_id=claim.id)
    return "", ""


def _direction_for_question(item: dict, question: str, scope: str) -> dict:
    from app.services.research.match import same_question

    point = item.get("point") or item.get("query") or ""
    if question and point and not same_question(question, point, scope, scope):
        item["direction_applies"] = False
        item["stance_label"] = (
            f"Judged against the original point “{point}”: {item.get('stance_label')}. "
            "Not rejudged for this wording."
        )
    else:
        item["direction_applies"] = True
    return item


def _report(db: Session, *, subject_type: str, subject_id: int, skip_reason: str | None = None) -> dict:
    jobs = _jobs_for(db, subject_type, subject_id)
    latest = jobs[-1] if jobs else None
    reuse_note = None
    reused_at = None
    if latest is None:
        from app.services.research.reuse import latest_reuse

        reuse = latest_reuse(db, subject_type, subject_id)
        if reuse is not None:
            latest = db.get(ResearchJob, reuse.job_id)
            if latest is not None:
                jobs = [latest]
                reused_at = latest.completed_at
                if reuse.kind == "shared_in_progress":
                    reuse_note = "This item shares research that is already in progress. Unreviewed research is not a reviewed library answer."
                else:
                    reuse_note = "Reused unreviewed research. This is not a reviewed library answer."
    from app.services.research.reuse import linked_findings

    reused_findings = linked_findings(db, subject_type, subject_id)
    if reused_findings and latest is None:
        source_job = db.get(ResearchJob, reused_findings[0].job_id)
        if source_job is not None:
            latest = source_job
            jobs = [source_job]
            reused_at = source_job.completed_at or reused_findings[0].retrieved_at
            reuse_note = (
                "Reused stored findings for this point. "
                "This is unreviewed research, not a reviewed library answer."
            )
    elif reused_findings and latest is not None:
        reused_at = reused_findings[0].retrieved_at
        if latest.status.value in {"queued", "running", "waiting"}:
            gap_state = "EPIC linked them and is researching the gap."
        else:
            gap_state = "EPIC linked them and finished researching the gap."
        reuse_note = (
            "Some stored findings already address this point. "
            f"{gap_state} "
            "This is unreviewed research, not a reviewed library answer."
        )
    payload = {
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
        "reuse_note": reuse_note,
        "reused_at": reused_at,
    }
    question, scope = _subject_question(db, subject_type, subject_id)
    if reused_findings and payload["latest"] is not None:
        own_job = bool(jobs_for_subject := _jobs_for(db, subject_type, subject_id))
        linked_ids = {finding.id for finding in reused_findings}
        if not own_job:
            payload["latest"]["findings"] = [
                item for item in payload["latest"]["findings"] if item["id"] in linked_ids
            ]
        seen = {item["id"] for item in payload["latest"]["findings"]}
        seen_quotes = {(item.get("url"), item.get("excerpt")) for item in payload["latest"]["findings"]}
        for finding in reused_findings:
            if finding.id in seen or (finding.url, finding.excerpt) in seen_quotes:
                continue
            payload["latest"]["findings"].append(_finding_payload(finding))
            seen_quotes.add((finding.url, finding.excerpt))
        payload["latest"]["findings"] = [
            _direction_for_question(item, question, scope) for item in payload["latest"]["findings"]
        ]
    elif payload["latest"] is not None:
        payload["latest"]["findings"] = [
            _direction_for_question(item, question, scope) for item in payload["latest"]["findings"]
        ]
    return payload


def _finding_payload(finding: ResearchFinding) -> dict:
    return {
        "id": finding.id,
        "title": finding.title,
        "url": finding.url,
        "identifier": finding.identifier,
        "excerpt": finding.excerpt,
        "excerpt_note": finding.excerpt_note,
        "what_the_source_says": finding.excerpt or finding.excerpt_note,
        "stance": finding.stance,
        "stance_label": (
            f"Gives this answer: {finding.answer_given}" if finding.stance == "answers" and finding.answer_given
            else STANCE_WORDS.get(finding.stance, finding.stance)
        ),
        "answer_given": finding.answer_given,
        "source_kind": KIND_WORDS.get(finding.source_kind, "Record"),
        "catalog": finding.catalog_label,
        "query": finding.query,
        "point": finding.point or finding.query,
        "retrieved_at": finding.retrieved_at,
        "retrieved_from": finding.retrieved_from,
        "source_id": finding.source_id,
        "check_status": finding.check_status,
        "scope_note": finding.scope_note,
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


def _assistant_token(x_epic_assistant_token: str | None = Header(default=None)) -> None:
    from app.core.config import settings

    expected = settings.research_assistant_token.strip()
    if not expected or x_epic_assistant_token != expected:
        raise HTTPException(status_code=401, detail="Research assistant token required")


@router.get("/research/assistant/jobs")
def assistant_jobs(db: Session = Depends(get_db), _: None = Depends(_assistant_token)):
    from app.services.research.assistant import list_waiting

    return {"jobs": list_waiting(db)}


@router.post("/research/assistant/jobs/{job_id}/take")
def assistant_take(job_id: int, payload: dict, db: Session = Depends(get_db), _: None = Depends(_assistant_token)):
    from app.services.research.assistant import take_job

    try:
        return take_job(db, job_id, str(payload.get("assistant_id") or "assistant"))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/research/assistant/jobs/{job_id}/submit")
def assistant_submit(job_id: int, payload: dict, db: Session = Depends(get_db), _: None = Depends(_assistant_token)):
    from app.services.research.assistant import submit_results

    try:
        return submit_results(db, job_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/research/assistant/extract")
def assistant_extract(payload: dict, _: None = Depends(_assistant_token)):
    from app.services.research.assistant import extract_url

    return extract_url(str(payload.get("url") or ""))


@router.get("/knowledge/dossiers/{dossier_id}/research")
def dossier_research(dossier_id: int, db: Session = Depends(get_db)):
    dossier = db.get(TopicDossier, dossier_id)
    if dossier is None:
        raise HTTPException(status_code=404, detail="Topic dossier not found")
    return _report(db, subject_type="dossier", subject_id=dossier_id)
