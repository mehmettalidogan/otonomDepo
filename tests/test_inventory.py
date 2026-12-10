"""Adım 2 stok yönetimi kuralları: atomik rezervasyon, stok düşümü, mal kabul ve kritik eşik gözlemcileri."""

from datetime import datetime, timezone
import unittest

from otonom_depo import (
    AutoRestockObserver,
    HandlingProfile,
    IStockObserver,
    InventoryManager,
    OrderLine,
    OrderStatus,
    OutOfStockException,
    Shelf,
    ShelfCapacityError,
    StockAlert,
    UnknownReservationError,
    build_demo_order,
    load_demo_warehouse,
)

_FIXED_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def _line(
    sku: str,
    quantity: int,
    weight: float = 0.5,
    volume: float = 0.001,
    handling: HandlingProfile = HandlingProfile.STANDARD,
) -> OrderLine:
    return OrderLine(sku, quantity, weight, volume, handling)


class _SpyObserver(IStockObserver):
    def __init__(self) -> None:
        self.alerts: list[StockAlert] = []

    def on_stock_critical(self, alert: StockAlert) -> None:
        self.alerts.append(alert)


class TestReservationAndAtomicity(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(self.warehouse, clock=lambda: _FIXED_NOW)

    def test_reserve_locks_available_stock_without_changing_physical_stock(self) -> None:
        order = build_demo_order(self.warehouse)
        reservation_id = self.inventory.reserve(order.order_id, order.lines)

        self.assertTrue(reservation_id.startswith("RSV-"))
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), 50)
        self.assertEqual(self.warehouse.quantity_of("SKU-VAZO"), 6)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 48)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 5)
        self.assertEqual(self.inventory.reserved_quantity("SKU-SU"), 2)
        self.assertEqual(self.inventory.reserved_quantity("SKU-VAZO"), 1)

        order.request_transition(OrderStatus.PICKING)
        order.bind_reservation(reservation_id)
        order.request_transition(OrderStatus.PACKED)
        self.assertEqual(order.status, OrderStatus.PACKED)

    def test_insufficient_stock_raises_and_leaves_no_partial_reservation(self) -> None:
        lines = (
            _line("SKU-SU", 10),
            _line("SKU-VAZO", 7, 1.2, 0.008, HandlingProfile.FRAGILE),
        )
        with self.assertRaises(OutOfStockException) as ctx:
            self.inventory.reserve("ORD-FAIL", lines)

        self.assertEqual(ctx.exception.sku, "SKU-VAZO")
        self.assertEqual(ctx.exception.requested, 7)
        self.assertEqual(ctx.exception.available, 6)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 50)
        self.assertEqual(self.inventory.reserved_quantity("SKU-SU"), 0)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 6)

    def test_active_reservations_reduce_available_stock_for_next_order(self) -> None:
        self.inventory.reserve("ORD-1", (_line("SKU-VAZO", 4, 1.2, 0.008, HandlingProfile.FRAGILE),))
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 2)

        with self.assertRaises(OutOfStockException) as ctx:
            self.inventory.reserve("ORD-2", (_line("SKU-VAZO", 3, 1.2, 0.008, HandlingProfile.FRAGILE),))

        self.assertEqual(ctx.exception.sku, "SKU-VAZO")
        self.assertEqual(ctx.exception.requested, 3)
        self.assertEqual(ctx.exception.available, 2)

    def test_duplicate_sku_lines_in_single_reserve_are_checked_in_aggregate(self) -> None:
        lines = (
            _line("SKU-VAZO", 4, 1.2, 0.008, HandlingProfile.FRAGILE),
            _line("SKU-VAZO", 3, 1.2, 0.008, HandlingProfile.FRAGILE),
        )
        with self.assertRaises(OutOfStockException) as ctx:
            self.inventory.reserve("ORD-DUP", lines)

        self.assertEqual(ctx.exception.requested, 7)
        self.assertEqual(ctx.exception.available, 6)
        self.assertEqual(self.inventory.reserved_quantity("SKU-VAZO"), 0)


class TestReleaseAndCommitReservation(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(self.warehouse, clock=lambda: _FIXED_NOW)

    def test_release_reservation_restores_available_quantity(self) -> None:
        reservation_id = self.inventory.reserve(
            "ORD-1",
            (_line("SKU-VAZO", 5, 1.2, 0.008, HandlingProfile.FRAGILE),),
        )
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 1)

        self.inventory.release_reservation(reservation_id)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 6)
        self.assertEqual(self.inventory.reserved_quantity("SKU-VAZO"), 0)
        self.assertEqual(self.warehouse.quantity_of("SKU-VAZO"), 6)

        with self.assertRaises(UnknownReservationError):
            self.inventory.release_reservation(reservation_id)

    def test_commit_reservation_deducts_physical_stock_across_shelves(self) -> None:
        reservation_id = self.inventory.reserve("ORD-WATER", (_line("SKU-SU", 45),))
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 5)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), 50)

        self.inventory.commit_reservation(reservation_id)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), 5)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 5)
        self.assertEqual(self.inventory.reserved_quantity("SKU-SU"), 0)

        placements = self.inventory.find_stock("SKU-SU")
        self.assertEqual(len(placements), 1)
        self.assertEqual(placements[0].shelf_id, "A-02")
        self.assertEqual(placements[0].quantity, 5)

        with self.assertRaises(UnknownReservationError):
            self.inventory.commit_reservation(reservation_id)
        with self.assertRaises(UnknownReservationError):
            self.inventory.release_reservation(reservation_id)

    def test_unknown_reservation_id_raises_error(self) -> None:
        with self.assertRaises(UnknownReservationError):
            self.inventory.release_reservation("RSV-9999")
        with self.assertRaises(UnknownReservationError):
            self.inventory.commit_reservation("RSV-9999")


class TestReceiveAndFindStock(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(self.warehouse, clock=lambda: _FIXED_NOW)

    def test_receive_stock_places_on_fitting_shelf_and_falls_back_to_empty_shelf(self) -> None:
        self.warehouse.add_shelf(Shelf("C-01", "C", 1, max_weight_kg=30, max_volume_m3=0.2))
        self.inventory.receive_stock("SKU-VAZO", 20)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 26)
        by_shelf = {row.shelf_id: row.quantity for row in self.inventory.find_stock("SKU-VAZO")}
        self.assertEqual(by_shelf["A-01"], 20)
        self.assertEqual(by_shelf["A-02"], 6)

    def test_receive_stock_uses_empty_shelf_when_existing_shelves_are_full(self) -> None:
        self.warehouse.add_shelf(Shelf("C-01", "C", 1, max_weight_kg=40, max_volume_m3=0.3))
        self.inventory.receive_stock("SKU-VAZO", 30)
        by_shelf = {row.shelf_id: row.quantity for row in self.inventory.find_stock("SKU-VAZO")}
        self.assertEqual(by_shelf["C-01"], 30)

    def test_receive_stock_raises_shelf_capacity_error_when_no_shelf_fits(self) -> None:
        with self.assertRaises(ShelfCapacityError):
            self.inventory.receive_stock("SKU-VAZO", 50)
        self.assertEqual(self.warehouse.quantity_of("SKU-VAZO"), 6)


class TestStockThresholdAndObservers(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(self.warehouse, clock=lambda: _FIXED_NOW)

    def test_observers_notified_only_when_committed_stock_drops_below_threshold(self) -> None:
        spy = _SpyObserver()
        restock = AutoRestockObserver(default_order_quantity=10)
        self.inventory.attach(spy)
        self.inventory.attach(spy)
        self.inventory.attach(restock)
        self.inventory.set_reorder_threshold("SKU-VAZO", 4)

        first_res = self.inventory.reserve(
            "ORD-1",
            (_line("SKU-VAZO", 2, 1.2, 0.008, HandlingProfile.FRAGILE),),
        )
        self.assertEqual(spy.alerts, [])
        self.inventory.commit_reservation(first_res)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 4)
        self.assertEqual(spy.alerts, [])

        cancelled_res = self.inventory.reserve(
            "ORD-CANCEL",
            (_line("SKU-VAZO", 2, 1.2, 0.008, HandlingProfile.FRAGILE),),
        )
        self.assertEqual(spy.alerts, [])
        self.inventory.release_reservation(cancelled_res)
        self.assertEqual(spy.alerts, [])

        second_res = self.inventory.reserve(
            "ORD-2",
            (_line("SKU-VAZO", 1, 1.2, 0.008, HandlingProfile.FRAGILE),),
        )
        self.inventory.commit_reservation(second_res)

        expected_alert = StockAlert(sku="SKU-VAZO", available_quantity=3, threshold=4)
        self.assertEqual(spy.alerts, [expected_alert])
        self.assertEqual(restock.alerts, (expected_alert,))
        self.assertEqual(len(restock.orders), 1)
        supply_order = restock.orders[0]
        self.assertEqual(supply_order.supply_order_id, "SUP-0001")
        self.assertEqual(supply_order.sku, "SKU-VAZO")
        self.assertEqual(supply_order.ordered_quantity, 10)
        self.assertEqual(supply_order.available_quantity, 3)
        self.assertEqual(supply_order.threshold, 4)

    def test_detach_stops_notifications_to_removed_observer(self) -> None:
        spy = _SpyObserver()
        self.inventory.attach(spy)
        self.inventory.set_reorder_threshold("SKU-VAZO", 5)
        self.inventory.detach(spy)

        reservation_id = self.inventory.reserve(
            "ORD-1",
            (_line("SKU-VAZO", 2, 1.2, 0.008, HandlingProfile.FRAGILE),),
        )
        self.inventory.commit_reservation(reservation_id)
        self.assertEqual(spy.alerts, [])

    def test_auto_restock_observer_can_automatically_replenish_inventory(self) -> None:
        restock = AutoRestockObserver(default_order_quantity=5, inventory=self.inventory)
        self.inventory.attach(restock)
        self.inventory.set_reorder_threshold("SKU-VAZO", 5)

        reservation_id = self.inventory.reserve(
            "ORD-1",
            (_line("SKU-VAZO", 2, 1.2, 0.008, HandlingProfile.FRAGILE),),
        )
        self.inventory.commit_reservation(reservation_id)

        self.assertEqual(len(restock.orders), 1)
        self.assertEqual(restock.orders[0].available_quantity, 4)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 9)
        self.assertEqual(self.warehouse.quantity_of("SKU-VAZO"), 9)


if __name__ == "__main__":
    unittest.main()
