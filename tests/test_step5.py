"""Adım 5 çıkış uygulaması: planın raftan düşmesi, tedarik geri alımı, dalga."""

from datetime import datetime, timezone
import unittest

from otonom_depo.contracts import Address, HandlingProfile, OrderStatus, ShelfCapacityError
from otonom_depo.domain import OrderBuilder, ProductFactory, ProductSpec, Shelf, Warehouse
from otonom_depo.fulfillment import FulfillmentFacade
from otonom_depo.inventory import AutoRestockObserver, InventoryManager
from otonom_depo.picking import FifoStrategy, NearestShelfStrategy, PickingPlanner
from otonom_depo.shipping import LowestCostShippingStrategy, StandardCargoProvider
from otonom_depo.web.console import WarehouseConsole

_NOW = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)


def _address() -> Address:
    return Address("Ankara", "Çankaya", "Atatürk Bulvarı No:10")


class TestPickDrivesDeduction(unittest.TestCase):
    def test_nearest_shelf_plan_is_the_shelf_that_loses_stock(self) -> None:
        warehouse = Warehouse("WH-PATH")
        product = ProductFactory().create(ProductSpec("SKU-SU", "Su", 0.5, 0.001, HandlingProfile.STANDARD))
        warehouse.register_product(product)
        warehouse.add_shelf(Shelf("B-09", "B", 9, max_weight_kg=20, max_volume_m3=0.2))
        warehouse.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=20, max_volume_m3=0.2))
        warehouse.place("SKU-SU", 8, "B-09", datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc))
        warehouse.place("SKU-SU", 8, "A-01", datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc))
        inventory = InventoryManager(warehouse, clock=lambda: _NOW)
        facade = FulfillmentFacade(
            inventory,
            PickingPlanner(inventory, NearestShelfStrategy()),
            LowestCostShippingStrategy(),
            (StandardCargoProvider(),),
            clock=lambda: _NOW,
        )
        order = OrderBuilder().with_id("ORD-NEAR").ship_to(_address()).add_item(product, 5).build()
        result = facade.fulfill(order)
        self.assertEqual(result.pick_tasks[0].shelf_id, "A-01")
        self.assertEqual(warehouse.quantity_of("SKU-SU"), 11)
        by_shelf = {row.shelf_id: row.quantity for row in inventory.find_stock("SKU-SU")}
        self.assertEqual(by_shelf["A-01"], 3)
        self.assertEqual(by_shelf["B-09"], 8)


class TestRestockRollback(unittest.TestCase):
    def test_failed_restock_puts_the_picked_units_back(self) -> None:
        warehouse = Warehouse("WH-TIGHT")
        product = ProductFactory().create(ProductSpec("SKU-X", "Kutu", 1.0, 0.01, HandlingProfile.STANDARD))
        warehouse.register_product(product)
        warehouse.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=10, max_volume_m3=1))
        warehouse.place("SKU-X", 10, "A-01", _NOW)
        inventory = InventoryManager(warehouse, clock=lambda: _NOW)
        restock = AutoRestockObserver(default_order_quantity=10, inventory=inventory)
        inventory.attach(restock)
        inventory.set_reorder_threshold("SKU-X", 5)
        facade = FulfillmentFacade(
            inventory,
            PickingPlanner(inventory, FifoStrategy()),
            LowestCostShippingStrategy(),
            (StandardCargoProvider(),),
            restock_observer=restock,
            clock=lambda: _NOW,
        )
        order = OrderBuilder().with_id("ORD-X").ship_to(_address()).add_item(product, 6).build()
        with self.assertRaises(ShelfCapacityError):
            facade.fulfill(order)
        self.assertEqual(warehouse.quantity_of("SKU-X"), 10)
        self.assertIs(order.status, OrderStatus.PICKING)
        self.assertIsNotNone(order.reservation_id)
        self.assertEqual(inventory.reserved_quantity("SKU-X"), 6)
        self.assertEqual(restock.orders, ())


class TestSplitReceipt(unittest.TestCase):
    def test_receive_stock_splits_when_no_single_shelf_holds_the_line(self) -> None:
        warehouse = Warehouse("WH-SPLIT")
        product = ProductFactory().create(ProductSpec("SKU-K", "Koli", 1.0, 0.01, HandlingProfile.STANDARD))
        warehouse.register_product(product)
        warehouse.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=6, max_volume_m3=1))
        warehouse.add_shelf(Shelf("A-02", "A", 2, max_weight_kg=6, max_volume_m3=1))
        inventory = InventoryManager(warehouse, clock=lambda: _NOW)
        inventory.receive_stock("SKU-K", 10)
        by_shelf = {row.shelf_id: row.quantity for row in inventory.find_stock("SKU-K")}
        self.assertEqual(sum(by_shelf.values()), 10)
        self.assertEqual(by_shelf["A-01"], 6)
        self.assertEqual(by_shelf["A-02"], 4)


class TestOutboundWave(unittest.TestCase):
    def test_shelf_confirmation_packs_then_dispatch_ships(self) -> None:
        console = WarehouseConsole(clock=lambda: _NOW)
        staged = console.stage_order({"city": "Ankara", "items": [{"sku": "SKU-SU", "quantity": 2}]})
        self.assertTrue(staged.ok)
        order = console.environment.orders["ORD-2001"]
        self.assertIs(order.status, OrderStatus.PICKING)
        self.assertEqual(console.snapshot()["wave"][0]["shelf_id"], "A-01")

        wrong = console.confirm_shelf({"shelf_id": "B-01"})
        self.assertFalse(wrong.ok)
        self.assertIs(order.status, OrderStatus.PICKING)

        packed = console.confirm_shelf({"shelf_id": "A-01"})
        self.assertTrue(packed.ok)
        self.assertIs(order.status, OrderStatus.PACKED)
        self.assertEqual(console.environment.warehouse.quantity_of("SKU-SU"), 48)

        shipped = console.dispatch_order("ORD-2001")
        self.assertTrue(shipped.ok)
        self.assertIs(order.status, OrderStatus.SHIPPED)
