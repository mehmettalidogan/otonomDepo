"""Sipariş ve onu kuran builder.

Geçiş kararını Adım 3'teki durum sınıfları (State kalıbı) verir. Order isteği
o anki durum nesnesine iletir; kendisi `if` zinciriyle durum sormaz.
"""

from collections.abc import Sequence

from otonom_depo.contracts import (
    Address,
    IOrder,
    OrderLine,
    OrderStatus,
)
from otonom_depo.domain.product import Product
from otonom_depo.states import IOrderState, initial_state


class Order(IOrder):
    """Kalemleri kurulurken dondurulmuş sipariş. Ekrana yazmaz."""

    __slots__ = (
        "_order_id",
        "_destination",
        "_lines",
        "_state",
        "_reservation_id",
        "_reservation_committed",
    )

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
        self._state: IOrderState = initial_state()
        self._reservation_id: str | None = None
        self._reservation_committed: bool = False

    @property
    def order_id(self) -> str:
        return self._order_id

    @property
    def status(self) -> OrderStatus:
        return self._state.status

    @property
    def state(self) -> IOrderState:
        """O anki durum nesnesi. Değiştirmek için request_transition kullanılır."""

        return self._state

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

    @property
    def reservation_committed(self) -> bool:
        """Bağlı rezervasyonun fiziksel stoktan kesin düşülüp düşülmediği."""

        return self._reservation_committed

    def bind_reservation(self, reservation_id: str) -> None:
        """Adım 2 rezervasyonu bu siparişe bağlar. İkinci kez bağlanamaz."""

        if not self._state.accepts_reservation:
            raise ValueError("rezervasyon bu durumda bağlanamaz")
        if not isinstance(reservation_id, str) or not reservation_id.strip():
            raise ValueError("rezervasyon kimliği boş olamaz")
        if self._reservation_id is not None:
            raise ValueError("rezervasyon zaten bağlı")
        self._reservation_id = reservation_id.strip()
        self._reservation_committed = False

    def mark_reservation_committed(self) -> None:
        """Bağlı rezervasyonun kesin stok düşümüne çevrildiğini işaretler."""

        if self._reservation_id is None:
            raise ValueError("bağlı rezervasyon olmadan kesin düşüm işaretlenemez")
        self._reservation_committed = True

    def clear_reservation(self) -> None:
        """Henüz kesinleştirilmemiş rezervasyon bağını geri alır."""

        if self._reservation_committed:
            raise ValueError("kesinleşmiş rezervasyon temizlenemez")
        if not self._state.accepts_reservation:
            raise ValueError("rezervasyon bu durumda temizlenemez")
        self._reservation_id = None
        self._reservation_committed = False

    def can_transition(self, target: OrderStatus) -> bool:
        """Güncel durumdan hedef duruma geçişin izinli olup olmadığını döndürür."""

        return self._state.can_transition(self, target)

    def request_transition(self, target: OrderStatus) -> None:
        """Kararı o anki durum nesnesi verir. Geçersizse durum değişmez."""

        self._state = self._state.handle(self, target)
        if self._state.status is OrderStatus.CANCELLED:
            self._reservation_id = None
            self._reservation_committed = False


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
