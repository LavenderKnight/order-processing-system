"""Separate account identity from historical display names."""

from alembic import op

revision = "f213bc8e1790"
down_revision = "eaf517ce39aa"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE accounts ADD COLUMN id uuid NOT NULL DEFAULT gen_random_uuid()"
    )
    op.execute("ALTER TABLE orders ADD COLUMN owner_id uuid")
    op.execute(
        "UPDATE orders o SET owner_id=a.id FROM accounts a WHERE a.username=o.customer_id"
    )
    op.execute("ALTER TABLE idempotency ADD COLUMN caller_id uuid")
    op.execute(
        "UPDATE idempotency i SET caller_id=a.id FROM accounts a WHERE a.username=i.caller"
    )
    op.drop_constraint("orders_customer_id_fkey", "orders")
    op.drop_constraint("idempotency_caller_fkey", "idempotency")
    op.drop_constraint("accounts_pkey", "accounts")
    op.create_primary_key("accounts_pkey", "accounts", ["id"])
    op.create_unique_constraint("accounts_username_key", "accounts", ["username"])
    op.execute("ALTER TABLE orders ALTER COLUMN owner_id SET NOT NULL")
    op.create_foreign_key(
        "orders_owner_id_fkey", "orders", "accounts", ["owner_id"], ["id"]
    )
    op.drop_column("idempotency", "caller")
    op.execute("ALTER TABLE idempotency RENAME COLUMN caller_id TO caller")
    op.create_primary_key(
        "idempotency_pkey", "idempotency", ["caller", "operation", "key"]
    )
    op.create_foreign_key(
        "idempotency_caller_fkey", "idempotency", "accounts", ["caller"], ["id"]
    )
    # Old audit rows cannot always be attributed safely. Keep them untouched.
    op.execute(
        "ALTER TABLE order_history ADD COLUMN actor_id uuid REFERENCES accounts(id)"
    )
    for suffix, fields in [("page", []), ("status_page", ["status"])]:
        op.drop_index("ix_orders_customer_id_" + suffix, table_name="orders")
        op.create_index(
            "ix_orders_owner_id_" + suffix,
            "orders",
            ["owner_id", *fields, "created_at", "id"],
        )


def downgrade() -> None:
    # The legacy application authorizes by username. Never restore a stale name.
    op.execute(
        "UPDATE orders o SET customer_id=a.username FROM accounts a WHERE a.id=o.owner_id"
    )
    op.execute("ALTER TABLE idempotency ADD COLUMN legacy_name varchar(64)")
    op.execute(
        "UPDATE idempotency i SET legacy_name=a.username FROM accounts a WHERE a.id=i.caller"
    )
    op.drop_column("order_history", "actor_id")
    op.drop_column("orders", "owner_id")
    op.drop_column("idempotency", "caller")
    op.drop_column("accounts", "id")
    op.drop_constraint("accounts_username_key", "accounts")
    op.create_primary_key("accounts_pkey", "accounts", ["username"])
    op.execute("ALTER TABLE idempotency RENAME COLUMN legacy_name TO caller")
    op.create_primary_key(
        "idempotency_pkey", "idempotency", ["caller", "operation", "key"]
    )
    op.create_foreign_key(
        "idempotency_caller_fkey", "idempotency", "accounts", ["caller"], ["username"]
    )
    op.create_foreign_key(
        "orders_customer_id_fkey", "orders", "accounts", ["customer_id"], ["username"]
    )
    op.create_index(
        "ix_orders_customer_id_page", "orders", ["customer_id", "created_at", "id"]
    )
    op.create_index(
        "ix_orders_customer_id_status_page",
        "orders",
        ["customer_id", "status", "created_at", "id"],
    )
