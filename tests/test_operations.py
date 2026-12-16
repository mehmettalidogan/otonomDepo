"""Karantina satılamaz. Kabul, sayım ve iade depoda kalır."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from otonom_depo.contracts import OrderStatus
from otonom_depo.web.console import WarehouseConsole

_ORDER = {
    "city": "Ankara",
    "district": "Çankaya",
    "line": "Atatürk Bulvarı No:10",
    "items": [{"sku": "KALEM-01", "quantity": 2}],
}


class TestWarehouseOperations(unittest.TestCase):
    def _depot(self, path: Path) -> WarehouseConsole:
        depot = WarehouseConsole(owner="Kalem", warehouse_id="WH-KALEM", depot_path=path)
        depot.set_actor("kalem")
        depot.add_product(
            {"sku": "KALEM-01", "name": "Mavi kalem", "weight": 0.02, "volume": 0.0001, "handling": "standard"}
        )
        depot.add_shelf({"shelf_id": "A-01", "aisle": "A", "bay": 1, "max_weight_kg": 20, "max_volume_m3": 0.05})
        return depot

    def test_quarantine_is_not_sellable_until_accepted(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "kalem.json"
            depot = self._depot(path)
            result = depot.receive_goods(
                {
                    "supplier": "Kalem A.Ş.",
                    "reference": "IRS-1",
                    "lines": [{"sku": "KALEM-01", "quantity": 8, "lot_code": "LOT-1", "expires_on": "2027-01-01"}],
                }
            )
            self.assertTrue(result.ok)
            self.assertEqual(depot.environment.inventory.available_quantity("KALEM-01"), 0)
            self.assertEqual(depot.environment.warehouse.quantity_of("KALEM-01"), 8)
            self.assertFalse(depot.place_order(_ORDER).ok)

            accepted = depot.inspect_receipt(
                {"receipt_id": "RCV-0001", "lot_code": "LOT-1", "decision": "accept", "shelf_id": "A-01"}
            )
            self.assertTrue(accepted.ok)
            self.assertEqual(depot.environment.inventory.available_quantity("KALEM-01"), 8)
            self.assertTrue(depot.place_order(_ORDER).ok)

            reopened = WarehouseConsole(owner="Kalem", warehouse_id="WH-KALEM", depot_path=path)
            entry = next(row for row in reopened.environment.warehouse.all_entries() if row.lot_code == "LOT-1")
            self.assertEqual(entry.status, "available")
            self.assertEqual(entry.expires_on, "2027-01-01")
            self.assertEqual(entry.shelf_id, "A-01")
            self.assertEqual(reopened.snapshot()["audits"][0]["actor"], "kalem")

    def test_reject_count_and_return(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "kalem.json"
            depot = self._depot(path)
            depot.put_stock({"sku": "KALEM-01", "shelf_id": "A-01", "quantity": 5})
            depot.receive_goods(
                {
                    "supplier": "Kalem A.Ş.",
                    "reference": "IRS-2",
                    "lines": [{"sku": "KALEM-01", "quantity": 3, "lot_code": "LOT-H"}],
                }
            )
            rejected = depot.inspect_receipt({"receipt_id": "RCV-0001", "lot_code": "LOT-H", "decision": "reject"})
            self.assertTrue(rejected.ok)
            damaged = [row for row in depot.environment.warehouse.all_entries() if row.status == "damaged"]
            self.assertEqual(sum(row.quantity for row in damaged), 3)
            self.assertEqual(depot.environment.inventory.available_quantity("KALEM-01"), 5)

            counted = depot.count_stock({"shelf_id": "A-01", "sku": "KALEM-01", "counted": 4})
            self.assertTrue(counted.ok)
            self.assertEqual(depot.environment.inventory.available_quantity("KALEM-01"), 4)

            shipped = depot.place_order(_ORDER)
            self.assertTrue(shipped.ok)
            returned = depot.return_order({"order_id": "ORD-2001", "reason": "ambalaj yırtık"})
            self.assertTrue(returned.ok)
            self.assertIs(depot.environment.orders["ORD-2001"].status, OrderStatus.SHIPPED)
            self.assertEqual(depot.environment.inventory.available_quantity("KALEM-01"), 2)
            quarantine = [row for row in depot.environment.warehouse.all_entries() if row.status == "quarantine"]
            self.assertEqual(sum(row.quantity for row in quarantine), 2)
            with self.assertRaises(ValueError):
                depot.return_order({"order_id": "ORD-2001", "reason": "ikinci kez"})


if __name__ == "__main__":
    unittest.main()
