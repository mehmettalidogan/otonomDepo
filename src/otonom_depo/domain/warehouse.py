"""Depo. Ürün kataloğunu ve rafları tutar; stok rezervasyonu burada yapılmaz."""

from datetime import datetime

from otonom_depo.contracts import ShelfStock
from otonom_depo.domain.product import Product
from otonom_depo.domain.shelf import Shelf


class Warehouse:
    """Adlandırılmış raflara mal koyan çekirdek depo."""

    __slots__ = ("_warehouse_id", "_shelves", "_catalog")

    def __init__(self, warehouse_id: str) -> None:
        if not isinstance(warehouse_id, str) or not warehouse_id.strip():
            raise ValueError("depo kimliği boş olamaz")
        self._warehouse_id = warehouse_id.strip()
        self._shelves: dict[str, Shelf] = {}
        self._catalog: dict[str, Product] = {}

    @property
    def warehouse_id(self) -> str:
        return self._warehouse_id

    def register_product(self, product: Product) -> None:
        if product.sku in self._catalog:
            raise ValueError(f"ürün zaten kayıtlı: {product.sku}")
        self._catalog[product.sku] = product

    def add_shelf(self, shelf: Shelf) -> None:
        if shelf.shelf_id in self._shelves:
            raise ValueError(f"raf zaten var: {shelf.shelf_id}")
        self._shelves[shelf.shelf_id] = shelf

    def product(self, sku: str) -> Product:
        try:
            return self._catalog[sku]
        except KeyError:
            raise ValueError(f"ürün yok: {sku}") from None

    def place(
        self,
        sku: str,
        quantity: int,
        shelf_id: str,
        received_at: datetime,
        *,
        lot_code: str = "",
        expires_on: str | None = None,
        status: str = "available",
    ) -> None:
        """Kayıtlı ürünü seçilen rafa koyar. Raf sığmazsa ShelfCapacityError fırlatır."""

        self._shelf(shelf_id).place(
            self.product(sku),
            quantity,
            received_at,
            lot_code=lot_code,
            expires_on=expires_on,
            status=status,
        )

    def release_lot(self, sku: str, lot_code: str, shelf_id: str, status: str) -> tuple[int, datetime, str | None]:
        """Partiyi raftan bütün olarak çıkarır."""

        return self._shelf(shelf_id).release_lot(sku, lot_code, status)

    def take(self, sku: str, quantity: int, shelf_id: str) -> None:
        """Seçilmiş raftan fiziksel düşüm. Rezervasyon kaydı tutmaz."""

        self._shelf(shelf_id).take(sku, quantity)

    def quantity_of(self, sku: str) -> int:
        """Raflardaki fiziksel toplam. Rezerve payı düşülmez."""

        return sum(row.quantity for row in self.placements_of(sku))

    def placements_of(self, sku: str) -> tuple[ShelfStock, ...]:
        """SKU'nun raf satırları. Sıra, toplama stratejisine bırakılır."""

        rows: list[ShelfStock] = []
        for shelf in self._shelves.values():
            rows.extend(row for row in shelf.stocks() if row.sku == sku)
        return tuple(rows)

    def sellable_placements(self, sku: str) -> tuple[ShelfStock, ...]:
        """Satılabilir partilerin raf satırları. Karantina ve hasarlı mal yoktur."""

        rows: list[ShelfStock] = []
        for shelf in self._shelves.values():
            rows.extend(row for row in shelf.sellable_stocks() if row.sku == sku)
        return tuple(rows)

    def products(self) -> tuple[Product, ...]:
        """Kayıtlı ürünler. Sıra, kayıt sırasıdır."""

        return tuple(self._catalog.values())

    def shelves(self) -> tuple[Shelf, ...]:
        """Tanımlı raflar. Boş raflar da buradadır."""

        return tuple(self._shelves.values())

    def all_entries(self) -> tuple[ShelfStock, ...]:
        """Raflardaki her mal girişi. Aynı SKU aynı rafta birden fazla satır olabilir."""

        rows: list[ShelfStock] = []
        for shelf in self._shelves.values():
            rows.extend(shelf.entries())
        return tuple(rows)

    def all_placements(self) -> tuple[ShelfStock, ...]:
        rows: list[ShelfStock] = []
        for shelf in self._shelves.values():
            rows.extend(shelf.stocks())
        return tuple(rows)

    def _shelf(self, shelf_id: str) -> Shelf:
        try:
            return self._shelves[shelf_id]
        except KeyError:
            raise ValueError(f"raf yok: {shelf_id}") from None
