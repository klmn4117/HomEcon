"""Add independent editing drafts for confirmed receipt details."""

import sqlalchemy as sa
from alembic import op

revision = "c5039c8b3c65"
down_revision = "96bf014fc3c2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "receipt_detail_edits",
        sa.Column(
            "receipt_id", sa.Integer(), sa.ForeignKey("receipts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("base_revision", sa.String(64), nullable=False),
        sa.Column("draft", sa.JSON(), nullable=False),
        sa.Column("ocr_status", sa.String(20), nullable=False),
        sa.Column("ocr_job", sa.String(32), nullable=True),
        sa.Column("candidates", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("receipt_detail_edits")
