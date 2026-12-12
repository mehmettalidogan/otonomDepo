"""Adım 3 toplama stratejileri: FIFO, en yakın raf ve toplama planı."""

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
import unittest

from otonom_depo import (
    FifoStrategy,
    HandlingProfile,
    IPickingStrategy,
    InventoryManager,
    NearestShelfStrategy,
    OrderStatus,
    OutOfStockException,
    PickTask,
    PickingPlanner,
    ProductFactory,
    ProductSpec,
    Shelf,
    ShelfStock,
    Warehouse,
    build_demo_order,
    load_demo_warehouse,
)

_T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _split_warehouse() -> Warehouse:
    """Eski parti uzak rafta, yeni parti yakın rafta: iki strateji ayrışır."""

    warehouse = Warehouse("WH-TEST")
    warehouse.register_product(
        ProductFactory().create(ProductSpec("SKU-SU", "Su", 0.5, 0.001, HandlingProfile.STANDARD))
    )
    warehouse.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=50, max_volume_m3=0.2))
    warehouse.add_shelf(Shelf("B-03", "B", 3, max_weight_kg=50, max_volume_m3=0.2))
    warehouse.place("SKU-SU", 20, "B-03", _T0)
    warehouse.place("SKU-SU", 15, "A-01", _T0 + timedelta(days=3))
    return warehouse


def _ids(rows: Sequence[ShelfStock]) -> list[str]:
    return [row.shelf_id for row in rows]


class TestStrategies(unittest.TestCase):
    def setUp(self) -> None:
        self.placements = InventoryManager(_split_warehouse()).find_stock("SKU-SU")

    def test_interface_cannot_be_constructed(self) -> None:
        with self.assertRaises(TypeError):
            IPickingStrategy()

    def test_fifo_takes_oldest_lot_first(self) -> None:
        self.assertEqual(_ids(FifoStrategy().arrange(self.placements)), ["B-03", "A-01"])

    def test_nearest_takes_closest_shelf_first(self) -> None:
        self.assertEqual(_ids(NearestShelfStrategy().arrange(self.placements)), ["A-01", "B-03"])

    def test_input_order_does_not_matter(self) -> None:
        reversed_rows = tuple(reversed(self.placements))
        for strategy in (FifoStrategy(), NearestShelfStrategy()):
            with self.subTest(strategy=strategy.name):
                self.assertEqual(strategy.arrange(self.placements), strategy.arrange(reversed_rows))

    def test_arrange_returns_new_tuple(self) -> None:
        rows = list(self.placements)
        result = FifoStrategy().arrange(rows)
        self.assertIsInstance(result, tuple)
        self.assertEqual(rows, list(self.placements))

    def test_rejects_foreign_rows(self) -> None:
        with self.assertRaises(ValueError):
            FifoStrategy().arrange(["A-01"])


class TestPickingPlanner(unittest.TestCase):
    def setUp(self) -> None:
        self.inventory = InventoryManager(_split_warehouse())

    def test_plan_spans_shelves_in_strategy_order(self) -> None:
        planner = PickingPlanner(self.inventory, FifoStrategy())
        self.assertEqual(
            planner.plan_line("SKU-SU", 25),
            (PickTask("SKU-SU", "B-03", 20), PickTask("SKU-SU", "A-01", 5)),
        )

    def test_switching_strategy_changes_plan(self) -> None:
        planner = PickingPlanner(self.inventory, FifoStrategy())
        planner.use(NearestShelfStrategy())
        self.assertIsInstance(planner.strategy, NearestShelfStrategy)
        self.assertEqual(
            planner.plan_line("SKU-SU", 25),
            (PickTask("SKU-SU", "A-01", 15), PickTask("SKU-SU", "B-03", 10)),
        )

    def test_shortage_raises_out_of_stock(self) -> None:
        planner = PickingPlanner(self.inventory, FifoStrategy())
        with self.assertRaises(OutOfStockException) as caught:
            planner.plan_line("SKU-SU", 40)
        self.assertEqual(caught.exception.requested, 40)
        self.assertEqual(caught.exception.available, 35)

    def test_plan_does_not_touch_shelves(self) -> None:
        PickingPlanner(self.inventory, FifoStrategy()).plan_line("SKU-SU", 25)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 35)

    def test_rejects_bad_collaborators(self) -> None:
        with self.assertRaises(ValueError):
            PickingPlanner(self.inventory, "FIFO")
        planner = PickingPlanner(self.inventory, FifoStrategy())
        with self.assertRaises(ValueError):
            planner.use(None)
        with self.assertRaises(ValueError):
            planner.plan_line("SKU-SU", 0)


class TestPlannerWithDemoOrder(unittest.TestCase):
    def setUp(self) -> None:
        warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(warehouse)
        self.order = build_demo_order(warehouse)
        self.planner = PickingPlanner(self.inventory, FifoStrategy())

    def test_plan_only_while_picking(self) -> None:
        with self.assertRaises(ValueError):
            self.planner.plan(self.order)
        self.order.request_transition(OrderStatus.PICKING)
        self.assertEqual(
            self.planner.plan(self.order),
            (PickTask("SKU-SU", "A-01", 2), PickTask("SKU-VAZO", "A-02", 1)),
        )


if __name__ == "__main__":
    unittest.main()
