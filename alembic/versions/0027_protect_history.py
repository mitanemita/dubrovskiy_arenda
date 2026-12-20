"""Block cascades into posted transactions, readings, allocations and audit."""

from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = depends_on = None

REFERENCES = (
    ("charges", "lease_id", "leases"),
    ("payments", "lease_id", "leases"),
    ("payment_allocations", "charge_id", "charges"),
    ("payment_allocations", "payment_id", "payments"),
    ("meter_readings", "meter_id", "meters"),
    ("adjustments", "landlord_id", "landlords"),
    ("expenses", "landlord_id", "landlords"),
    ("finance_submissions", "landlord_id", "landlords"),
    ("standalone_receipts", "landlord_id", "landlords"),
)


def replace_constraints(policy):
    op.execute("SET LOCAL lock_timeout = '5s'")
    inspector = sa.inspect(op.get_bind())
    for table, column, target in REFERENCES:
        (name,) = (
            fk["name"] for fk in inspector.get_foreign_keys(table)
            if fk["constrained_columns"] == [column] and fk["referred_table"] == target
            and fk["referred_columns"] == ["id"]
        )
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, target, [column], ["id"], ondelete=policy)


def upgrade():
    replace_constraints("RESTRICT")


def downgrade():
    replace_constraints("CASCADE")
