"""wallet, referral, membership, trial, top-ups, audit log

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
NOW = sa.func.now()


def upgrade() -> None:
    # Existing customers / orders / plans are only extended, never reset.
    op.add_column("customers", sa.Column("referral_code", sa.String(32)))
    op.add_column("customers", sa.Column("referred_by_user_id", sa.BigInteger))
    op.add_column("customers", sa.Column("referred_at", sa.DateTime(timezone=True)))
    op.add_column("customers", sa.Column("membership_verified", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("customers", sa.Column("membership_verified_at", sa.DateTime(timezone=True)))
    op.add_column("customers", sa.Column("pending_referral_code", sa.String(64)))
    op.add_column("customers", sa.Column("is_banned", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("customers", sa.Column("ban_reason", sa.String(200)))
    op.add_column("customers", sa.Column("trial_used_at", sa.DateTime(timezone=True)))
    op.add_column("customers", sa.Column("wallet_balance", sa.BigInteger, nullable=False, server_default="0"))
    op.add_column("customers", sa.Column("referral_recovery_due", sa.BigInteger, nullable=False, server_default="0"))
    op.create_index("uq_customers_referral_code", "customers", ["referral_code"], unique=True)
    op.create_index("ix_customers_referred_by", "customers", ["referred_by_user_id"])
    op.add_column("plans", sa.Column("price_toman", sa.Integer))
    op.add_column("orders", sa.Column("payment_method", sa.String(16), nullable=False, server_default="stars"))
    op.add_column("orders", sa.Column("eligible_amount_toman", sa.BigInteger))

    op.create_table(
        "wallet_transactions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("telegram_id", sa.BigInteger, nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("balance_after", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("reference", sa.String(64)),
        sa.Column("idempotency_key", sa.String(96), nullable=False, unique=True),
        sa.Column("note", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
    )
    op.create_index("ix_wallet_tx_tg", "wallet_transactions", ["telegram_id"])
    op.create_table(
        "referral_commissions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("referrer_telegram_id", sa.BigInteger, nullable=False),
        sa.Column("referred_telegram_id", sa.BigInteger, nullable=False),
        sa.Column("order_id", sa.BigInteger, sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("purchase_type", sa.String(16), nullable=False, server_default="purchase"),
        sa.Column("eligible_amount_toman", sa.BigInteger),
        sa.Column("commission_percent", sa.Integer),
        sa.Column("commission_amount_toman", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("recovered_toman", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("reversed_toman", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("status", sa.String(24), nullable=False, server_default="PENDING"),
        sa.Column("wallet_transaction_id", sa.BigInteger),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.Column("credited_at", sa.DateTime(timezone=True)),
        sa.Column("reversed_at", sa.DateTime(timezone=True)),
        sa.Column("reversal_reason", sa.String(200)),
        sa.Column("note", sa.String(200)),
    )
    op.create_index("ix_refcomm_referrer", "referral_commissions", ["referrer_telegram_id"])
    op.create_index("ix_refcomm_referred", "referral_commissions", ["referred_telegram_id"])
    op.create_table(
        "topups",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(24), nullable=False, unique=True),
        sa.Column("telegram_user_id", sa.BigInteger, nullable=False),
        sa.Column("amount_toman", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="awaiting_receipt"),
        sa.Column("receipt_file_id", sa.String(256)),
        sa.Column("reviewed_by", sa.BigInteger),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_topups_user", "topups", ["telegram_user_id"])
    op.create_table(
        "audit_logs",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("actor_id", sa.BigInteger, nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("detail", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
    )


def downgrade() -> None:
    for t in ("audit_logs", "topups", "referral_commissions", "wallet_transactions"):
        op.drop_table(t)
    op.drop_index("ix_customers_referred_by", "customers")
    op.drop_index("uq_customers_referral_code", "customers")
    with op.batch_alter_table("orders") as b:
        b.drop_column("eligible_amount_toman"); b.drop_column("payment_method")
    with op.batch_alter_table("plans") as b:
        b.drop_column("price_toman")
    with op.batch_alter_table("customers") as b:
        for c in ("referral_recovery_due", "wallet_balance", "trial_used_at", "ban_reason", "is_banned", "pending_referral_code",
                  "membership_verified_at", "membership_verified", "referred_at", "referred_by_user_id", "referral_code"):
            b.drop_column(c)
