"""Sipariş ve onu kuran builder.

Durum sınıfları Adım 3'te bağlanır. Buradaki bekçi yalnızca Adım 0'da
kilitlenen geçişleri uygular.
"""

from collections.abc import Sequence

from otonom_depo.contracts import (
    Address,
    IOrder,
    InvalidOrderTransitionError,
    OrderLine,
    OrderStatus,
)
from otonom_depo.domain.product import Product


class _ContractTransitionGuard:
    """Terminal durum, tek adımlı ileri yol ve paketlenmeden önce rezervasyon."""

    _FORWARD = {
        OrderStatus.PENDING: OrderStatus.PICKING,
        OrderStatus.PICKING: OrderStatus.PACKED,
        OrderStatus.PACKED: OrderStatus.SHIPPED,
    }
    _CANCELLABLE = frozenset({OrderStatus.PENDING, OrderStatus.PICKING, OrderStatus.PACKED})

    def check(
        self,
        order_id: str,
        current: OrderStatus,
        target: OrderStatus,
        has_reservation: bool,
    ) -> None:
        if target is OrderStatus.CANCELLED:
            if current not in self._CANCELLABLE:
                raise InvalidOrderTransitionError(order_id, current, target)
            return
        if self._FORWARD.get(current) is not target:
            raise InvalidOrderTransitionError(order_id, current, target)
        if target is OrderStatus.PACKED and not has_reservation:
            raise InvalidOrderTransitionError(order_id, current, target)


class Order(IOrder):
    """Kalemleri kurulurken dondurulmuş sipariş. Ekrana yazmaz."""

    __slots__ = ("_order_id", "_destination", "_lines", "_status", "_reservation_id", "_guard")

    def __init__(self, order_id: str, destination: Address, lines: Sequence[OrderLine]) -> None:
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValueError("sipariş kimliği boş olamaz")
        if not isinstance(destination, Address):
            raise ValueError("adres Address olmalı")
        stored = tuple(lines)
        if not stored or any(not isinstance(line, OrderLine) for line in stored):
            raise ValueError("siparişte en az bir kalem olmalı")
        self._order_id = order_id.strip()
        self._destination = destination
        self._lines = stored
        self._status = OrderStatus.PENDING
        self._reservation_id: str | None = None
        self._guard = _ContractTransitionGuard()

    @property
    def order_id(self) -> str:
        return self._order_id

    @property
    def status(self) -> OrderStatus:
        return self._status

    @property
    def lines(self) -> tuple[OrderLine, ...]:
        return self._lines

    @property
    def destination(self) -> Address:
        return self._destination

    @property
    def reservation_id(self) -> str | None:
        """Stok servisinin bağladığı rezervasyon. Yoksa paketlemeye geçilmez."""

        return self._reservation_id

    def bind_reservation(self, reservation_id: str) -> None:
        """Adım 2 rezervasyonu bu siparişe bağlar. İkinci kez bağlanamaz."""

        if self._status not in (OrderStatus.PENDING, OrderStatus.PICKING):
            raise ValueError("rezervasyon bu durumda bağlanamaz")
        if not isinstance(reservation_id, str) or not reservation_id.strip():
            raise ValueError("rezervasyon kimliği boş olamaz")
        if self._reservation_id is not None:
            raise ValueError("rezervasyon zaten bağlı")
        self._reservation_id = reservation_id.strip()

    def request_transition(self, target: OrderStatus) -> None:
        self._guard.check(
            self._order_id,
            self._status,
            target,
            self._reservation_id is not None,
        )
        self._status = target
        if target is OrderStatus.CANCELLED:
            self._reservation_id = None


class OrderBuilder:
    """Siparişi parça parça kurar. Kalemin taşıma profilini üründen kopyalar."""

    def __init__(self) -> None:
        self._order_id: str | None = None
        self._destination: Address | None = None
        self._lines: list[OrderLine] = []

    def with_id(self, order_id: str) -> "OrderBuilder":
        self._order_id = order_id
        return self

    def ship_to(self, destination: Address) -> "OrderBuilder":
        self._destination = destination
        return self

    def add_item(self, product: Product, quantity: int) -> "OrderBuilder":
        if not isinstance(product, Product):
            raise ValueError("kalem bir Product olmalı")
        self._lines.append(
            OrderLine(
                sku=product.sku,
                quantity=quantity,
                unit_weight_kg=product.unit_weight_kg,
                unit_volume_m3=product.unit_volume_m3,
                handling=product.handling_profile(),
            )
        )
        return self

    def build(self) -> Order:
        if self._order_id is None or self._destination is None or not self._lines:
            raise ValueError("sipariş kimliği, adres ve en az bir kalem gerekli")
        return Order(self._order_id, self._destination, self._merge(self._lines))

    @staticmethod
    def _merge(lines: Sequence[OrderLine]) -> tuple[OrderLine, ...]:
        merged: dict[str, OrderLine] = {}
        for line in lines:
            current = merged.get(line.sku)
            if current is None:
                merged[line.sku] = line
                continue
            same_product = (
                current.unit_weight_kg == line.unit_weight_kg
                and current.unit_volume_m3 == line.unit_volume_m3
                and current.handling is line.handling
            )
            if not same_product:
                raise ValueError(f"aynı sku farklı ürün: {line.sku}")
            merged[line.sku] = OrderLine(
                line.sku,
                current.quantity + line.quantity,
                line.unit_weight_kg,
                line.unit_volume_m3,
                line.handling,
            )
        return tuple(merged.values())
