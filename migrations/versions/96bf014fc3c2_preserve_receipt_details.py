"""Keep editable detail candidates on receipts confirmed as one total."""

import sqlalchemy as sa
from alembic import op

revision = "96bf014fc3c2"
down_revision = "7cf38b05fc02"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("receipts", sa.Column("detail_candidates", sa.JSON(), nullable=True))
    # Before entry_mode existed, these exact one-line totals were stored as regular items.
    op.execute("""
        UPDATE receipts
        SET entry_mode = 'summary',
            summary_label = (SELECT name FROM receipt_items WHERE receipt_id = receipts.id),
            summary_category_id = (
                SELECT category_id FROM receipt_items WHERE receipt_id = receipts.id
            )
        WHERE status = 'confirmed' AND entry_mode IS NULL
          AND (SELECT count(*) FROM receipt_items WHERE receipt_id = receipts.id) = 1
          AND EXISTS (
            SELECT 1 FROM receipt_items
            WHERE receipt_id = receipts.id AND kind = 'product'
              AND name IN ('外食', 'レシート合計') AND amount_jpy = receipts.total_jpy
          )
    """)


def downgrade():
    op.execute("ALTER TABLE receipts DROP COLUMN detail_candidates")
