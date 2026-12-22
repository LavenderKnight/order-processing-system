"""create product catalogue

Revision ID: df71a3828b12
Revises:
Create Date: 2026-12-22 20:14:11.502699

"""

from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "df71a3828b12"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""

    products = op.create_table(
        "products",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.CheckConstraint(
            "unit_price > 0 AND unit_price <> 'NaN'", name="ck_products_price"
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.bulk_insert(
        products,
        [
            {"id": "PROD-001", "name": "USB-C cable", "unit_price": Decimal("499.99")},
            {
                "id": "PROD-002",
                "name": "Wireless mouse",
                "unit_price": Decimal("1299.00"),
            },
            {
                "id": "PROD-003",
                "name": "Laptop stand",
                "unit_price": Decimal("1799.50"),
            },
        ],
    )


def downgrade() -> None:
    """Downgrade schema."""

    op.drop_table("products")
