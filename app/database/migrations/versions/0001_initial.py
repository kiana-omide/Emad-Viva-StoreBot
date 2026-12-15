"""initial schema

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "administrators",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("telegram_id", sa.BigInteger, nullable=False, unique=True),
        sa.Column("role", sa.String(32), nullable=False, server_default="owner"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
    )
    op.create_table(
        "customers",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("telegram_id", sa.BigInteger, nullable=False, unique=True),
        sa.Column("username", sa.String(64)),
        sa.Column("first_name", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW),
    )
    op.create_table(
        "plans",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("traffic_gb", sa.Float, nullable=False),
        sa.Column("duration_days", sa.Integer, nullable=False),
        sa.Column("price_stars", sa.Integer, nullable=False),
        sa.Column("panel_group_ids", sa.JSON, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW),
    )
    op.create_table(
        "orders",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("public_order_id", sa.String(24), nullable=False, unique=True),
        sa.Column("telegram_user_id", sa.BigInteger, nullable=False),
        sa.Column("plan_id", sa.BigInteger, sa.ForeignKey("plans.id", ondelete="SET NULL")),
        sa.Column("plan_snapshot", sa.JSON, nullable=False),
        sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False, server_default="XTR"),
        sa.Column("invoice_payload", sa.String(64), nullable=False, unique=True),
        sa.Column("telegram_payment_charge_id", sa.String(128), unique=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500)),
        sa.Column("next_retry_at", sa.DateTime(timezone=True)),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("admin_alerted_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_orders_telegram_user_id", "orders", ["telegram_user_id"])
    op.create_index("ix_orders_status_retry", "orders", ["status", "next_retry_at"])
    op.create_index("ix_orders_created_at", "orders", ["created_at"])
    op.create_table(
        "subscriptions",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("order_id", sa.BigInteger, sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("telegram_user_id", sa.BigInteger, nullable=False),
        sa.Column("panel_username", sa.String(128), nullable=False, unique=True),
        sa.Column("panel_user_id", sa.BigInteger),
        sa.Column("subscription_url", sa.Text, nullable=False),
        sa.Column("traffic_limit", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.Column("notified_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_subscriptions_telegram_user_id", "subscriptions", ["telegram_user_id"])
    op.create_table(
        "settings",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(64), nullable=False, unique=True),
        sa.Column("value", sa.Text),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW),
    )
    op.create_table(
        "payment_events",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("telegram_payment_charge_id", sa.String(128), nullable=False),
        sa.Column("order_id", sa.BigInteger, sa.ForeignKey("orders.id", ondelete="SET NULL")),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=NOW),
        sa.UniqueConstraint("telegram_payment_charge_id", "event_type", name="uq_payment_event"),
    )


def downgrade() -> None:
    for t in ("payment_events", "settings", "subscriptions", "orders", "plans", "customers", "administrators"):
        op.drop_table(t)
