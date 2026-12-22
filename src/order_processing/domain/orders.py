from enum import StrEnum


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SHIPPED = "SHIPPED"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class InvalidTransition(ValueError):
    """The requested operation conflicts with the persisted order state."""


_NEXT = {
    OrderStatus.PENDING: OrderStatus.PROCESSING,
    OrderStatus.PROCESSING: OrderStatus.SHIPPED,
    OrderStatus.SHIPPED: OrderStatus.DELIVERED,
}


def advance(current: OrderStatus, target: OrderStatus) -> OrderStatus:
    """Return the next fulfillment state. An unchanged result requires no write."""
    if target is OrderStatus.CANCELLED:
        raise InvalidTransition("Use the cancellation operation")
    if current is target or _NEXT.get(current) is target:
        return target
    raise InvalidTransition(f"Cannot advance from {current} to {target}")


def cancel(current: OrderStatus) -> OrderStatus:
    if current in (OrderStatus.PENDING, OrderStatus.CANCELLED):
        return OrderStatus.CANCELLED
    raise InvalidTransition("Only pending orders can be cancelled")
