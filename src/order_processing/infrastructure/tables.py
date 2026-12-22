import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from .models import Base

metadata = Base.metadata
timestamp = sa.DateTime(timezone=True)
status = sa.Enum(
    "PENDING",
    "PROCESSING",
    "SHIPPED",
    "DELIVERED",
    "CANCELLED",
    native_enum=False,
    create_constraint=True,
    name="order_status",
)

users = sa.Table(
    "accounts",
    metadata,
    sa.Column(
        "id", sa.Uuid, primary_key=True, server_default=sa.func.gen_random_uuid()
    ),
    sa.Column("username", sa.String(64), nullable=False, unique=True),
    sa.Column("password_hash", sa.Text, nullable=False),
    sa.Column("admin", sa.Boolean, nullable=False),
)

orders = sa.Table(
    "orders",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    # Keep the original customer label for v1 receipts, never for authorization.
    sa.Column("customer_id", sa.String(64), nullable=False),
    sa.Column("owner_id", sa.ForeignKey("accounts.id"), nullable=False),
    sa.Column("status", status, nullable=False),
    sa.Column(
        "created_at",
        timestamp,
        nullable=False,
        server_default=sa.func.statement_timestamp(),
    ),
    sa.Column(
        "updated_at",
        timestamp,
        nullable=False,
        server_default=sa.func.statement_timestamp(),
    ),
)
for prefix in [(), ("status",), ("owner_id",), ("owner_id", "status")]:
    sa.Index(
        "_".join(("ix_orders", *prefix, "page")),
        *(orders.c[k] for k in prefix),
        orders.c.created_at,
        orders.c.id,
    )
sa.Index(
    "ix_pending",
    orders.c.created_at,
    orders.c.id,
    postgresql_where=orders.c.status == "PENDING",
)

items = sa.Table(
    "order_items",
    metadata,
    sa.Column("order_id", sa.ForeignKey("orders.id"), primary_key=True),
    sa.Column("product_id", sa.ForeignKey("products.id"), primary_key=True),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
    sa.CheckConstraint("quantity BETWEEN 1 AND 1000", name="ck_quantity"),
    sa.CheckConstraint(
        "unit_price > 0 AND unit_price <> 'NaN'", name="ck_snapshot_price"
    ),
)

history = sa.Table(
    "order_history",
    metadata,
    sa.Column("id", sa.BigInteger, primary_key=True),
    sa.Column("order_id", sa.ForeignKey("orders.id"), nullable=False),
    sa.Column("previous_status", sa.String(10)),
    sa.Column("status", status, nullable=False),
    sa.Column("actor_id", sa.ForeignKey("accounts.id")),
    sa.Column("actor", sa.String(64), nullable=False),
    sa.Column("source", sa.String(16), nullable=False),
    sa.Column("correlation_id", sa.Uuid, nullable=False),
    sa.Column("occurred_at", timestamp, nullable=False),
    sa.UniqueConstraint("order_id", "status", name="uq_order_transition"),
)

replays = sa.Table(
    "idempotency",
    metadata,
    sa.Column("caller", sa.ForeignKey("accounts.id"), primary_key=True),
    sa.Column("operation", sa.String(100), primary_key=True),
    sa.Column("key", sa.String(128), primary_key=True),
    sa.Column("digest", sa.String(64), nullable=False),
    sa.Column("response", JSONB),
    sa.Column("expires_at", timestamp, nullable=False, index=True),
)
