"""Her hesabın deposu kendi dosyasında durur ve yeniden açılınca aynı kalır."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from otonom_depo.contracts import OrderStatus
from otonom_depo.web.console import WarehouseConsole

_ORDER = {
    "city": "Ankara",
    "district": "Çankaya",
    "line": "Atatürk Bulvarı No:10",
    "items": [{"sku": "SKU-SU", "quantity": 2}],
}


class TestDepotFile(unittest.TestCase):
    def test_reopen_keeps_that_accounts_stock_and_wave(self) -> None:
        with TemporaryDirectory() as folder:
            ayse_path = Path(folder) / "ayse.json"
            mehmet_path = Path(folder) / "mehmet.json"
            ayse = WarehouseConsole(owner="Ayşe Yılmaz", warehouse_id="WH-AYSE", depot_path=ayse_path)
            mehmet = WarehouseConsole(owner="Mehmet Demir", warehouse_id="WH-MEHMET", depot_path=mehmet_path)
            self.assertEqual(ayse.snapshot()["products"], [])
            self.assertEqual(mehmet.snapshot()["products"], [])
            ayse.add_product(
                {"sku": "SKU-SU", "name": "Pet şişe su", "weight": 0.5, "volume": 0.001, "handling": "standard"}
            )
            ayse.add_shelf(
                {"shelf_id": "A-01", "aisle": "A", "bay": 1, "max_weight_kg": 50, "max_volume_m3": 0.2}
            )
            ayse.put_stock({"sku": "SKU-SU", "shelf_id": "A-01", "quantity": 50})
            self.assertTrue(ayse.place_order(_ORDER).ok)
            staged = ayse.stage_order(_ORDER)
            self.assertTrue(staged.ok)

            reopened = WarehouseConsole(owner="Ayşe Yılmaz", warehouse_id="WH-AYSE", depot_path=ayse_path)
            self.assertEqual(reopened.snapshot()["owner"], "Ayşe Yılmaz")
            self.assertEqual(reopened.snapshot()["warehouse_id"], "WH-AYSE")
            self.assertEqual(reopened.environment.warehouse.quantity_of("SKU-SU"), 48)
            self.assertIs(reopened.environment.orders["ORD-2001"].status, OrderStatus.SHIPPED)
            self.assertEqual(reopened.snapshot()["wave"][0]["order_id"], "ORD-2002")
            confirmed = reopened.confirm_shelf({"shelf_id": reopened.snapshot()["wave"][0]["shelf_id"]})
            self.assertTrue(confirmed.ok)
            self.assertEqual(mehmet.snapshot()["owner"], "Mehmet Demir")
            self.assertEqual(mehmet.snapshot()["products"], [])
            self.assertEqual(mehmet.environment.orders, {})

    def test_receipts_stay_separate_after_reopen(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "kalem.json"
            moments = [
                datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
                datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc),
            ]
            cursor = {"index": 0}

            def clock() -> datetime:
                moment = moments[cursor["index"]]
                cursor["index"] += 1
                return moment

            depot = WarehouseConsole(owner="Kalem", warehouse_id="WH-KALEM", depot_path=path, clock=clock)
            depot.add_product(
                {"sku": "KALEM-01", "name": "Mavi kalem", "weight": 0.02, "volume": 0.0001, "handling": "standard"}
            )
            depot.add_shelf({"shelf_id": "A-01", "aisle": "A", "bay": 1, "max_weight_kg": 20, "max_volume_m3": 0.05})
            depot.put_stock({"sku": "KALEM-01", "shelf_id": "A-01", "quantity": 4})
            depot.put_stock({"sku": "KALEM-01", "shelf_id": "A-01", "quantity": 6})
            reopened = WarehouseConsole(owner="Kalem", warehouse_id="WH-KALEM", depot_path=path)
            entries = sorted(
                (row for row in reopened.environment.warehouse.all_entries() if row.sku == "KALEM-01"),
                key=lambda row: row.received_at,
            )
            self.assertEqual([row.quantity for row in entries], [4, 6])
            self.assertEqual(entries[0].received_at + timedelta(days=1), entries[1].received_at)


if __name__ == "__main__":
    unittest.main()
