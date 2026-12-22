import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from order_processing.auth import hasher
from order_processing.config import Settings
from order_processing.main import create_app
from order_processing.worker import sweep

BASE = "/api/v1/orders"
BODY = {
    "items": [
        {"product_id": "PROD-001", "quantity": 2},
        {"product_id": "PROD-002", "quantity": 1},
    ]
}


def test_order_workflow() -> None:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to an isolated migrated PostgreSQL database")
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(workflow(url))


async def workflow(url: str) -> None:
    app = create_app(Settings(url, "x" * 40))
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

            def headers(auth: dict[str, str], key: str) -> dict[str, str]:
                return {**auth, "Idempotency-Key": key}

            assert (
                await client.post(BASE, headers=alice, json=BODY)
            ).status_code == 400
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

            async def create(key: str) -> httpx.Response:
                response = await client.post(
                    BASE, json=BODY, headers=headers(alice, key)
                )
                assert response.status_code == 201, response.text
                return response

            copies = await asyncio.gather(*(create("create") for _ in range(6)))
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
            second = (await create("second")).headers["Location"]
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
            assert (
                await client.get(BASE, params={"cursor": cursor}, headers=alice)
            ).json()["items"] == [(await client.get(path, headers=alice)).json()]
            for params, who in [
                ({"cursor": cursor}, bob),
                ({"cursor": cursor, "status": "PENDING"}, alice),
                ({"cursor": "invalid"}, alice),
            ]:
                assert (
                    await client.get(BASE, params=params, headers=who)
                ).status_code == 400
            pending = [(await create(str(i))).headers["Location"] for i in range(5)]
            await sweep(db, 2, datetime.now(UTC) - timedelta(days=1))
            assert (
                len(
                    (await client.get(BASE + "?status=PENDING", headers=alice)).json()[
                        "items"
                    ]
                )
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
            with pytest.raises(DBAPIError, match="append-only"):
                async with db.begin() as conn:
                    await conn.execute(text("DELETE FROM order_history WHERE false"))
