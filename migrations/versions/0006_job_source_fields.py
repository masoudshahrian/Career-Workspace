"""Add source metadata to job descriptions for selected web listings.

Revision ID: 0006_job_source_fields
Revises: 0005_phase4_applications
Create Date: 2026-12-27
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0006_job_source_fields"
down_revision = "0005_phase4_applications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job_descriptions", sa.Column("location", sa.String(length=200), nullable=True))
    op.add_column("job_descriptions", sa.Column("source", sa.String(length=64), nullable=True))
    op.add_column("job_descriptions", sa.Column("source_url", sa.String(length=2048), nullable=True))


def downgrade() -> None:
    op.drop_column("job_descriptions", "source_url")
    op.drop_column("job_descriptions", "source")
    op.drop_column("job_descriptions", "location")
