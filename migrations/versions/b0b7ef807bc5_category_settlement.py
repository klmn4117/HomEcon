"""Allow categories to be left out of shared settlement."""

import sqlalchemy as sa
from alembic import op

revision = "b0b7ef807bc5"
down_revision = "f57d30fd9d61"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "categories",
        sa.Column("include_in_settlement", sa.Boolean(), server_default="1", nullable=False),
    )


def downgrade():
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM categories WHERE include_in_settlement = 0 LIMIT 1"))
        .first()
        is not None
    ):
        raise RuntimeError("Cannot downgrade: categories are excluded from settlement.")
    op.drop_column("categories", "include_in_settlement")
