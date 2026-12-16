"""Kritik stok gözlemcileri ve otomatik tedarik emri modeli."""

from collections.abc import Sequence
from dataclasses import dataclass

from otonom_depo.contracts import IInventoryService, IStockObserver, StockAlert


def _text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} boş olamaz")
    return value.strip()


def _positive_int(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} pozitif tam sayı olmalı")
    return value


def _non_negative_int(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} negatif olamaz")
    return value


@dataclass(frozen=True, slots=True)
class SupplyOrder:
    """Kritik stok eşiği altına inildiğinde oluşturulan tedarik emri."""

    supply_order_id: str
    sku: str
    ordered_quantity: int
    available_quantity: int
    threshold: int

    def __post_init__(self) -> None:
        if not isinstance(self.supply_order_id, str) or not self.supply_order_id.strip():
            raise ValueError("tedarik emri kimliği boş olamaz")
        _text(self.sku, "sku")
        _positive_int(self.ordered_quantity, "sipariş miktarı")
        _non_negative_int(self.available_quantity, "uygun miktar")
        _non_negative_int(self.threshold, "eşik")


class AutoRestockObserver(IStockObserver):
    """Kritik stok olaylarını yakalayıp otomatik tedarik emri üreten gözlemci.

    Ekrana yazmaz. Oluşturulan tedarik emirlerini bellekte saklar; isteğe bağlı
    olarak bağlı stok servisine anında mal kabulü (`receive_stock`) de yapabilir.
    """

    __slots__ = ("_default_order_quantity", "_inventory", "_alerts", "_orders", "_sequence")

    def __init__(
        self,
        default_order_quantity: int | None = None,
        inventory: IInventoryService | None = None,
    ) -> None:
        if default_order_quantity is not None:
            _positive_int(default_order_quantity, "varsayılan tedarik miktarı")
        if inventory is not None and not isinstance(inventory, IInventoryService):
            raise ValueError("stok servisi IInventoryService olmalı")
        self._default_order_quantity = default_order_quantity
        self._inventory = inventory
        self._alerts: list[StockAlert] = []
        self._orders: list[SupplyOrder] = []
        self._sequence = 0

    @property
    def alerts(self) -> tuple[StockAlert, ...]:
        """Alınan kritik stok uyarılarının değişmez kopyası."""

        return tuple(self._alerts)

    @property
    def orders(self) -> tuple[SupplyOrder, ...]:
        """Üretilen otomatik tedarik emirlerinin değişmez kopyası."""

        return tuple(self._orders)

    def load_history(self, alerts: Sequence[StockAlert], orders: Sequence[SupplyOrder]) -> None:
        """Kayıttaki uyarı ve tedarik emirlerini mal kabulü yapmadan geri yükler."""

        if self._alerts or self._orders:
            raise ValueError("tedarik geçmişi dolu")
        if any(not isinstance(alert, StockAlert) for alert in alerts):
            raise ValueError("uyarı StockAlert olmalı")
        if any(not isinstance(order, SupplyOrder) for order in orders):
            raise ValueError("tedarik emri SupplyOrder olmalı")
        self._alerts.extend(alerts)
        self._orders.extend(orders)
        for order in orders:
            prefix = "SUP-"
            if order.supply_order_id.startswith(prefix) and order.supply_order_id.removeprefix(prefix).isdigit():
                self._sequence = max(self._sequence, int(order.supply_order_id.removeprefix(prefix)))

    def on_stock_critical(self, alert: StockAlert) -> None:
        """Kritik stok uyarısından tedarik emri açar."""

        if not isinstance(alert, StockAlert):
            raise ValueError("uyarı StockAlert olmalı")
        ordered_quantity = self._calculate_order_quantity(alert)
        self._sequence += 1
        supply_order = SupplyOrder(
            supply_order_id=f"SUP-{self._sequence:04d}",
            sku=alert.sku,
            ordered_quantity=ordered_quantity,
            available_quantity=alert.available_quantity,
            threshold=alert.threshold,
        )
        self._alerts.append(alert)
        if self._inventory is not None:
            self._inventory.receive_stock(supply_order.sku, supply_order.ordered_quantity)
        self._orders.append(supply_order)

    def _calculate_order_quantity(self, alert: StockAlert) -> int:
        if self._default_order_quantity is not None:
            return self._default_order_quantity
        target_level = max(alert.threshold * 2, alert.threshold + 1)
        return max(1, target_level - alert.available_quantity)
