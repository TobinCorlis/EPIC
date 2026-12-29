"""Queue evidence research when a factual topic, claim, answer, or argument appears."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.claim import Claim, ClaimType
from app.models.debate import Debate
from app.models.knowledge import ResearchJob, ResearchJobEvent, ResearchJobStatus, TopicDossier
from app.models.library import ReferenceEntry
from app.services.reference_library import find_entry, latest_version


SKIP_UNANSWERABLE = "not_factually_answerable"
SKIP_OPINION = "opinion"
SKIP_LIBRARY = "reused_library"


def _factual_debate(debate: Debate | None) -> bool:
    if debate is None:
        return False
    return getattr(debate, "answerability", "factual") != "not_factually_answerable"


def existing_open_job(db: Session, subject_type: str, subject_id: int) -> ResearchJob | None:
    return (
        db.query(ResearchJob)
        .filter(
            ResearchJob.subject_type == subject_type,
            ResearchJob.subject_id == subject_id,
            ResearchJob.status.in_({ResearchJobStatus.queued, ResearchJobStatus.running, ResearchJobStatus.waiting}),
        )
        .order_by(ResearchJob.id.desc())
        .first()
    )


def queue_research(
    db: Session,
    *,
    query: str,
    subject_type: str,
    subject_id: int,
    debate_id: int | None = None,
    claim_id: int | None = None,
    argument_node_id: int | None = None,
    dossier_id: int | None = None,
    library_entry_id: int | None = None,
    message: str = "Evidence search queued",
    force: bool = False,
) -> int | None:
    text = (query or "").strip()
    if len(text) < 3:
        return None
    existing = existing_open_job(db, subject_type, subject_id)
    if existing is not None and not force:
        return existing.id
    from app.services.research.reuse import (
        find_identical_complete,
        find_identical_open,
        find_related,
        index_job,
        record_reuse,
        scope_for,
    )

    scope = scope_for(db, debate_id=debate_id, claim_id=claim_id)
    key = None
    related_ids = []
    if not force:
        from app.services.research.match import match_key

        key = match_key(text, scope)
        open_job = find_identical_open(db, key)
        if open_job is not None:
            record_reuse(db, subject_type, subject_id, open_job.id, "shared_in_progress")
            return open_job.id
        complete = find_identical_complete(db, key)
        if complete is not None:
            record_reuse(db, subject_type, subject_id, complete.id, "reused")
            return None
        from app.services.research.reuse import coverage, link_findings, matching_findings

        point_findings = matching_findings(db, text, scope)
        level = coverage(point_findings, db=db, question=text, scope=scope)
        if level == "full":
            link_findings(db, subject_type, subject_id, point_findings, "full")
            return None
        if level == "partial":
            link_findings(db, subject_type, subject_id, point_findings, "partial")
        related_ids = [job.id for job in find_related(db, text, scope)]
    job = ResearchJob(
        query=text,
        dossier_id=dossier_id,
        status=ResearchJobStatus.queued,
        current_step="Queued",
        subject_type=subject_type,
        subject_id=subject_id,
        debate_id=debate_id,
        claim_id=claim_id,
        argument_node_id=argument_node_id,
        library_entry_id=library_entry_id,
        related_job_ids=",".join(str(item) for item in related_ids) or None,
    )
    db.add(job)
    db.flush()
    index_job(db, job)
    db.add(ResearchJobEvent(job_id=job.id, progress_percent=0, step="Queued", message=message))
    return job.id


def library_covers_question(db: Session, question: str, population, timeframe, geography, metric) -> ReferenceEntry | None:
    entry = find_entry(db, question, population, timeframe, geography, metric)
    if entry is None or entry.stale:
        return None
    version = latest_version(db, entry.id)
    if version is None or version.status not in {"supported", "verified"}:
        return None
    return entry


def queue_for_debate(db: Session, debate: Debate) -> list[int]:
    if not _factual_debate(debate):
        return []
    covered = library_covers_question(
        db,
        debate.fixed_question,
        debate.question_population,
        debate.question_timeframe,
        debate.question_geography,
        debate.question_metric,
    )
    if covered is not None and not debate.library_stale:
        return []
    job_id = queue_research(
        db,
        query=debate.fixed_question,
        subject_type="debate",
        subject_id=debate.id,
        debate_id=debate.id,
        library_entry_id=covered.id if covered is not None else None,
        message="Evidence search queued for this question",
    )
    return [job_id] if job_id else []


def queue_for_claim(db: Session, debate: Debate, claim: Claim) -> list[int]:
    if not _factual_debate(debate):
        return []
    if claim.answerability == "not_factually_answerable":
        return []
    if claim.claim_type == ClaimType.opinion:
        return []
    if getattr(claim, "library_point_status", None) == "covered":
        return []
    job_id = queue_research(
        db,
        query=claim.body,
        subject_type="claim",
        subject_id=claim.id,
        debate_id=debate.id,
        claim_id=claim.id,
        message="Evidence search queued for this claim",
    )
    return [job_id] if job_id else []


def queue_for_argument(db: Session, debate: Debate, node) -> list[int]:
    if not _factual_debate(debate):
        return []
    if getattr(node, "library_point_status", None) == "covered":
        return []
    job_id = queue_research(
        db,
        query=node.body,
        subject_type="argument_node",
        subject_id=node.id,
        debate_id=debate.id,
        claim_id=node.claim_id,
        argument_node_id=node.id,
        message="Evidence search queued for this debate argument",
    )
    return [job_id] if job_id else []


def queue_for_turn(db: Session, debate: Debate, turn) -> list[int]:
    if not _factual_debate(debate):
        return []
    body = (turn.body or "").strip()
    if len(body) < 3:
        return []
    job_id = queue_research(
        db,
        query=body,
        subject_type="turn",
        subject_id=turn.id,
        debate_id=debate.id,
        message="Evidence search queued for this debate argument",
    )
    return [job_id] if job_id else []


def queue_for_dossier(db: Session, dossier: TopicDossier) -> list[int]:
    job_id = queue_research(
        db,
        query=dossier.question,
        subject_type="dossier",
        subject_id=dossier.id,
        dossier_id=dossier.id,
        message="Evidence search queued for this topic",
    )
    return [job_id] if job_id else []


def queue_for_knowledge_claim(db: Session, claim) -> list[int]:
    job_id = queue_research(
        db,
        query=claim.body,
        subject_type="knowledge_claim",
        subject_id=claim.id,
        dossier_id=claim.dossier_id,
        message="Evidence search queued for this topic claim",
    )
    return [job_id] if job_id else []


def queue_for_library_entry(db: Session, entry: ReferenceEntry, facts: str | None = None, force: bool = False) -> list[int]:
    query = entry.question
    job_id = queue_research(
        db,
        query=query,
        subject_type="library_entry",
        subject_id=entry.id,
        library_entry_id=entry.id,
        message="Evidence search queued for this recorded answer",
        force=force,
    )
    return [job_id] if job_id else []


def queue_for_reevaluation(db: Session, request) -> list[int]:
    if request.entry_id:
        entry = db.get(ReferenceEntry, request.entry_id)
        if entry is None:
            return []
        return queue_for_library_entry(db, entry, force=True)
    if request.claim_id:
        claim = db.get(Claim, request.claim_id)
        if claim is None:
            return []
        debate = db.get(Debate, claim.debate_id)
        if debate is None:
            return []
        return queue_for_claim(db, debate, claim)
    if request.knowledge_claim_id:
        from app.models.knowledge import KnowledgeClaim

        knowledge = db.get(KnowledgeClaim, request.knowledge_claim_id)
        if knowledge is None:
            return []
        return queue_for_knowledge_claim(db, knowledge)
    return []
