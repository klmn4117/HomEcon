"""Add receipt summary categories and store-level learning."""

import sqlalchemy as sa
from alembic import op

revision = "7cf38b05fc02"
down_revision = "ba90563ff16d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("receipts", sa.Column("entry_mode", sa.String(10), nullable=True))
    op.add_column("receipts", sa.Column("summary_label", sa.String(30), nullable=True))
    # SQLite can add a nullable inline foreign key without rebuilding the parent table.
    op.execute(
        "ALTER TABLE receipts ADD COLUMN summary_category_id INTEGER REFERENCES categories (id)"
    )
    op.create_table(
        "store_category_rules",
        sa.Column("store_key", sa.Text(), primary_key=True),
        sa.Column(
            "category_id",
            sa.Integer(),
            sa.ForeignKey("categories.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("length(store_key) > 0"),
    )


def downgrade():
    op.drop_table("store_category_rules")
    for column in ("summary_category_id", "summary_label", "entry_mode"):
        op.execute(f"ALTER TABLE receipts DROP COLUMN {column}")
