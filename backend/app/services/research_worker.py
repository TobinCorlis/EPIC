import argparse
import socket
import threading
import time

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.knowledge import ResearchJob, ResearchJobEvent, ResearchJobStatus
from app.core.clock import utcnow
from app.services.research.runner import run_research_job
from app.services.research.assistant import fallback_overdue_jobs


def claim_next_job(worker_id: str) -> int | None:
    """Atomically claim one queued job. PostgreSQL uses SKIP LOCKED for multi-worker safety."""
    db = SessionLocal()
    try:
        statement = (
            select(ResearchJob)
            .where(ResearchJob.status == ResearchJobStatus.queued)
            .order_by(ResearchJob.created_at, ResearchJob.id)
            .limit(1)
        )
        if db.bind and db.bind.dialect.name == "postgresql":
            statement = statement.with_for_update(skip_locked=True)
        job = db.execute(statement).scalar_one_or_none()
        if not job:
            return None
        job.status = ResearchJobStatus.running
        job.current_step = "Claimed by worker"
        job.claimed_at = utcnow()
        job.worker_id = worker_id
        job.attempt_count += 1
        db.add(ResearchJobEvent(
            job_id=job.id,
            progress_percent=job.progress_percent,
            step=job.current_step,
            message=f"Claimed by {worker_id}",
        ))
        db.commit()
        return job.id
    finally:
        db.close()


def process_job(job_id: int, delay: float = 0.0) -> None:
    """Run the evidence search for one claimed or queued job."""
    del delay
    run_research_job(job_id)


def run_worker(once: bool = False, poll_seconds: float | None = None) -> None:
    worker_id = f"{socket.gethostname()}:{__import__('os').getpid()}"
    interval = settings.worker_poll_seconds if poll_seconds is None else poll_seconds
    while True:
        fallback_overdue_jobs()
        job_id = claim_next_job(worker_id)
        if job_id is not None:
            process_job(job_id)
        elif once:
            return
        else:
            time.sleep(interval)
        if once:
            return


def enqueue_research_job(job_id: int) -> None:
    """Local convenience only; production leaves the row for the separate durable worker."""
    if not settings.research_auto_run:
        return
    if settings.app_env.lower() != "production":
        threading.Thread(
            target=process_job,
            args=(job_id,),
            daemon=True,
            name=f"epic-local-research-{job_id}",
        ).start()


def main() -> None:
    parser = argparse.ArgumentParser(description="EPIC durable research worker")
    parser.add_argument("--once", action="store_true", help="Process at most one queued job and exit")
    parser.add_argument("--poll-seconds", type=float, default=None)
    args = parser.parse_args()
    run_worker(once=args.once, poll_seconds=args.poll_seconds)


if __name__ == "__main__":
    main()
