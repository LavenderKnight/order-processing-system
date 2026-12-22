import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from .auth import Actor, decode_cursor, encode_cursor
from .config import Settings
from .domain.orders import OrderStatus, advance, cancel
from .infrastructure.models import Product
from .infrastructure.tables import history, items, orders, replays
from .schemas import Change, CreateOrder, Event, Line, Order, Page, Problem


def visible(actor: Actor) -> sa.ColumnElement[bool]:
    return sa.true() if actor.admin else orders.c.customer_id == actor.name


async def find(
    conn: AsyncConnection, actor: Actor, oid: UUID, *, lock: bool = False
) -> sa.RowMapping:
    query = sa.select(orders).where(orders.c.id == oid, visible(actor))
    if lock:
        query = query.with_for_update()
    row = (await conn.execute(query)).mappings().one_or_none()
    if row is None:
        raise Problem(404, "NOT_FOUND", "Order not found")
    return row


async def hydrate(conn: AsyncConnection, rows: Sequence[sa.RowMapping]) -> list[Order]:
    if not rows:
        return []
    lines: dict[UUID, list[Line]] = defaultdict(list)
    query = (
        sa.select(items)
        .where(items.c.order_id.in_([r["id"] for r in rows]))
        .order_by(items.c.product_id)
    )
    for item in await conn.execute(query):
        lines[item.order_id].append(
            Line(
                product_id=item.product_id,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.unit_price * item.quantity,
            )
        )
    return [
        Order.model_validate(
            {
                **row,
                "items": lines[row["id"]],
                "total_amount": sum(
                    (line.line_total for line in lines[row["id"]]), Decimal(0)
                ),
            }
        )
        for row in rows
    ]


async def create(
    conn: AsyncConnection, actor: Actor, body: CreateOrder
) -> sa.RowMapping:
    products = await conn.execute(
        sa.select(Product.id, Product.unit_price).where(
            Product.active, Product.id.in_([i.product_id for i in body.items])
        )
    )
    prices = {p.id: p.unit_price for p in products}
    if len(prices) != len(body.items):
        raise Problem(422, "INVALID_PRODUCT", "Unknown or inactive product")
    oid = uuid4()
    query = (
        orders.insert()
        .values(id=oid, customer_id=actor.name, status=OrderStatus.PENDING)
        .returning(*orders.c)
    )
    row = (await conn.execute(query)).mappings().one()
    await conn.execute(
        items.insert(),
        [
            dict(order_id=oid, unit_price=prices[i.product_id], **i.model_dump())
            for i in body.items
        ],
    )
    return row


async def apply(
    conn: AsyncConnection,
    actor: Actor,
    oid: UUID | None,
    command: CreateOrder | Change | None,
    correlation: UUID,
) -> tuple[Order, bool]:
    previous = None
    if isinstance(command, CreateOrder):
        row = await create(conn, actor, command)
    else:
        if oid is None:
            raise ValueError("Order ID required")
        row = await find(conn, actor, oid, lock=True)
        previous = OrderStatus(row["status"])
        target = (
            cancel(previous) if command is None else advance(previous, command.status)
        )
        if previous == target:
            return (await hydrate(conn, [row]))[0], False
        update = (
            orders.update()
            .where(orders.c.id == oid, orders.c.status == previous)
            .values(status=target, updated_at=sa.func.statement_timestamp())
            .returning(*orders.c)
        )
        row = (await conn.execute(update)).mappings().one()
    await conn.execute(
        history.insert().values(
            order_id=row["id"],
            previous_status=previous,
            status=row["status"],
            actor=actor.name,
            source="API",
            correlation_id=correlation,
            occurred_at=row["updated_at"],
        )
    )
    return (await hydrate(conn, [row]))[0], True


class OrderService:
    def __init__(self, db: AsyncEngine, settings: Settings):
        self.db = db
        self.settings = settings

    async def mutate(
        self,
        actor: Actor,
        key: str,
        correlation: UUID,
        command: CreateOrder | Change | None,
        oid: UUID | None = None,
    ) -> tuple[Order, bool, bool]:
        """Return representation, replay flag and whether a new history entry was written."""
        if isinstance(command, Change) and not actor.admin:
            raise Problem(403, "FORBIDDEN", "Administrator required")
        operation = (
            "create"
            if oid is None
            else f"{oid}/{'cancel' if command is None else 'status'}"
        )
        payload = command.model_dump(mode="json") if command else {}
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()
        ).hexdigest()
        identity = {"caller": actor.name, "operation": operation, "key": key}
        expires = sa.func.now() + timedelta(hours=self.settings.retention)
        async with self.db.begin() as conn:
            # A competing insert waits for the first transaction, including its response.
            claim = insert(replays).values(
                **identity, digest=digest, expires_at=expires
            )
            statement = claim.on_conflict_do_update(
                index_elements=list(replays.primary_key.columns),
                set_={"digest": digest, "expires_at": expires, "response": sa.null()},
                where=replays.c.expires_at <= sa.func.now(),
            ).returning(replays.c.key)
            if await conn.scalar(statement) is None:
                saved = (
                    await conn.execute(sa.select(replays).filter_by(**identity))
                ).one()
                if saved.digest != digest:
                    raise Problem(
                        409,
                        "KEY_REUSED",
                        "Idempotency key used with a different payload",
                    )
                return Order.model_validate(saved.response), True, False
            result, changed = await apply(conn, actor, oid, command, correlation)
            await conn.execute(
                replays.update()
                .filter_by(**identity)
                .values(response=result.model_dump(mode="json"))
            )
            return result, False, changed

    async def get(self, actor: Actor, oid: UUID) -> Order:
        async with self.db.connect() as conn:
            return (await hydrate(conn, [await find(conn, actor, oid)]))[0]

    async def events(self, actor: Actor, oid: UUID) -> list[Event]:
        async with self.db.connect() as conn:
            await find(conn, actor, oid)
            result = await conn.execute(
                sa.select(history)
                .where(history.c.order_id == oid)
                .order_by(history.c.id)
            )
            return [Event.model_validate(row) for row in result.mappings()]

    async def page(
        self, actor: Actor, status: OrderStatus | None, limit: int, cursor: str | None
    ) -> Page:
        scope = f"{actor.scope}:{status}"
        query = sa.select(orders).where(visible(actor))
        if status:
            query = query.where(orders.c.status == status)
        if cursor is not None:
            position = decode_cursor(self.settings.secret, scope, cursor)
            query = query.where(sa.tuple_(orders.c.created_at, orders.c.id) < position)
        query = query.order_by(orders.c.created_at.desc(), orders.c.id.desc()).limit(
            limit + 1
        )
        async with self.db.connect() as conn:
            rows = (await conn.execute(query)).mappings().all()
            page = await hydrate(conn, rows[:limit])
        more = len(rows) > limit
        token = (
            encode_cursor(self.settings.secret, scope, page[-1].created_at, page[-1].id)
            if more
            else None
        )
        return Page(items=page, limit=limit, has_next=more, next_cursor=token)
