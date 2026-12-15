"""Sipariş durum sınıfları (State kalıbı).

Her durum yalnızca kendi çıkışlarını bilir. Order hangi durumda olduğunu
`if` zinciriyle sormaz; isteği o anki durum nesnesine iletir ve dönen nesneyi
yeni durum olarak saklar. Geçersiz istekte hata fırlatılır, durum değişmez.

Adım 0'da kilitlenen kurallar:

- İleri yol tek adımdır: PENDING -> PICKING -> PACKED -> SHIPPED.
- Rezervasyonu olmayan sipariş PACKED olamaz.
- PENDING, PICKING ve PACKED iptal edilebilir.
- SHIPPED ve CANCELLED durumundan çıkılmaz.
"""

from abc import ABC, abstractmethod
from typing import Protocol

from otonom_depo.contracts import InvalidOrderTransitionError, OrderStatus


class TransitionContext(Protocol):
    """Durumun karar verirken okuduğu sipariş bilgisi.

    Order bu iki alanı taşır. Durum sınıfları somut Order'a bağlanmaz.
    """

    @property
    def order_id(self) -> str: ...

    @property
    def reservation_id(self) -> str | None: ...


class IOrderState(ABC):
    """Siparişin o anki durumu. Geçiş kararını bu nesne verir."""

    __slots__ = ()

    @property
    @abstractmethod
    def status(self) -> OrderStatus:
        """Bu durumun sözleşmedeki karşılığı."""

    @property
    def accepts_reservation(self) -> bool:
        """Bu durumdayken siparişe rezervasyon bağlanabilir mi."""

        return False

    @abstractmethod
    def handle(self, order: TransitionContext, target: OrderStatus) -> "IOrderState":
        """Hedef geçerliyse yeni durumu döndürür.

        Raises:
            InvalidOrderTransitionError: Bu durumdan hedefe gidilemiyorsa.
        """

    def can_transition(self, order: TransitionContext, target: OrderStatus) -> bool:
        """Hedef duruma geçişin yan etkisiz olarak izinli olup olmadığını döndürür."""

        return self._resolve(order, target) is not None

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> "IOrderState | None":
        """Geçiş kuralını yan etkisiz hesaplar; geçersizse None döndürür."""

        try:
            return self.handle(order, target)
        except InvalidOrderTransitionError:
            return None

    def _reject(self, order: TransitionContext, target: OrderStatus) -> InvalidOrderTransitionError:
        return InvalidOrderTransitionError(order.order_id, self.status, target)

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


class PendingState(IOrderState):
    """Sipariş alındı, toplama başlamadı."""

    __slots__ = ()

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.PENDING

    @property
    def accepts_reservation(self) -> bool:
        return True

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> IOrderState | None:
        if target is OrderStatus.PICKING:
            return PickingState()
        if target is OrderStatus.CANCELLED:
            return CancelledState()
        return None

    def handle(self, order: TransitionContext, target: OrderStatus) -> IOrderState:
        next_state = self._resolve(order, target)
        if next_state is None:
            raise self._reject(order, target)
        return next_state


class PickingState(IOrderState):
    """Ürünler raflardan toplanıyor. Paketlemeye rezervasyonla geçilir."""

    __slots__ = ()

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.PICKING

    @property
    def accepts_reservation(self) -> bool:
        return True

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> IOrderState | None:
        if target is OrderStatus.PACKED:
            if order.reservation_id is None:
                return None
            return PackedState()
        if target is OrderStatus.CANCELLED:
            return CancelledState()
        return None

    def handle(self, order: TransitionContext, target: OrderStatus) -> IOrderState:
        next_state = self._resolve(order, target)
        if next_state is None:
            raise self._reject(order, target)
        return next_state


class PackedState(IOrderState):
    """Paketlendi, kargoya verilmeyi bekliyor."""

    __slots__ = ()

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.PACKED

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> IOrderState | None:
        if target is OrderStatus.SHIPPED:
            return ShippedState()
        if target is OrderStatus.CANCELLED:
            return CancelledState()
        return None

    def handle(self, order: TransitionContext, target: OrderStatus) -> IOrderState:
        next_state = self._resolve(order, target)
        if next_state is None:
            raise self._reject(order, target)
        return next_state


class _TerminalState(IOrderState):
    """Çıkışı olmayan durum. Her isteği reddeder."""

    __slots__ = ()

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> IOrderState | None:
        return None

    def handle(self, order: TransitionContext, target: OrderStatus) -> IOrderState:
        raise self._reject(order, target)


class ShippedState(_TerminalState):
    """Kargoya verildi. İptal de edilemez."""

    __slots__ = ()

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.SHIPPED


class CancelledState(_TerminalState):
    """İptal edildi."""

    __slots__ = ()

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.CANCELLED


def initial_state() -> IOrderState:
    """Yeni kurulan siparişin başlangıç durumu."""

    return PendingState()
