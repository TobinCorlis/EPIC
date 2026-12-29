"""Reuse earlier research when the question, claim, and scope are the same."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.claim import Claim
from app.models.debate import Debate
from app.models.knowledge import ResearchJob, ResearchJobStatus
from app.models.research import ResearchFinding, ResearchFindingLink, ResearchFindingTerm, ResearchJobTerm, ResearchReuse
from app.services.factcheck.status import has_retraction
from app.services.research.match import content_terms, match_key, related_question, scope_text

OPEN = {ResearchJobStatus.queued, ResearchJobStatus.running, ResearchJobStatus.waiting}


def scope_for(db: Session, *, debate_id: int | None, claim_id: int | None) -> str:
    if claim_id:
        claim = db.get(Claim, claim_id)
        if claim is not None:
            return scope_text(claim.scope_population, claim.scope_timeframe, claim.scope_geography)
    if debate_id:
        debate = db.get(Debate, debate_id)
        if debate is not None:
            return scope_text(debate.question_population, debate.question_timeframe, debate.question_geography, debate.question_metric)
    return scope_text(None, None, None)


def index_job(db: Session, job: ResearchJob) -> None:
    job.scope_key = scope_for(db, debate_id=job.debate_id, claim_id=job.claim_id)
    job.match_key = match_key(job.query, job.scope_key or "")
    for term in content_terms(job.query):
        db.add(ResearchJobTerm(job_id=job.id, term=term[:80]))


def _trustworthy(db: Session, job: ResearchJob) -> bool:
    if job.status != ResearchJobStatus.completed or job.outcome != "found":
        return False
    if job.completed_at is None:
        return False
    if job.completed_at < utcnow() - timedelta(days=settings.research_reuse_days):
        return False
    findings = db.query(ResearchFinding).filter(ResearchFinding.job_id == job.id).all()
    if not findings:
        return False
    for finding in findings:
        if finding.source_id and has_retraction(db, finding.source_id):
            return False
    return True


def find_identical_open(db: Session, key: str) -> ResearchJob | None:
    return (
        db.query(ResearchJob)
        .filter(ResearchJob.match_key == key, ResearchJob.status.in_(OPEN))
        .order_by(ResearchJob.id.desc())
        .first()
    )


def find_identical_complete(db: Session, key: str) -> ResearchJob | None:
    jobs = (
        db.query(ResearchJob)
        .filter(ResearchJob.match_key == key, ResearchJob.status == ResearchJobStatus.completed)
        .order_by(ResearchJob.completed_at.desc(), ResearchJob.id.desc())
        .limit(5)
        .all()
    )
    for job in jobs:
        if _trustworthy(db, job):
            return job
    return None


def find_related(db: Session, question: str, scope: str) -> list[ResearchJob]:
    terms = list(content_terms(question))
    if not terms:
        return []
    rows = (
        db.query(ResearchJobTerm.job_id, func.count(ResearchJobTerm.id))
        .filter(ResearchJobTerm.term.in_(terms))
        .group_by(ResearchJobTerm.job_id)
        .order_by(func.count(ResearchJobTerm.id).desc())
        .limit(12)
        .all()
    )
    related = []
    for job_id, _count in rows:
        job = db.get(ResearchJob, job_id)
        if job is None or not _trustworthy(db, job):
            continue
        if (job.scope_key or "") != (scope or ""):
            continue
        if related_question(question, job.query):
            related.append(job)
        if len(related) >= 3:
            break
    return related


def record_reuse(db: Session, subject_type: str, subject_id: int, job_id: int, kind: str) -> None:
    db.add(ResearchReuse(subject_type=subject_type, subject_id=subject_id, job_id=job_id, kind=kind, created_at=utcnow()))


def index_finding(db: Session, finding: ResearchFinding, scope: str) -> None:
    from app.services.research.match import match_key

    point = (finding.point or finding.query or "").strip()
    finding.point = point
    finding.scope_key = scope
    finding.point_key = match_key(point, scope)
    terms = content_terms(point) | content_terms(finding.excerpt)
    for term in terms:
        db.add(ResearchFindingTerm(finding_id=finding.id, term=term[:80]))


def _finding_fresh(db: Session, finding: ResearchFinding) -> bool:
    job = db.get(ResearchJob, finding.job_id)
    if job is None or job.status != ResearchJobStatus.completed or job.outcome not in {"found", "partial"}:
        return False
    if finding.retrieved_at < utcnow() - timedelta(days=settings.research_reuse_days):
        return False
    if finding.source_id and has_retraction(db, finding.source_id):
        return False
    return bool(finding.excerpt)


def finding_matches(question: str, finding: ResearchFinding, scope: str) -> bool:
    from app.services.research.match import negated, numbers, same_question
    from app.services.research.query import addresses_point, term_keys

    if (finding.scope_key or "") != (scope or ""):
        return False
    point = finding.point or finding.query or ""
    passage = finding.excerpt or ""
    if numbers(question) and not set(numbers(question)) <= set(numbers(point) + numbers(passage)):
        return False
    if negated(question) != negated(point):
        return False
    if same_question(question, point, scope, finding.scope_key or ""):
        return True
    needed = term_keys(question)
    if not needed:
        return False
    # A later question matches only when its own subject terms are in the passage
    # or the stored point. Shared category words are not enough.
    covered = term_keys(passage) | term_keys(point) | term_keys(finding.title or "")
    if not needed <= covered:
        return False
    if needed <= term_keys(point):
        return True
    return addresses_point(question, passage, finding.title) or needed <= term_keys(passage)


def matching_findings(db: Session, question: str, scope: str) -> list[ResearchFinding]:
    terms = list(content_terms(question))
    if not terms:
        return []
    rows = (
        db.query(ResearchFindingTerm.finding_id, func.count(ResearchFindingTerm.id))
        .filter(ResearchFindingTerm.term.in_(terms))
        .group_by(ResearchFindingTerm.finding_id)
        .order_by(func.count(ResearchFindingTerm.id).desc())
        .limit(30)
        .all()
    )
    matched = []
    for finding_id, _count in rows:
        finding = db.get(ResearchFinding, finding_id)
        if finding is None or not _finding_fresh(db, finding):
            continue
        if finding_matches(question, finding, scope):
            matched.append(finding)
    return matched


ANSWERING = {"supports", "contradicts", "answers"}


def _same_point(question: str, finding: ResearchFinding, scope: str) -> bool:
    from app.services.research.match import same_question

    point = finding.point or finding.query or ""
    return same_question(question, point, scope, finding.scope_key or "")


def _answering_for_question(findings: list[ResearchFinding], question: str | None, scope: str) -> list[ResearchFinding]:
    answering = [finding for finding in findings if finding.stance in ANSWERING]
    if not question:
        return answering
    return [finding for finding in answering if _same_point(question, finding, scope)]


def _contrary_searched(db: Session | None, findings: list[ResearchFinding]) -> bool:
    if db is None:
        return False
    for job_id in {finding.job_id for finding in findings}:
        job = db.get(ResearchJob, job_id)
        if job is not None and job.contrary_searched:
            return True
    return False


def coverage(
    findings: list[ResearchFinding],
    db: Session | None = None,
    question: str | None = None,
    scope: str = "",
) -> str:
    if not findings:
        return "none"
    answering = _answering_for_question(findings, question, scope)
    if not answering:
        return "partial"
    sources = {finding.source_id or finding.url or finding.id for finding in answering}
    if len(sources) >= 2 and _contrary_searched(db, answering):
        return "full"
    return "partial"


def gap_description(
    question: str,
    findings: list[ResearchFinding],
    db: Session | None = None,
    scope: str = "",
) -> str:
    if not findings:
        return "No stored finding addresses this point. Research the question."
    answering = _answering_for_question(findings, question, scope)
    sources = {finding.source_id or finding.url or finding.id for finding in answering}
    missing = []
    if findings and not answering:
        missing.append("stored findings were judged against a different wording, or only give context")
    if len(sources) < 2:
        missing.append("fewer than two independent answering sources are stored for this wording")
    if not _contrary_searched(db, answering or findings):
        missing.append("no recorded search for contrary evidence")
    if not missing:
        return "Stored findings do not fully cover this point. Research what is still missing."
    return "Gap: " + "; ".join(missing) + f". Research what is still missing for: {question}"


def link_findings(db: Session, subject_type: str, subject_id: int, findings: list[ResearchFinding], kind: str) -> None:
    for finding in findings:
        db.add(ResearchFindingLink(
            subject_type=subject_type,
            subject_id=subject_id,
            finding_id=finding.id,
            kind=kind,
            created_at=utcnow(),
        ))


def linked_findings(db: Session, subject_type: str, subject_id: int) -> list[ResearchFinding]:
    links = (
        db.query(ResearchFindingLink)
        .filter(ResearchFindingLink.subject_type == subject_type, ResearchFindingLink.subject_id == subject_id)
        .order_by(ResearchFindingLink.id)
        .all()
    )
    findings = []
    for link in links:
        finding = db.get(ResearchFinding, link.finding_id)
        if finding is not None:
            findings.append(finding)
    return findings


def latest_reuse(db: Session, subject_type: str, subject_id: int) -> ResearchReuse | None:
    return (
        db.query(ResearchReuse)
        .filter(ResearchReuse.subject_type == subject_type, ResearchReuse.subject_id == subject_id)
        .order_by(ResearchReuse.id.desc())
        .first()
    )
