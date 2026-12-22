import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from order_processing.auth import hasher
from order_processing.config import Settings
from order_processing.main import create_app
from order_processing.worker import sweep

TEST_SECRET = "x" * 40
BASE = "/api/v1/orders"
BODY = {
    "items": [
        {"product_id": "PROD-001", "quantity": 2},
        {"product_id": "PROD-002", "quantity": 1},
    ]
}


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> tuple[str, dict[str, object]]:
    return ("asyncio", {"loop_factory": asyncio.SelectorEventLoop})


@dataclass
class Session:
    client: httpx.AsyncClient
    db: AsyncEngine
    alice: dict[str, str]
    bob: dict[str, str]
    admin: dict[str, str]
    owner: str

    async def create(self, key: str) -> httpx.Response:
        r = await self.client.post(BASE, json=BODY, headers=headers(self.alice, key))
        assert r.status_code == 201, r.text
        return r


def headers(auth: dict[str, str], key: str) -> dict[str, str]:
    return {**auth, "Idempotency-Key": key}


@pytest.fixture
async def api() -> AsyncIterator[Session]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to an isolated migrated PostgreSQL database")
    app = create_app(Settings(url, TEST_SECRET))
    db = app.state.db
    password = uuid4().hex
    names = [uuid4().hex for _ in range(3)]
    async with app.router.lifespan_context(app):
        async with db.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO accounts(username,password_hash,admin) VALUES(:n,:p,:a)"
                ),
                [
                    {"n": n, "p": hasher.hash(password), "a": i == 2}
                    for i, n in enumerate(names)
                ],
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.get("/health/ready")).status_code == 200
            assert (await client.get(BASE)).status_code == 401

            async def credentials(name: str) -> dict[str, str]:
                r = await client.post(
                    "/api/v1/token", data={"username": name, "password": password}
                )
                assert r.status_code == 200, r.text
                return {"Authorization": "Bearer " + r.json()["access_token"]}

            alice, bob, admin = [await credentials(name) for name in names]

            yield Session(client, db, alice, bob, admin, names[0])


async def test_creation(api: Session) -> None:
    client = api.client
    alice = api.alice
    bob = api.bob
    assert (await client.post(BASE, headers=alice, json=BODY)).status_code == 400
    for bad in (
        [],
        BODY["items"] * 2,
        [{"product_id": "X", "quantity": True}],
        [{"product_id": "X", "quantity": 0}],
        [{"product_id": "PROD-001", "quantity": 1, "unit_price": "1"}],
        [{"product_id": "UNKNOWN", "quantity": 1}],
    ):
        assert (
            await client.post(
                BASE, headers=headers(alice, "create"), json={"items": bad}
            )
        ).status_code == 422

    copies = await asyncio.gather(*(api.create("create") for _ in range(6)))
    assert sum("Idempotency-Replayed" in r.headers for r in copies) == 5
    assert all(r.json() == copies[0].json() for r in copies)
    order = copies[0].json()
    assert order["total_amount"] == "2298.98"
    path = BASE + "/" + order["id"]
    assert (await client.get(path, headers=bob)).status_code == 404
    assert (await client.get(path + "/history", headers=bob)).status_code == 404
    assert (
        await client.post(path + "/cancel", headers=headers(bob, "cancel"))
    ).status_code == 404
    assert (
        await client.post(
            BASE,
            json={"items": BODY["items"][:1]},
            headers=headers(alice, "create"),
        )
    ).status_code == 409

    other = await client.post(BASE, json=BODY, headers=headers(bob, "create"))
    assert other.status_code == 201 and other.json()["id"] != order["id"]
    assert len((await client.get(BASE, headers=alice)).json()["items"]) == 1


async def test_retention(api: Session) -> None:
    db = api.db
    first = await api.create("expired")
    async with db.begin() as conn:
        await conn.execute(
            text(
                "UPDATE idempotency SET expires_at=now()-interval '1 day' WHERE caller=(SELECT id FROM accounts WHERE username=:n)"
            ),
            {"n": api.owner},
        )
    assert (await api.create("expired")).json()["id"] != first.json()["id"]


async def test_scheduler(api: Session) -> None:
    db = api.db
    client = api.client
    alice = api.alice
    pending = [(await api.create(str(i))).headers["Location"] for i in range(5)]
    await sweep(db, 2, datetime.now(UTC) - timedelta(days=1))
    assert (
        len((await client.get(BASE + "?status=PENDING", headers=alice)).json()["items"])
        == 5
    )
    race, _, _ = await asyncio.gather(
        client.post(pending[0] + "/cancel", headers=headers(alice, "race")),
        sweep(db, 2),
        sweep(db, 2),
    )
    assert race.status_code in (200, 409)
    await sweep(db, 2)
    for i, url_path in enumerate(pending):
        audit = (await client.get(url_path + "/history", headers=alice)).json()
        assert len(audit) == 2
        if i == 0 and race.status_code == 200:
            assert audit[-1]["status"] == "CANCELLED"
        else:
            assert (
                audit[-1]["status"] == "PROCESSING"
                and audit[-1]["source"] == "SCHEDULER"
            )


async def test_pagination(api: Session) -> None:
    client = api.client
    alice = api.alice
    bob = api.bob
    path = (await api.create("initial")).headers["Location"]
    second = (await api.create("second")).headers["Location"]
    cancelled = await asyncio.gather(
        *(
            client.post(second + "/cancel", headers=headers(alice, k))
            for k in ["x", "y"]
        )
    )
    assert cancelled[0].json() == cancelled[1].json()
    assert cancelled[0].json()["status"] == "CANCELLED"
    page = (await client.get(BASE + "?limit=1", headers=alice)).json()
    cursor = page["next_cursor"]
    assert cursor
    assert (await client.get(BASE, params={"cursor": cursor}, headers=alice)).json()[
        "items"
    ] == [(await client.get(path, headers=alice)).json()]
    for params, who in [
        ({"cursor": cursor}, bob),
        ({"cursor": cursor, "status": "PENDING"}, alice),
        ({"cursor": "invalid"}, alice),
    ]:
        assert (await client.get(BASE, params=params, headers=who)).status_code == 400


async def test_lifecycle(api: Session) -> None:
    client = api.client
    alice = api.alice
    admin = api.admin
    db = api.db
    path = (await api.create("initial")).headers["Location"]

    async def update(
        status: str, key: str, auth: dict[str, str] | None = None
    ) -> httpx.Response:
        return await client.patch(
            path + "/status",
            headers=headers(auth or admin, key),
            json={"status": status},
        )

    assert (await update("PROCESSING", "a", alice)).status_code == 403
    assert (await update("SHIPPED", "a")).status_code == 409
    processing = await update("PROCESSING", "a")
    assert processing.status_code == 200, processing.text
    assert (await update("PROCESSING", "repeat")).json() == processing.json()
    assert (await update("SHIPPED", "b")).status_code == 200
    assert (await update("PROCESSING", "a")).json() == processing.json()
    assert (await update("DELIVERED", "c")).status_code == 200
    assert (
        await client.post(path + "/cancel", headers=headers(alice, "late"))
    ).status_code == 409
    events = (await client.get(path + "/history", headers=admin)).json()
    assert [e["status"] for e in events] == [
        "PENDING",
        "PROCESSING",
        "SHIPPED",
        "DELIVERED",
    ]
    assert events[1]["correlation_id"] == processing.headers["X-Correlation-ID"]
    with pytest.raises(DBAPIError, match="append-only"):
        async with db.begin() as conn:
            await conn.execute(text("DELETE FROM order_history WHERE false"))


async def test_price_snapshot_and_inactive_product(api: Session) -> None:
    sku = uuid4().hex
    async with api.db.begin() as conn:
        await conn.execute(
            text("INSERT INTO products(id,name,unit_price) VALUES(:sku,'Test',3.14)"),
            {"sku": sku},
        )
    body = {"items": [{"product_id": sku, "quantity": 2}]}
    order = await api.client.post(
        BASE, json=body, headers=headers(api.alice, "snapshot")
    )
    async with api.db.begin() as conn:
        await conn.execute(
            text("UPDATE products SET unit_price=42,active=false WHERE id=:sku"),
            {"sku": sku},
        )
    result = await api.client.get(order.headers["Location"], headers=api.alice)
    assert result.json()["total_amount"] == "6.28"
    invalid = await api.client.post(
        BASE, json=body, headers=headers(api.alice, "inactive")
    )
    assert invalid.status_code == 422


async def test_api_contract(api: Session) -> None:
    document = (await api.client.get("/openapi.json")).json()
    for suffix, method in [
        ("", "post"),
        ("/{oid}/cancel", "post"),
        ("/{oid}/status", "patch"),
    ]:
        params = document["paths"][BASE + suffix][method]["parameters"]
        assert any(p["name"] == "Idempotency-Key" and p["required"] for p in params)
    assert (
        await api.client.get(BASE, headers={"Authorization": "Bearer invalid"})
    ).status_code == 401
    assert (
        await api.client.get(BASE + "?limit=101", headers=api.admin)
    ).status_code == 422
    assert (
        await api.client.get(BASE + "?status=UNKNOWN", headers=api.admin)
    ).status_code == 422
    assert (
        await api.client.get(BASE + "/" + str(uuid4()), headers=api.admin)
    ).status_code == 404
    assert (
        await api.client.post(BASE, headers=headers(api.alice, "bad key"), json=BODY)
    ).status_code == 400


async def test_locked_row_recovers_on_next_sweep(api: Session) -> None:
    order = (await api.create("lock")).json()
    async with api.db.begin() as conn:
        await conn.execute(
            text("SELECT id FROM orders WHERE id=:id FOR UPDATE"), {"id": order["id"]}
        )
        await asyncio.wait_for(sweep(api.db, 2), timeout=5)
        assert (
            await api.client.get(BASE + "/" + order["id"], headers=api.alice)
        ).json()["status"] == "PENDING"
    await sweep(api.db, 2)
    assert (await api.client.get(BASE + "/" + order["id"], headers=api.alice)).json()[
        "status"
    ] == "PROCESSING"


async def test_rename_and_username_reuse(api: Session) -> None:
    older = await api.create("older")
    receipt = await api.create("same-key")
    page = (await api.client.get(BASE, params={"limit": 1}, headers=api.alice)).json()
    assert page["items"] == [receipt.json()]
    cursor = page["next_cursor"]
    assert cursor
    path = receipt.headers["Location"]
    renamed = uuid4().hex
    password = uuid4().hex
    async with api.db.begin() as conn:
        owner = await conn.scalar(
            text("UPDATE accounts SET username=:new WHERE username=:old RETURNING id"),
            {"new": renamed, "old": api.owner},
        )
        await conn.execute(
            text(
                "INSERT INTO accounts(username,password_hash,admin) VALUES(:old,:password,false)"
            ),
            {"old": api.owner, "password": hasher.hash(password)},
        )
        assert (
            await conn.scalar(
                text("SELECT actor_id FROM order_history WHERE order_id=:oid"),
                {"oid": receipt.json()["id"]},
            )
            == owner
        )
    assert (await api.client.get(path, headers=api.alice)).json() == receipt.json()
    replay = await api.create("same-key")
    assert replay.json() == receipt.json()
    assert replay.headers["Idempotency-Replayed"] == "true"
    after = (
        await api.client.get(BASE, params={"cursor": cursor}, headers=api.alice)
    ).json()
    assert after["items"] == [older.json()]
    login = await api.client.post(
        "/api/v1/token", data={"username": api.owner, "password": password}
    )
    replacement = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert (await api.client.get(path, headers=replacement)).status_code == 404
    assert (await api.client.get(BASE, headers=replacement)).json()["items"] == []
    created = await api.client.post(
        BASE, json=BODY, headers=headers(replacement, "same-key")
    )
    assert created.status_code == 201 and created.json()["id"] != receipt.json()["id"]

    assert (
        await api.client.get(BASE, params={"cursor": cursor}, headers=replacement)
    ).status_code == 400
    assert (
        await api.client.get(path + "/history", headers=replacement)
    ).status_code == 404
    assert (
        await api.client.post(path + "/cancel", headers=headers(replacement, "cancel"))
    ).status_code == 404
    assert (
        await api.client.post(path + "/cancel", headers=headers(api.alice, "cancel"))
    ).status_code == 200
    async with api.db.connect() as conn:
        audit = (
            await conn.execute(
                text(
                    "SELECT actor, actor_id FROM order_history WHERE order_id=:oid ORDER BY id"
                ),
                {"oid": receipt.json()["id"]},
            )
        ).all()
        assert [(row.actor, row.actor_id) for row in audit] == [
            (api.owner, owner),
            (renamed, owner),
        ]
    await sweep(api.db, 2)
    async with api.db.connect() as conn:
        event = (
            await conn.execute(
                text(
                    "SELECT source,actor_id FROM order_history WHERE order_id=:oid AND status='PROCESSING'"
                ),
                {"oid": created.json()["id"]},
            )
        ).one()
        assert event == ("SCHEDULER", None)


async def test_legacy_identity_formats_are_rejected(api: Session) -> None:
    # Even an old username that parses as a UUID must not be treated as an account ID.
    secret = TEST_SECRET
    current = api.alice["Authorization"].split()[1]
    claims = jwt.decode(current, secret, algorithms=["HS256"], audience="orders")
    claims.pop("identity_version")
    old = jwt.encode(claims, secret, algorithm="HS256")
    assert (
        await api.client.get(BASE, headers={"Authorization": "Bearer " + old})
    ).status_code == 401
    await api.create("first")
    await api.create("second")
    token = (await api.client.get(BASE, headers=api.alice, params={"limit": 1})).json()[
        "next_cursor"
    ]
    page = jwt.decode(token, secret, algorithms=["HS256"], audience="page")
    page.pop("identity_version")
    old_cursor = jwt.encode(page, secret, algorithm="HS256")
    assert (
        await api.client.get(BASE, headers=api.alice, params={"cursor": old_cursor})
    ).status_code == 400
