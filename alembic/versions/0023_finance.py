"""Financial invariants. Stop for reconciliation before changing historical records."""

from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    conn.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
    conn.execute(
        sa.text(
            "LOCK TABLE charges, expenses, payments, payment_allocations IN SHARE ROW EXCLUSIVE MODE"
        )
    )
    if conn.scalar(
        sa.text("""
        SELECT EXISTS (SELECT 1 FROM charges WHERE type IN ('rent','electricity','penalty')
                       GROUP BY lease_id,type,period HAVING count(*) > 1)
    """)
    ):
        raise RuntimeError(
            "Duplicate charges: reconcile lease_id,type,period before 0023"
        )
    if conn.scalar(
        sa.text("""
        SELECT EXISTS (SELECT 1 FROM expenses WHERE mode = 'auto'
                       GROUP BY landlord_id,category,period HAVING count(*) > 1)
    """)
    ):
        raise RuntimeError(
            "Duplicate expenses: reconcile landlord_id,category,period before 0023"
        )
    op.create_index(
        "uq_charge_period",
        "charges",
        ["lease_id", "type", "period"],
        unique=True,
        postgresql_where=sa.text("type IN ('rent','electricity','penalty')"),
    )
    op.create_index(
        "uq_auto_expense_period",
        "expenses",
        ["landlord_id", "category", "period"],
        unique=True,
        postgresql_where=sa.text("mode = 'auto'"),
    )
    op.create_index("ix_charge_period_lease", "charges", ["period", "lease_id"])
    op.create_index("ix_allocation_charge", "payment_allocations", ["charge_id"])
    op.create_index("ix_payment_lease_period", "payments", ["lease_id", "period"])
    op.create_index("ix_lease_premises", "leases", ["premises_id"])
    op.create_check_constraint(
        "ck_charges_money",
        "charges",
        "amount >= 0 AND amount < 'NaN' AND paid_amount >= 0 AND paid_amount < 'NaN'",
    )
    op.create_check_constraint(
        "ck_payments_money", "payments", "amount > 0 AND amount < 'NaN'"
    )
    op.create_check_constraint(
        "ck_payment_allocations_money",
        "payment_allocations",
        "amount > 0 AND amount < 'NaN'",
    )


def downgrade():
    op.drop_index("uq_charge_period", table_name="charges")
    op.drop_index("uq_auto_expense_period", table_name="expenses")
    op.drop_index("ix_charge_period_lease", table_name="charges")
    op.drop_index("ix_allocation_charge", table_name="payment_allocations")
    op.drop_index("ix_payment_lease_period", table_name="payments")
    op.drop_index("ix_lease_premises", table_name="leases")
    op.drop_constraint("ck_charges_money", "charges", type_="check")
    op.drop_constraint("ck_payments_money", "payments", type_="check")
    op.drop_constraint(
        "ck_payment_allocations_money", "payment_allocations", type_="check"
    )
