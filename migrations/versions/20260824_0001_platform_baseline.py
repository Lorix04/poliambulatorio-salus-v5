"""Establish the empty V2 platform baseline.

Revision ID: 20260824_0001
Revises: None
Create Date: 2026-08-24

The platform phase intentionally owns no domain tables. Alembic's version
table is sufficient to make schema readiness explicit and testable.
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

revision: str = "20260824_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
