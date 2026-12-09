"""Raf. Ağırlık ve hacim sınırını kendisi bilir; dışarı lot listesini açmaz."""

from dataclasses import dataclass
from datetime import datetime

from otonom_depo.contracts import ShelfCapacityError, ShelfStock
from otonom_depo.domain.product import Product

_EPS = 1e-9


def _positive_int(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} pozitif tam sayı olmalı")
    return value


@dataclass
class _Lot:
    """Aynı rafta, aynı SKU'nun tek girişi. Dışarı verilmez."""

    sku: str
    quantity: int
    unit_weight_kg: float
    unit_volume_m3: float
    received_at: datetime


class Shelf:
    """Koridordaki tek raf. Kapasite aşılırsa yerleştirme olmaz."""

    __slots__ = (
        "_shelf_id",
        "_aisle",
        "_bay",
        "_max_weight_kg",
        "_max_volume_m3",
        "_lots",
    )

    def __init__(
        self,
        shelf_id: str,
        aisle: str,
        bay: int,
        max_weight_kg: float,
        max_volume_m3: float,
    ) -> None:
        if not isinstance(shelf_id, str) or not shelf_id.strip():
            raise ValueError("raf kimliği boş olamaz")
        if not isinstance(aisle, str) or not aisle.strip():
            raise ValueError("koridor boş olamaz")
        self._shelf_id = shelf_id.strip()
        self._aisle = aisle.strip()
        self._bay = _positive_int(bay, "raf gözü")
        if isinstance(max_weight_kg, bool) or not isinstance(max_weight_kg, (int, float)) or max_weight_kg <= 0:
            raise ValueError("azami ağırlık pozitif sayı olmalı")
        if isinstance(max_volume_m3, bool) or not isinstance(max_volume_m3, (int, float)) or max_volume_m3 <= 0:
            raise ValueError("azami hacim pozitif sayı olmalı")
        self._max_weight_kg = float(max_weight_kg)
        self._max_volume_m3 = float(max_volume_m3)
        self._lots: list[_Lot] = []

    @property
    def shelf_id(self) -> str:
        return self._shelf_id

    @property
    def aisle(self) -> str:
        return self._aisle

    @property
    def bay(self) -> int:
        return self._bay

    @property
    def max_weight_kg(self) -> float:
        return self._max_weight_kg

    @property
    def max_volume_m3(self) -> float:
        return self._max_volume_m3

    @property
    def used_weight_kg(self) -> float:
        return sum(lot.unit_weight_kg * lot.quantity for lot in self._lots)

    @property
    def used_volume_m3(self) -> float:
        return sum(lot.unit_volume_m3 * lot.quantity for lot in self._lots)

    def place(self, product: Product, quantity: int, received_at: datetime) -> None:
        """Ürünü bu rafa koyar. Sığmazsa raftaki mevcut mal değişmez."""

        amount = _positive_int(quantity, "miktar")
        if received_at.tzinfo is None:
            raise ValueError("received_at saat dilimi taşımalı")
        extra_weight = product.weight_of(amount)
        extra_volume = product.volume_of(amount)
        if not self._fits(extra_weight, extra_volume):
            raise ShelfCapacityError(product.sku, amount)
        self._add_lot(product, amount, received_at)

    def take(self, sku: str, quantity: int) -> None:
        """Raftan mal düşer. Önce en eski giriş gider.

        Hangi rafın seçileceği toplama stratejisindedir. Bu metot yalnızca
        seçilmiş raftaki fiziksel düşümü yapar.
        """

        amount = _positive_int(quantity, "miktar")
        if self._quantity_of(sku) < amount:
            raise ValueError(f"{self._shelf_id} rafında {sku} yetersiz")
        remaining = amount
        for lot in sorted(self._lots, key=lambda item: item.received_at):
            if lot.sku != sku or remaining == 0:
                continue
            used = min(lot.quantity, remaining)
            lot.quantity -= used
            remaining -= used
        self._lots = [lot for lot in self._lots if lot.quantity > 0]

    def stocks(self) -> tuple[ShelfStock, ...]:
        """SKU başına tek satır. Sıra sözü yoktur; en eski giriş tarihi yazılır."""

        grouped: dict[str, list[_Lot]] = {}
        for lot in self._lots:
            grouped.setdefault(lot.sku, []).append(lot)
        return tuple(
            ShelfStock(
                sku=sku,
                shelf_id=self._shelf_id,
                quantity=sum(lot.quantity for lot in lots),
                received_at=min(lot.received_at for lot in lots),
                aisle=self._aisle,
                bay=self._bay,
            )
            for sku, lots in grouped.items()
        )

    def _fits(self, extra_weight: float, extra_volume: float) -> bool:
        weight_ok = self.used_weight_kg + extra_weight <= self._max_weight_kg + _EPS
        volume_ok = self.used_volume_m3 + extra_volume <= self._max_volume_m3 + _EPS
        return weight_ok and volume_ok

    def _add_lot(self, product: Product, quantity: int, received_at: datetime) -> None:
        self._lots.append(
            _Lot(
                sku=product.sku,
                quantity=quantity,
                unit_weight_kg=product.unit_weight_kg,
                unit_volume_m3=product.unit_volume_m3,
                received_at=received_at,
            )
        )

    def _quantity_of(self, sku: str) -> int:
        return sum(lot.quantity for lot in self._lots if lot.sku == sku)
