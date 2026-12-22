"""Compose-only provisioning for a dedicated demo database, after migrations."""

import asyncio
import os

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from .auth import seed


def grant_runtime_access() -> None:
    url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql")
    password = os.environ["RUNTIME_PASSWORD"]
    if len(password) < 24:
        raise ValueError("Set a strong runtime password")
    with psycopg.connect(url.render_as_string(hide_password=False)) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname='orders_app'"
        ).fetchone()
        if not exists:
            conn.execute("CREATE ROLE orders_app LOGIN")
        conn.execute(
            sql.SQL("ALTER ROLE orders_app PASSWORD {}").format(sql.Literal(password))
        )
        conn.execute("GRANT USAGE ON SCHEMA public TO orders_app")
        conn.execute("GRANT SELECT ON accounts,products TO orders_app")
        conn.execute(
            "GRANT SELECT,INSERT ON orders,order_items,order_history TO orders_app"
        )
        conn.execute("GRANT UPDATE (status,updated_at) ON orders TO orders_app")
        conn.execute("GRANT USAGE ON SEQUENCE order_history_id_seq TO orders_app")
        conn.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON idempotency TO orders_app")


if __name__ == "__main__":
    grant_runtime_access()
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(seed())
