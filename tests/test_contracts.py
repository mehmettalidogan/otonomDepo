"""Sözleşme iskeletinin kurulabildiğini doğrular. İş kuralı testi değildir."""

from collections.abc import Sequence
from datetime import datetime, timezone
import unittest

from otonom_depo import (
    Address,
    HandlingProfile,
    IInventoryService,
    IOrder,
    IShippingProvider,
    IStockObserver,
    InvalidOrderTransitionError,
    OrderLine,
    OrderStatus,
    OutOfStockException,
    ShelfStock,
    Shipment,
    StockAlert,
)


def _line() -> OrderLine:
    return OrderLine("SKU-1", 2, 0.4, 0.01, HandlingProfile.FRAGILE)


class TestAbstractContracts(unittest.TestCase):
    def test_interfaces_cannot_be_instantiated(self) -> None:
        for cls in (IOrder, IInventoryService, IShippingProvider, IStockObserver):
            with self.subTest(cls=cls.__name__):
                with self.assertRaises(TypeError):
                    cls()


class TestValueObjects(unittest.TestCase):
    def test_order_line_rejects_bad_quantity(self) -> None:
        with self.assertRaises(ValueError):
            OrderLine("SKU-1", 0, 0.4, 0.01, HandlingProfile.STANDARD)

    def test_order_line_rejects_negative_weight(self) -> None:
        with self.assertRaises(ValueError):
            OrderLine("SKU-1", 1, -0.1, 0.01, HandlingProfile.STANDARD)

    def test_shelf_stock_requires_timezone(self) -> None:
        with self.assertRaises(ValueError):
            ShelfStock("SKU-1", "R1", 1, datetime(2026, 1, 1), "A", 1)

    def test_out_of_stock_keeps_amounts(self) -> None:
        error = OutOfStockException("SKU-1", requested=5, available=2)
        self.assertEqual(error.sku, "SKU-1")
        self.assertEqual(error.requested, 5)
        self.assertEqual(error.available, 2)

    def test_transition_error_keeps_states(self) -> None:
        error = InvalidOrderTransitionError("ORD-1", OrderStatus.SHIPPED, OrderStatus.CANCELLED)
        self.assertEqual(error.current, OrderStatus.SHIPPED)
        self.assertEqual(error.target, OrderStatus.CANCELLED)


class _FakeOrder(IOrder):
    def __init__(self) -> None:
        self._status = OrderStatus.PENDING

    @property
    def order_id(self) -> str:
        return "ORD-1"

    @property
    def status(self) -> OrderStatus:
        return self._status

    @property
    def lines(self) -> Sequence[OrderLine]:
        return (_line(),)

    @property
    def destination(self) -> Address:
        return Address("Ankara", "Çankaya", "Örnek Mah. No:1")

    def request_transition(self, target: OrderStatus) -> None:
        if self._status is OrderStatus.SHIPPED:
            raise InvalidOrderTransitionError(self.order_id, self._status, target)
        self._status = target


class _FakeInventory(IInventoryService):
    def available_quantity(self, sku: str) -> int:
        return 0

    def reserve(self, order_id: str, lines: Sequence[OrderLine]) -> str:
        raise OutOfStockException(lines[0].sku, lines[0].quantity, 0)

    def release_reservation(self, reservation_id: str) -> None:
        return None

    def commit_reservation(self, reservation_id: str) -> None:
        return None

    def receive_stock(self, sku: str, quantity: int) -> None:
        return None

    def receive_stock_batch(self, items: Sequence[tuple[str, int]]) -> None:
        return None

    def find_stock(self, sku: str) -> Sequence[ShelfStock]:
        return ()

    def set_reorder_threshold(self, sku: str, threshold: int) -> None:
        return None

    def attach(self, observer: IStockObserver) -> None:
        return None

    def detach(self, observer: IStockObserver) -> None:
        return None


class _FakeCarrier(IShippingProvider):
    @property
    def carrier_name(self) -> str:
        return "Test Kargo"

    def can_ship(self, order: IOrder) -> bool:
        return True

    def create_shipment(self, order: IOrder) -> Shipment:
        return Shipment("SHP-1", order.order_id, self.carrier_name, "TRK-1")


class _FakeObserver(IStockObserver):
    def __init__(self) -> None:
        self.alerts: list[StockAlert] = []

    def on_stock_critical(self, alert: StockAlert) -> None:
        self.alerts.append(alert)


class TestFakesSatisfyContract(unittest.TestCase):
    def test_fake_order_changes_status(self) -> None:
        order = _FakeOrder()
        order.request_transition(OrderStatus.PICKING)
        self.assertEqual(order.status, OrderStatus.PICKING)

    def test_fake_inventory_reserve_reports_stockout(self) -> None:
        with self.assertRaises(OutOfStockException):
            _FakeInventory().reserve("ORD-1", (_line(),))

    def test_fake_carrier_creates_shipment(self) -> None:
        shipment = _FakeCarrier().create_shipment(_FakeOrder())
        self.assertEqual(shipment.order_id, "ORD-1")

    def test_observer_receives_alert(self) -> None:
        observer = _FakeObserver()
        alert = StockAlert("SKU-1", available_quantity=1, threshold=3)
        observer.on_stock_critical(alert)
        self.assertEqual(observer.alerts, [alert])


if __name__ == "__main__":
    unittest.main()
