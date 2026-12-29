"""Mapped results of an automated evidence search.

A finding records what a retrieved source actually said. It is not a
verification and it is not a Supported or Verified label.
"""
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utcnow
from app.core.database import Base


class ResearchSearch(Base):
    __tablename__ = "research_searches"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("research_jobs.id"), index=True)
    catalog: Mapped[str] = mapped_column(String(80), index=True)
    catalog_label: Mapped[str] = mapped_column(String(120))
    query: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(String(20), default="question")
    status: Mapped[str] = mapped_column(String(20), index=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    request_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    job = relationship("ResearchJob", back_populates="searches")


class ResearchFinding(Base):
    __tablename__ = "research_findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("research_jobs.id"), index=True)
    subject_type: Mapped[str] = mapped_column(String(40), index=True)
    subject_id: Mapped[int] = mapped_column(Integer, index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id"), nullable=True, index=True)
    citation_id: Mapped[int | None] = mapped_column(ForeignKey("citations.id"), nullable=True)
    claim_evidence_id: Mapped[int | None] = mapped_column(ForeignKey("claim_evidence.id"), nullable=True)
    catalog: Mapped[str] = mapped_column(String(80))
    catalog_label: Mapped[str] = mapped_column(String(120))
    query: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    identifier: Mapped[str | None] = mapped_column(String(300), nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    excerpt_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_given: Mapped[str | None] = mapped_column(Text, nullable=True)
    stance: Mapped[str] = mapped_column(String(20), default="unknown")
    overlap_score: Mapped[float] = mapped_column(Float, default=0.0)
    source_kind: Mapped[str] = mapped_column(String(40), default="unknown")
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    retrieved_from: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    check_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    scope_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    point: Mapped[str | None] = mapped_column(Text, nullable=True)
    point_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    scope_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    job = relationship("ResearchJob", back_populates="findings")


class ResearchJobTerm(Base):
    __tablename__ = "research_job_terms"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("research_jobs.id"), index=True)
    term: Mapped[str] = mapped_column(String(80), index=True)


class ResearchFindingTerm(Base):
    __tablename__ = "research_finding_terms"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("research_findings.id"), index=True)
    term: Mapped[str] = mapped_column(String(80), index=True)


class ResearchFindingLink(Base):
    __tablename__ = "research_finding_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(40), index=True)
    subject_id: Mapped[int] = mapped_column(Integer, index=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("research_findings.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ResearchReuse(Base):
    __tablename__ = "research_reuse"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(40), index=True)
    subject_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("research_jobs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ResearchRejection(Base):
    __tablename__ = "research_rejections"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("research_jobs.id"), index=True)
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
