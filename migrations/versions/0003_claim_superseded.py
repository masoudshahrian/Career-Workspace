"""Allow the superseded review status for replaced scalar claims.

Revision ID: 0003_claim_superseded
Revises: 0002_phase3_review
Create Date: 2026-12-25
"""
from __future__ import annotations

from alembic import op

revision = "0003_claim_superseded"
down_revision = "0002_phase3_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_profile_claims_review_status", "profile_claims", type_="check")
    op.create_check_constraint(
        "ck_profile_claims_review_status",
        "profile_claims",
        "review_status IN ('pending', 'accepted', 'edited', 'rejected', 'superseded')",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE profile_claims SET review_status = 'rejected' "
        "WHERE review_status = 'superseded'"
    )
    op.drop_constraint("ck_profile_claims_review_status", "profile_claims", type_="check")
    op.create_check_constraint(
        "ck_profile_claims_review_status",
        "profile_claims",
        "review_status IN ('pending', 'accepted', 'edited', 'rejected')",
    )
