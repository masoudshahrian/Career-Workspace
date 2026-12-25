"""Phase 3 canonical reviewed profile tables and field provenance.

Revision ID: 0002_phase3_review
Revises: 0001_initial
Create Date: 2026-12-25
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_phase3_review"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _provenance_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def _date_columns() -> list[sa.Column]:
    return [
        sa.Column("start_raw", sa.String(length=64), nullable=True),
        sa.Column("end_raw", sa.String(length=64), nullable=True),
        sa.Column("start_year", sa.Integer(), nullable=True),
        sa.Column("start_month", sa.Integer(), nullable=True),
        sa.Column("end_year", sa.Integer(), nullable=True),
        sa.Column("end_month", sa.Integer(), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=True),
        sa.Column("date_precision", sa.String(length=16), server_default="unknown", nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "profile_field_claims",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("field_path", sa.String(length=255), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("profile_id", "field_path", name="uq_profile_field_claims_profile_field"),
        sa.UniqueConstraint("claim_id", name="uq_profile_field_claims_claim"),
    )
    op.create_index("ix_profile_field_claims_profile_id", "profile_field_claims", ["profile_id"])

    op.create_table(
        "experiences",
        *_provenance_columns(),
        sa.Column("company", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_date_columns(),
        sa.CheckConstraint("company IS NOT NULL OR title IS NOT NULL", name="ck_experiences_company_or_title"),
        sa.CheckConstraint("date_precision IN ('year', 'month', 'unknown')", name="ck_experiences_date_precision"),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", name="uq_experiences_claim"),
    )
    op.create_index("ix_experiences_profile_id", "experiences", ["profile_id"])

    op.create_table(
        "educations",
        *_provenance_columns(),
        sa.Column("institution", sa.Text(), nullable=True),
        sa.Column("degree", sa.Text(), nullable=True),
        sa.Column("field_of_study", sa.Text(), nullable=True),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_date_columns(),
        sa.CheckConstraint(
            "institution IS NOT NULL OR degree IS NOT NULL",
            name="ck_educations_institution_or_degree",
        ),
        sa.CheckConstraint("date_precision IN ('year', 'month', 'unknown')", name="ck_educations_date_precision"),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", name="uq_educations_claim"),
    )
    op.create_index("ix_educations_profile_id", "educations", ["profile_id"])

    op.create_table(
        "projects",
        *_provenance_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        *_date_columns(),
        sa.CheckConstraint("date_precision IN ('year', 'month', 'unknown')", name="ck_projects_date_precision"),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", name="uq_projects_claim"),
    )
    op.create_index("ix_projects_profile_id", "projects", ["profile_id"])

    op.create_table(
        "certifications",
        *_provenance_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("issuer", sa.Text(), nullable=True),
        sa.Column("issued_raw", sa.String(length=64), nullable=True),
        sa.Column("issued_year", sa.Integer(), nullable=True),
        sa.Column("issued_month", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", name="uq_certifications_claim"),
    )
    op.create_index("ix_certifications_profile_id", "certifications", ["profile_id"])

    op.create_table(
        "skills",
        *_provenance_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("normalized_name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", name="uq_skills_claim"),
    )
    op.create_index("ix_skills_profile_id", "skills", ["profile_id"])

    op.create_table(
        "links",
        *_provenance_columns(),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim_id"], ["profile_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", name="uq_links_claim"),
    )
    op.create_index("ix_links_profile_id", "links", ["profile_id"])


def downgrade() -> None:
    op.drop_index("ix_links_profile_id", table_name="links")
    op.drop_table("links")
    op.drop_index("ix_skills_profile_id", table_name="skills")
    op.drop_table("skills")
    op.drop_index("ix_certifications_profile_id", table_name="certifications")
    op.drop_table("certifications")
    op.drop_index("ix_projects_profile_id", table_name="projects")
    op.drop_table("projects")
    op.drop_index("ix_educations_profile_id", table_name="educations")
    op.drop_table("educations")
    op.drop_index("ix_experiences_profile_id", table_name="experiences")
    op.drop_table("experiences")
    op.drop_index("ix_profile_field_claims_profile_id", table_name="profile_field_claims")
    op.drop_table("profile_field_claims")
