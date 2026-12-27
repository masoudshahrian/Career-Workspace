"""SQLAlchemy models for the CareerPilot Phase 2 evidence store."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    profile: Mapped["CandidateProfile"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("char_length(email) > 3 AND email = lower(email)", name="ck_users_email_lower"),
    )


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_user_sessions_user_id", "user_id"),
        CheckConstraint("char_length(token_hash) = 64", name="ck_user_sessions_token_hash"),
    )


class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    full_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    headline: Mapped[str | None] = mapped_column(Text, nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    user: Mapped[User] = relationship(back_populates="profile")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    document_type: Mapped[str] = mapped_column(String(32), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="uploaded")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    runs: Mapped[list["ProcessingRun"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="ProcessingRun.queued_at",
    )

    __table_args__ = (
        CheckConstraint(
            "document_type IN ('cv', 'cover_letter', 'other')",
            name="ck_documents_document_type",
        ),
        CheckConstraint(
            "status IN ('uploaded', 'processing', 'processed', 'partial', 'refused', 'failed', 'deleted')",
            name="ck_documents_status",
        ),
        CheckConstraint("size_bytes > 0", name="ck_documents_size_positive"),
        CheckConstraint("char_length(sha256) = 64", name="ck_documents_sha256_length"),
        Index("ix_documents_profile_uploaded", "profile_id", "uploaded_at"),
        Index("ix_documents_profile_sha256", "profile_id", "sha256"),
    )


class ProcessingRun(Base):
    __tablename__ = "processing_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    pipeline_version: Mapped[str] = mapped_column(String(64), nullable=False)
    engine: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    document: Mapped[Document] = relationship(back_populates="runs")
    pages: Mapped[list["DocumentPage"]] = relationship(
        back_populates="processing_run",
        cascade="all, delete-orphan",
        order_by="DocumentPage.page_number",
    )

    __table_args__ = (
        UniqueConstraint("document_id", "pipeline_version", name="uq_processing_runs_document_pipeline"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'partial', 'refused', 'failed')",
            name="ck_processing_runs_status",
        ),
        CheckConstraint("attempts >= 0 AND max_attempts > 0", name="ck_processing_runs_attempts"),
        CheckConstraint("processing_ms IS NULL OR processing_ms >= 0", name="ck_processing_runs_processing_ms"),
        Index("ix_processing_runs_document_id", "document_id"),
    )


class DocumentPage(Base):
    __tablename__ = "document_pages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    processing_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("processing_runs.id", ondelete="CASCADE"), nullable=False
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    width_pt: Mapped[float | None] = mapped_column(Float, nullable=True)
    height_pt: Mapped[float | None] = mapped_column(Float, nullable=True)
    text_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence_scope: Mapped[str] = mapped_column(String(32), nullable=False, default="none", server_default="none")

    processing_run: Mapped[ProcessingRun] = relationship(back_populates="pages")
    blocks: Mapped[list["DocumentBlock"]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
        order_by="DocumentBlock.block_index",
    )

    __table_args__ = (
        UniqueConstraint("processing_run_id", "page_number", name="uq_document_pages_run_page"),
        CheckConstraint("page_number > 0", name="ck_document_pages_page_positive"),
        CheckConstraint(
            "text_origin IN ('text_layer', 'ocr', 'native', 'none')",
            name="ck_document_pages_text_origin",
        ),
        CheckConstraint(
            "confidence_scope IN ('none', 'candidate_mean', 'line_mean')",
            name="ck_document_pages_confidence_scope",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_document_pages_confidence_range",
        ),
        Index("ix_document_pages_document_id", "document_id"),
    )


class DocumentBlock(Base):
    __tablename__ = "document_blocks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    page_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("document_pages.id", ondelete="CASCADE"), nullable=False
    )
    block_index: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    x0: Mapped[float | None] = mapped_column(Float, nullable=True)
    y0: Mapped[float | None] = mapped_column(Float, nullable=True)
    x1: Mapped[float | None] = mapped_column(Float, nullable=True)
    y1: Mapped[float | None] = mapped_column(Float, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)

    page: Mapped[DocumentPage] = relationship(back_populates="blocks")

    __table_args__ = (
        UniqueConstraint("page_id", "block_index", name="uq_document_blocks_page_index"),
        CheckConstraint("block_index >= 0", name="ck_document_blocks_index_nonnegative"),
        CheckConstraint(
            "kind IN ('paragraph', 'heading', 'list_item', 'table_cell', 'line', 'unknown')",
            name="ck_document_blocks_kind",
        ),
        CheckConstraint(
            "source IN ('text_layer', 'docx_native', 'image_ocr', 'pdf_page_ocr', 'manual')",
            name="ck_document_blocks_source",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_document_blocks_confidence_range",
        ),
        CheckConstraint(
            "char_start IS NULL OR char_start >= 0",
            name="ck_document_blocks_char_start",
        ),
        CheckConstraint(
            "char_end IS NULL OR char_end >= 0",
            name="ck_document_blocks_char_end",
        ),
    )


class ProfileClaim(Base):
    __tablename__ = "profile_claims"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=True
    )
    document_block_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("document_blocks.id", ondelete="CASCADE"), nullable=True
    )
    field_path: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalized_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    method: Mapped[str] = mapped_column(String(64), nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", server_default="pending")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supersedes_claim_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("profile_claims.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    document_block: Mapped["DocumentBlock | None"] = relationship("DocumentBlock")
    document: Mapped["Document | None"] = relationship("Document")

    __table_args__ = (
        CheckConstraint(
            "review_status IN ('pending', 'accepted', 'edited', 'rejected', 'superseded')",
            name="ck_profile_claims_review_status",
        ),
        CheckConstraint(
            "document_block_id IS NOT NULL OR method = 'manual'",
            name="ck_profile_claims_evidence_or_manual",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_profile_claims_confidence_range",
        ),
        Index("ix_profile_claims_profile_status", "profile_id", "review_status"),
        Index("ix_profile_claims_document_id", "document_id"),
        Index("ix_profile_claims_document_block_id", "document_block_id"),
    )


class ProfileFieldClaim(Base):
    """Tracks which reviewed claim supplied each canonical scalar profile field."""

    __tablename__ = "profile_field_claims"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    field_path: Mapped[str] = mapped_column(String(255), nullable=False)
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("profile_claims.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("profile_id", "field_path", name="uq_profile_field_claims_profile_field"),
        UniqueConstraint("claim_id", name="uq_profile_field_claims_claim"),
        Index("ix_profile_field_claims_profile_id", "profile_id"),
    )


class _EntryClaimMixin:
    """Common provenance columns for canonical reviewed profile rows."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("profile_claims.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())


class Experience(_EntryClaimMixin, Base):
    __tablename__ = "experiences"

    company: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    end_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_current: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    date_precision: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown", server_default="unknown")

    claim: Mapped[ProfileClaim] = relationship("ProfileClaim")

    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_experiences_claim"),
        CheckConstraint("company IS NOT NULL OR title IS NOT NULL", name="ck_experiences_company_or_title"),
        CheckConstraint(
            "date_precision IN ('year', 'month', 'unknown')",
            name="ck_experiences_date_precision",
        ),
        Index("ix_experiences_profile_id", "profile_id"),
    )


class Education(_EntryClaimMixin, Base):
    __tablename__ = "educations"

    institution: Mapped[str | None] = mapped_column(Text, nullable=True)
    degree: Mapped[str | None] = mapped_column(Text, nullable=True)
    field_of_study: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    end_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_current: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    date_precision: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown", server_default="unknown")

    claim: Mapped[ProfileClaim] = relationship("ProfileClaim")

    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_educations_claim"),
        CheckConstraint(
            "institution IS NOT NULL OR degree IS NOT NULL",
            name="ck_educations_institution_or_degree",
        ),
        CheckConstraint(
            "date_precision IN ('year', 'month', 'unknown')",
            name="ck_educations_date_precision",
        ),
        Index("ix_educations_profile_id", "profile_id"),
    )


class Project(_EntryClaimMixin, Base):
    __tablename__ = "projects"

    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    end_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_current: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    date_precision: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown", server_default="unknown")

    claim: Mapped[ProfileClaim] = relationship("ProfileClaim")

    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_projects_claim"),
        CheckConstraint(
            "date_precision IN ('year', 'month', 'unknown')",
            name="ck_projects_date_precision",
        ),
        Index("ix_projects_profile_id", "profile_id"),
    )


class Certification(_EntryClaimMixin, Base):
    __tablename__ = "certifications"

    name: Mapped[str] = mapped_column(Text, nullable=False)
    issuer: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issued_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    issued_month: Mapped[int | None] = mapped_column(Integer, nullable=True)

    claim: Mapped[ProfileClaim] = relationship("ProfileClaim")

    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_certifications_claim"),
        Index("ix_certifications_profile_id", "profile_id"),
    )


class Skill(_EntryClaimMixin, Base):
    __tablename__ = "skills"

    name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(Text, nullable=True)

    claim: Mapped[ProfileClaim] = relationship("ProfileClaim")

    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_skills_claim"),
        Index("ix_skills_profile_id", "profile_id"),
    )


class Link(_EntryClaimMixin, Base):
    __tablename__ = "links"

    label: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)

    claim: Mapped[ProfileClaim] = relationship("ProfileClaim")

    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_links_claim"),
        Index("ix_links_profile_id", "profile_id"),
    )


class JobDescription(Base):
    __tablename__ = "job_descriptions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    __table_args__ = (
        CheckConstraint("char_length(raw_text) > 0", name="ck_job_descriptions_text_nonempty"),
        Index("ix_job_descriptions_profile_created", "profile_id", "created_at"),
    )


class JobApplication(Base):
    __tablename__ = "job_applications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("job_descriptions.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="saved", server_default="saved")
    applied_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_letter: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_letter_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    cover_letter_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('saved', 'applied', 'interviewing', 'offer', 'rejected', 'withdrawn')",
            name="ck_job_applications_status",
        ),
        Index("ix_job_applications_profile_created", "profile_id", "created_at"),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    __table_args__ = (
        Index("ix_audit_events_user_created", "user_id", "created_at"),
        Index("ix_audit_events_entity", "entity_type", "entity_id"),
    )
