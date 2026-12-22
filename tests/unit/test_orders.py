import pytest

from order_processing.domain.orders import (
    InvalidTransition,
    OrderStatus,
    advance,
    cancel,
)


@pytest.mark.parametrize("current", list(OrderStatus))
@pytest.mark.parametrize("target", list(OrderStatus))
def test_fulfillment_matrix(current: OrderStatus, target: OrderStatus) -> None:
    lifecycle = [
        OrderStatus.PENDING,
        OrderStatus.PROCESSING,
        OrderStatus.SHIPPED,
        OrderStatus.DELIVERED,
    ]
    if (
        current in lifecycle
        and target in lifecycle
        and lifecycle.index(target) - lifecycle.index(current) in (0, 1)
    ):
        assert advance(current, target) is target
    else:
        with pytest.raises(InvalidTransition):
            advance(current, target)


@pytest.mark.parametrize("current", list(OrderStatus))
def test_cancellation(current: OrderStatus) -> None:
    if current in (OrderStatus.PENDING, OrderStatus.CANCELLED):
        assert cancel(current) is OrderStatus.CANCELLED
    else:
        with pytest.raises(InvalidTransition):
            cancel(current)
