"""Adım 4.3 simülasyon döngüsü ve CLI testleri."""

from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import unittest

from otonom_depo.contracts import Address, OrderStatus, OutOfStockException
from otonom_depo.domain import OrderBuilder, build_demo_order
from otonom_depo.fulfillment import FulfillmentEventType
from otonom_depo.picking import NearestShelfStrategy
from otonom_depo.shipping import FastestShippingStrategy
from otonom_depo.simulation import create_default_environment, main, run_auto_demo, run_interactive

_NOW = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)


class TestSimulationRunner(unittest.TestCase):
    def test_auto_demo_runs_all_scenarios_and_prints_events(self) -> None:
        buffer = io.StringIO()
        events = run_auto_demo(output=buffer, clock=lambda: _NOW)
        text = buffer.getvalue()

        event_types = {event.event_type for event in events}
        self.assertIn(FulfillmentEventType.SHIPMENT_CREATED, event_types)
        self.assertIn(FulfillmentEventType.STOCK_CRITICAL, event_types)
        self.assertIn(FulfillmentEventType.RESTOCK_ORDERED, event_types)
        self.assertIn(FulfillmentEventType.FULFILLMENT_FAILED, event_types)
        self.assertIn(FulfillmentEventType.ORDER_CANCELLED, event_types)

        self.assertIn("ORD-1001", text)
        self.assertIn("ORD-1002", text)
        self.assertIn("Kritik stok uyarısı", text)
        self.assertIn("Otomatik tedarik emri", text)
        self.assertIn("Toplam Otomatik Tedarik Emri: 1", text)
        # Senaryo bazında beklenen nihai stok hesabı (başlangıç: SU=50, VAZO=6, ASI=30):
        # - Senaryo 1 (ORD-1001): SU -2 -> 48, VAZO -1 -> 5 (eşik 5, tedarik yok)
        # - Senaryo 2 (ORD-1002): VAZO -2 -> 3 (<5 kritik -> AutoRestock +10 -> 13), ASI -3 -> 27
        # - Senaryo 3 (ORD-1003): stok yetersizliği -> atomik ret, değişiklik yok
        # - Senaryo 4a (ORD-1004): SU -4 -> 44
        # - Senaryo 4b (ORD-1005): ASI 5 rezerve edilip PICKING'de iptal -> rezerve=0, satılabilir=27
        self.assertIn("SKU-SU: fiziksel=44, satılabilir=44, rezerve=0", text)
        self.assertIn("SKU-VAZO: fiziksel=13, satılabilir=13, rezerve=0", text)
        self.assertIn("SKU-ASI: fiziksel=27, satılabilir=27, rezerve=0", text)

    def test_interactive_loop_handles_orders_strategy_switch_and_exit(self) -> None:
        answers = iter(
            [
                "1",  # stok durumu
                "4",  # strateji değiştir
                "2",  # NearestShelfStrategy
                "2",  # FastestShippingStrategy
                "2",  # yeni sipariş işle
                "Ankara",
                "SKU-SU",
                "3",
                "5",  # olay günlüğü
                "0",  # çıkış
            ]
        )
        buffer = io.StringIO()
        env = run_interactive(
            input_fn=lambda _prompt: next(answers),
            output=buffer,
            clock=lambda: _NOW,
        )
        text = buffer.getvalue()
        self.assertEqual(len(env.orders), 1)
        self.assertIn("En yakın raf", text)
        self.assertIn("En hızlı teslimat", text)
        self.assertIn("Simülasyon sonlandırıldı.", text)

    def test_cli_main_auto_returns_zero(self) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--auto"]), 0)

    def test_auto_demo_intermediate_stock_transitions(self) -> None:
        env = create_default_environment(clock=lambda: _NOW)
        self.assertEqual(env.warehouse.quantity_of("SKU-SU"), 50)
        self.assertEqual(env.warehouse.quantity_of("SKU-VAZO"), 6)
        self.assertEqual(env.warehouse.quantity_of("SKU-ASI"), 30)

        # Senaryo 1 (ORD-1001): SU -2 -> 48, VAZO -1 -> 5
        env.facade.fulfill(build_demo_order(env.warehouse))
        self.assertEqual(env.warehouse.quantity_of("SKU-SU"), 48)
        self.assertEqual(env.warehouse.quantity_of("SKU-VAZO"), 5)
        self.assertEqual(len(env.restock_observer.orders), 0)

        # Senaryo 2 (ORD-1002): VAZO -2 -> 3 (<5 kritik -> +10 tedarik -> 13), ASI -3 -> 27
        order_2 = (
            OrderBuilder()
            .with_id("ORD-1002")
            .ship_to(Address("İstanbul", "Kadıköy", "Bağdat Cad. No:42"))
            .add_item(env.warehouse.product("SKU-VAZO"), 2)
            .add_item(env.warehouse.product("SKU-ASI"), 3)
            .build()
        )
        env.facade.fulfill(order_2)
        self.assertEqual(env.warehouse.quantity_of("SKU-VAZO"), 13)
        self.assertEqual(env.warehouse.quantity_of("SKU-ASI"), 27)
        self.assertEqual(len(env.restock_observer.orders), 1)

        # Senaryo 3 (ORD-1003): stok yetersizliği -> VAZO ve diğerleri değişmez
        order_3 = (
            OrderBuilder()
            .with_id("ORD-1003")
            .ship_to(Address("İzmir", "Konak", "Kordon Boyu No:5"))
            .add_item(env.warehouse.product("SKU-SU"), 5)
            .add_item(env.warehouse.product("SKU-VAZO"), 99)
            .build()
        )
        with self.assertRaises(OutOfStockException):
            env.facade.fulfill(order_3)
        self.assertEqual(env.warehouse.quantity_of("SKU-SU"), 48)
        self.assertEqual(env.warehouse.quantity_of("SKU-VAZO"), 13)
        self.assertEqual(env.warehouse.quantity_of("SKU-ASI"), 27)

        # Senaryo 4a (ORD-1004): strateji değişimi ile SU -4 -> 44 (VAZO değişmez)
        env.facade.use_picking_strategy(NearestShelfStrategy())
        env.facade.use_shipping_strategy(FastestShippingStrategy())
        order_4 = (
            OrderBuilder()
            .with_id("ORD-1004")
            .ship_to(Address("Ankara", "Yenimahalle", "İvedik OSB No:12"))
            .add_item(env.warehouse.product("SKU-SU"), 4)
            .build()
        )
        env.facade.fulfill(order_4)
        self.assertEqual(env.warehouse.quantity_of("SKU-SU"), 44)
        self.assertEqual(env.warehouse.quantity_of("SKU-VAZO"), 13)

        # Senaryo 4b (ORD-1005): ASI 5 rezerve -> PICKING'de iptal -> rezerve=0, satılabilir=27
        order_5 = (
            OrderBuilder()
            .with_id("ORD-1005")
            .ship_to(Address("Bursa", "Nilüfer", "FSM Bulvarı No:7"))
            .add_item(env.warehouse.product("SKU-ASI"), 5)
            .build()
        )
        rsv_5 = env.inventory.reserve(order_5.order_id, order_5.lines)
        order_5.bind_reservation(rsv_5)
        order_5.request_transition(OrderStatus.PICKING)
        self.assertEqual(env.inventory.reserved_quantity("SKU-ASI"), 5)
        self.assertEqual(env.inventory.available_quantity("SKU-ASI"), 22)

        env.facade.cancel(order_5)
        self.assertEqual(env.inventory.reserved_quantity("SKU-ASI"), 0)
        self.assertEqual(env.inventory.available_quantity("SKU-ASI"), 27)
        self.assertEqual(env.warehouse.quantity_of("SKU-ASI"), 27)
        self.assertEqual(env.warehouse.quantity_of("SKU-VAZO"), 13)


if __name__ == "__main__":
    unittest.main()
