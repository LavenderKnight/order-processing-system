from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .domain.orders import OrderStatus


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Input):
    product_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    quantity: int = Field(strict=True, ge=1, le=1000)


class CreateOrder(Input):
    items: list[Item] = Field(min_length=1, max_length=100)

    @field_validator("items")
    @classmethod
    def unique(cls, items: list[Item]) -> list[Item]:
        if len({i.product_id for i in items}) != len(items):
            raise ValueError("Duplicate product ID")
        return items


class Change(Input):
    status: OrderStatus


class Line(Item):
    unit_price: Decimal
    line_total: Decimal


class Order(BaseModel):
    id: UUID
    customer_id: str
    status: OrderStatus
    created_at: datetime
    updated_at: datetime
    items: list[Line]
    total_amount: Decimal
    currency: str = "INR"


class Page(BaseModel):
    items: list[Order]
    next_cursor: str | None
    has_next: bool
    limit: int


class Event(BaseModel):
    previous_status: OrderStatus | None
    status: OrderStatus
    actor: str
    source: str
    correlation_id: UUID
    occurred_at: datetime


class ProductView(BaseModel):
    id: str
    name: str
    unit_price: Decimal


class Problem(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.code = code
