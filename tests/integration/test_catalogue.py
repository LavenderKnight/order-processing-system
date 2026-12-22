import asyncio
import os
from decimal import Decimal

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from order_processing.infrastructure.models import Product


def test_catalogue() -> None:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a migrated test database")
    # Psycopg async connections on Windows require a selector event loop.
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(check_catalogue(url))


async def check_catalogue(url: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            price = await conn.scalar(
                select(Product.unit_price).where(
                    Product.id == "PROD-001", Product.active
                )
            )
            assert price == Decimal("499.99")
            for invalid in ("0", "-0.01", "NaN"):
                with pytest.raises(IntegrityError) as error:
                    async with conn.begin_nested():
                        await conn.execute(
                            insert(Product).values(
                                id="TEST-INVALID",
                                name="Invalid",
                                unit_price=Decimal(invalid),
                            )
                        )
                assert "ck_products_price" in str(error.value)
    finally:
        await engine.dispose()
