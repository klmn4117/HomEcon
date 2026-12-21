"""Allow settlement participants to have no share of expenses."""

import sqlalchemy as sa
from alembic import op

revision = "f57d30fd9d61"
down_revision = "c5039c8b3c65"
branch_labels = None
depends_on = None

TABLE = "settlement_members"
WEIGHT_CHECK = "ck_settlement_members_weight_nonnegative"


def recreate_checks(*, allow_zero: bool):
    # Alembic does not copy the original unnamed CHECK constraints on SQLite.
    # Recreate the monetary checks as well so their behavior is unchanged.
    extras = [
        sa.CheckConstraint("typeof(paid_jpy) = 'integer' AND paid_jpy >= 0"),
        sa.CheckConstraint("typeof(owed_jpy) = 'integer' AND owed_jpy >= 0"),
        sa.CheckConstraint("typeof(net_jpy) = 'integer' AND net_jpy = paid_jpy - owed_jpy"),
    ]
    if not allow_zero:
        extras.append(sa.CheckConstraint("weight > 0"))
    with op.batch_alter_table(TABLE, recreate="always", table_args=extras) as batch:
        if allow_zero:
            batch.create_check_constraint(WEIGHT_CHECK, "weight >= 0")
        else:
            batch.drop_constraint(WEIGHT_CHECK, type_="check")


def upgrade():
    recreate_checks(allow_zero=True)


def downgrade():
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM settlement_members WHERE weight = 0 LIMIT 1"
    )).first() is not None:
        raise RuntimeError("Cannot downgrade: zero-weight settlement members exist.")
    recreate_checks(allow_zero=False)
