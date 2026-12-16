"""Tarayıcı katmanı mevcut cepheyi çağırır; iş kuralını yeniden yazmaz."""

from datetime import datetime, timezone
import json
import threading
import unittest
import urllib.request

from otonom_depo.contracts import OrderStatus
from otonom_depo.web.console import WarehouseConsole
from otonom_depo.web.server import serve

_NOW = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)


class TestWarehouseConsole(unittest.TestCase):
    def setUp(self) -> None:
        self.console = WarehouseConsole(clock=lambda: _NOW)

    def test_snapshot_reads_demo_warehouse(self) -> None:
        view = self.console.snapshot()
        self.assertEqual(view["warehouse_id"], "WH-ANKARA")
        self.assertEqual(view["strategies"]["picking"]["key"], "fifo")
        skus = {item["sku"]: item for item in view["products"]}
        self.assertEqual(skus["SKU-SU"]["physical"], 50)
        self.assertEqual(skus["SKU-SU"]["available"], 50)
        self.assertIn("A", {aisle["aisle"] for aisle in view["aisles"]})

    def test_place_order_ships_through_facade(self) -> None:
        result = self.console.place_order(
            {
                "city": "Ankara",
                "district": "Çankaya",
                "line": "Atatürk Bulvarı No:10",
                "items": [{"sku": "SKU-SU", "quantity": 2}],
            }
        )
        self.assertTrue(result.ok)
        order = self.console.environment.orders["ORD-2001"]
        self.assertIs(order.status, OrderStatus.SHIPPED)
        self.assertEqual(self.console.environment.warehouse.quantity_of("SKU-SU"), 48)

    def test_out_of_stock_keeps_physical_quantity(self) -> None:
        before = self.console.environment.warehouse.quantity_of("SKU-VAZO")
        result = self.console.place_order(
            {
                "city": "İzmir",
                "items": [{"sku": "SKU-VAZO", "quantity": 99}],
            }
        )
        self.assertFalse(result.ok)
        self.assertEqual(self.console.environment.warehouse.quantity_of("SKU-VAZO"), before)
        self.assertIs(self.console.environment.orders["ORD-2001"].status, OrderStatus.PENDING)

    def test_strategy_change_uses_existing_facade(self) -> None:
        result = self.console.set_strategies({"picking": "nearest", "shipping": "fastest"})
        self.assertTrue(result.ok)
        view = self.console.snapshot()
        self.assertEqual(view["strategies"]["picking"]["name"], "En yakın raf")
        self.assertEqual(view["strategies"]["shipping"]["name"], "En hızlı teslimat")

    def test_demo_runs_on_the_same_session(self) -> None:
        self.console.run_demo()
        self.assertIn("ORD-1001", self.console.environment.orders)
        self.assertIs(self.console.environment.orders["ORD-1001"].status, OrderStatus.SHIPPED)
        self.assertEqual(self.console.snapshot()["strategies"]["picking"]["key"], "nearest")


class TestWebServer(unittest.TestCase):
    def setUp(self) -> None:
        self.server = serve(host="127.0.0.1", port=0, console=WarehouseConsole(clock=lambda: _NOW))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def test_page_and_order_roundtrip(self) -> None:
        page = urllib.request.urlopen(self.base + "/")
        html = page.read().decode("utf-8")
        self.assertIn("otonom depo", html)
        self.assertIn('href="/stok"', html)
        self.assertEqual(page.headers.get_content_type(), "text/html")

        for path, marker in (
            ("/stok", "Raf planı"),
            ("/siparis", "Yeni sipariş"),
            ("/siparisler", "Siparişler"),
            ("/gunluk", "Olay günlüğü"),
        ):
            with self.subTest(path=path):
                body = urllib.request.urlopen(self.base + path).read().decode("utf-8")
                self.assertIn(marker, body)
                self.assertIn('aria-label="Sayfalar"', body)

        style = urllib.request.urlopen(self.base + "/app.css")
        self.assertIn("text/css", style.headers.get_content_type())

        request = urllib.request.Request(
            self.base + "/api/orders",
            data=json.dumps(
                {"city": "Ankara", "items": [{"sku": "sku-su", "quantity": 1}]}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            body = json.load(response)
        self.assertTrue(body["ok"])
        su = next(item for item in body["snapshot"]["products"] if item["sku"] == "SKU-SU")
        self.assertEqual(su["physical"], 49)
        self.assertEqual(body["snapshot"]["orders"][0]["status"], "shipped")
