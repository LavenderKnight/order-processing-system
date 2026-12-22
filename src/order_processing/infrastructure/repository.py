"""Transaction-scoped queries. Callers own commit and rollback."""

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from ..auth import Actor
from ..domain.orders import OrderStatus
from ..schemas import CreateOrder, Line, Order, Problem
from .models import Product
from .tables import items, orders


def visible(actor: Actor) -> sa.ColumnElement[bool]:
    return sa.true() if actor.admin else orders.c.owner_id == actor.id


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
        .values(
            id=oid,
            customer_id=actor.name,
            owner_id=actor.id,
            status=OrderStatus.PENDING,
        )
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
