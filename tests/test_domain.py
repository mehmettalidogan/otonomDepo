"""Adım 1 çekirdek kuralları: ürün, raf kapasitesi, sipariş kurulumu, örnek depo."""

from datetime import datetime, timedelta, timezone
import unittest

from otonom_depo import (
    Address,
    HandlingProfile,
    InvalidOrderTransitionError,
    OrderBuilder,
    OrderStatus,
    Product,
    ProductFactory,
    ProductSpec,
    Shelf,
    ShelfCapacityError,
    Warehouse,
    build_demo_order,
    load_demo_warehouse,
)
from otonom_depo.domain import ColdChainProduct, FragileProduct, StandardProduct

_NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _product(profile: HandlingProfile = HandlingProfile.STANDARD) -> Product:
    return ProductFactory().create(ProductSpec("SKU-1", "Kutu", 0.5, 0.01, profile))


def _address() -> Address:
    return Address("Ankara", "Çankaya", "Örnek Mah. No:1")


class TestProductHierarchy(unittest.TestCase):
    def test_base_product_cannot_be_constructed(self) -> None:
        with self.assertRaises(TypeError):
            Product("SKU-1", "Kutu", 0.5, 0.01)

    def test_factory_picks_class_from_profile(self) -> None:
        factory = ProductFactory()
        standard = factory.create(ProductSpec("A", "Su", 0.5, 0.001, HandlingProfile.STANDARD))
        fragile = factory.create(ProductSpec("B", "Vazo", 1.0, 0.01, HandlingProfile.FRAGILE))
        cold = factory.create(ProductSpec("C", "Aşı", 0.1, 0.001, HandlingProfile.COLD_CHAIN))
        self.assertIsInstance(standard, StandardProduct)
        self.assertIsInstance(fragile, FragileProduct)
        self.assertIsInstance(cold, ColdChainProduct)
        self.assertEqual(fragile.handling_profile(), HandlingProfile.FRAGILE)
        self.assertEqual(cold.handling_profile(), HandlingProfile.COLD_CHAIN)

    def test_builder_copies_profile_from_the_product(self) -> None:
        order = (
            OrderBuilder()
            .with_id("ORD-1")
            .ship_to(_address())
            .add_item(_product(HandlingProfile.FRAGILE), 2)
            .build()
        )
        self.assertEqual(order.lines[0].handling, HandlingProfile.FRAGILE)
        self.assertEqual(order.lines[0].quantity, 2)
        self.assertEqual(order.status, OrderStatus.PENDING)

    def test_builder_merges_same_sku(self) -> None:
        product = _product()
        order = (
            OrderBuilder()
            .with_id("ORD-1")
            .ship_to(_address())
            .add_item(product, 1)
            .add_item(product, 3)
            .build()
        )
        self.assertEqual(len(order.lines), 1)
        self.assertEqual(order.lines[0].quantity, 4)


class TestShelfCapacity(unittest.TestCase):
    def test_rejects_weight_and_keeps_existing_stock(self) -> None:
        shelf = Shelf("A-01", "A", 1, max_weight_kg=1.0, max_volume_m3=1.0)
        product = _product()
        shelf.place(product, 2, _NOW)
        with self.assertRaises(ShelfCapacityError):
            shelf.place(product, 1, _NOW)
        self.assertEqual(shelf.stocks()[0].quantity, 2)
        self.assertAlmostEqual(shelf.used_weight_kg, 1.0)

    def test_rejects_volume(self) -> None:
        shelf = Shelf("A-01", "A", 1, max_weight_kg=10.0, max_volume_m3=0.01)
        product = _product()
        with self.assertRaises(ShelfCapacityError):
            shelf.place(product, 2, _NOW)

    def test_same_sku_keeps_earliest_receipt(self) -> None:
        shelf = Shelf("A-01", "A", 1, max_weight_kg=10, max_volume_m3=1)
        product = _product()
        later = _NOW + timedelta(days=1)
        shelf.place(product, 1, later)
        shelf.place(product, 1, _NOW)
        stock = shelf.stocks()[0]
        self.assertEqual(stock.quantity, 2)
        self.assertEqual(stock.received_at, _NOW)

    def test_take_frees_capacity_from_oldest_lot(self) -> None:
        shelf = Shelf("A-01", "A", 1, max_weight_kg=1.0, max_volume_m3=1.0)
        product = _product()
        shelf.place(product, 1, _NOW)
        shelf.place(product, 1, _NOW + timedelta(hours=1))
        shelf.take(product.sku, 1)
        shelf.place(product, 1, _NOW + timedelta(hours=2))
        self.assertEqual(shelf.stocks()[0].quantity, 2)
        self.assertEqual(shelf.stocks()[0].received_at, _NOW + timedelta(hours=1))


class TestOrderTransitions(unittest.TestCase):
    def setUp(self) -> None:
        self.order = (
            OrderBuilder().with_id("ORD-1").ship_to(_address()).add_item(_product(), 1).build()
        )

    def test_skips_and_terminal_states_are_rejected(self) -> None:
        with self.assertRaises(InvalidOrderTransitionError):
            self.order.request_transition(OrderStatus.PACKED)
        self.assertEqual(self.order.status, OrderStatus.PENDING)
        self.order.request_transition(OrderStatus.PICKING)
        self.order.bind_reservation("RSV-1")
        self.order.request_transition(OrderStatus.PACKED)
        self.order.request_transition(OrderStatus.SHIPPED)
        with self.assertRaises(InvalidOrderTransitionError):
            self.order.request_transition(OrderStatus.CANCELLED)
        self.assertEqual(self.order.status, OrderStatus.SHIPPED)

    def test_packing_requires_reservation(self) -> None:
        self.order.request_transition(OrderStatus.PICKING)
        with self.assertRaises(InvalidOrderTransitionError):
            self.order.request_transition(OrderStatus.PACKED)
        self.assertEqual(self.order.status, OrderStatus.PICKING)

    def test_cancel_before_shipping_clears_reservation(self) -> None:
        self.order.request_transition(OrderStatus.PICKING)
        self.order.bind_reservation("RSV-1")
        self.order.request_transition(OrderStatus.CANCELLED)
        self.assertEqual(self.order.status, OrderStatus.CANCELLED)
        self.assertIsNone(self.order.reservation_id)
        with self.assertRaises(InvalidOrderTransitionError):
            self.order.request_transition(OrderStatus.PENDING)


class TestDemoWarehouse(unittest.TestCase):
    def test_seed_stock_and_order(self) -> None:
        warehouse = load_demo_warehouse()
        self.assertEqual(warehouse.warehouse_id, "WH-ANKARA")
        self.assertEqual(warehouse.quantity_of("SKU-SU"), 50)
        self.assertEqual(warehouse.quantity_of("SKU-VAZO"), 6)
        self.assertEqual(warehouse.quantity_of("SKU-ASI"), 30)
        water = {row.shelf_id: row for row in warehouse.placements_of("SKU-SU")}
        self.assertEqual(water["A-01"].quantity, 40)
        self.assertLess(water["A-01"].received_at, water["A-02"].received_at)
        self.assertEqual(warehouse.product("SKU-ASI").handling_profile(), HandlingProfile.COLD_CHAIN)
        order = build_demo_order(warehouse)
        profiles = {line.sku: line.handling for line in order.lines}
        self.assertEqual(profiles["SKU-SU"], HandlingProfile.STANDARD)
        self.assertEqual(profiles["SKU-VAZO"], HandlingProfile.FRAGILE)
        self.assertEqual(order.order_id, "ORD-1001")
        self.assertEqual(order.status, OrderStatus.PENDING)


if __name__ == "__main__":
    unittest.main()
