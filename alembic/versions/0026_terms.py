"""Observed financial terms, durable bank references and expiry indexes."""

from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "finance_submissions",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.add_column("finance_submissions", sa.Column("external_digest", sa.String(64)))
    op.create_unique_constraint(
        "uq_external_ref", "finance_submissions", ["landlord_id", "external_digest"]
    )
    for table, field in (
        ("finance_submissions", "created_at"),
        ("web_sessions", "expires_at"),
        ("web_access_keys", "expires_at"),
    ):
        op.create_index(f"ix_{table}_{field}", table, [field])
    for table, sign in (("expenses", ">="), ("standalone_receipts", ">")):
        op.create_check_constraint(
            f"ck_{table}_money", table, f"amount {sign} 0 AND amount < 'NaN'"
        )
    op.create_table(
        "financial_terms",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "landlord_id", sa.Integer(), sa.ForeignKey("landlords.id"), nullable=False
        ),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("effective", sa.Date(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_term_lookup", "financial_terms", ["landlord_id", "key", "effective", "id"]
    )
    from app.config import get_settings

    # Only snapshot what is known now. Never infer a price for an earlier month.
    op.get_bind().execute(
        sa.text("""
        INSERT INTO financial_terms (landlord_id, key, value, effective)
        SELECT landlord_id, key, value, date_trunc('month', timezone(:tz, now())) FROM (
            SELECT landlord_id, key, value FROM settings
            UNION ALL SELECT t.landlord_id, 'rent/' || l.id, l.rent_amount::text
                FROM leases l JOIN tenants t ON t.id=l.tenant_id
            UNION ALL SELECT t.landlord_id, 'day/' || l.id, l.payment_day::text
                FROM leases l JOIN tenants t ON t.id=l.tenant_id
            UNION ALL SELECT p.landlord_id, 'meter/' || m.id, coalesce(m.coefficient::text, 'default')
                FROM meters m JOIN premises p ON p.id=m.premises_id
        ) snapshot
    """),
        {"tz": get_settings().timezone},
    )


def downgrade():
    # Version and reference history cannot be reconstructed from the previous schema.
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM financial_terms) OR EXISTS(SELECT FROM finance_submissions WHERE external_digest IS NOT NULL)"
        )
    ):
        raise RuntimeError(
            "Preserve financial history; use a verified backup for rollback"
        )
    op.drop_table("financial_terms")
    for table in ("expenses", "standalone_receipts"):
        op.drop_constraint(f"ck_{table}_money", table, type_="check")
    for table, field in (
        ("finance_submissions", "created_at"),
        ("web_sessions", "expires_at"),
        ("web_access_keys", "expires_at"),
    ):
        op.drop_index(f"ix_{table}_{field}", table_name=table)
    op.drop_constraint("uq_external_ref", "finance_submissions", type_="unique")
    op.drop_column("finance_submissions", "external_digest")
    op.drop_column("finance_submissions", "created_at")
