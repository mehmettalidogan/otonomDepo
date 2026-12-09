"""Sipariş sözleşmesi.

Somut Order ve kurulum (Builder) Adım 1'de, durum sınıfları Adım 3'te yazılır.
Bu arayüz o iki adımın birbirine bağlandığı yerdir.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from otonom_depo.contracts.enums import OrderStatus
from otonom_depo.contracts.types import Address, OrderLine


class IOrder(ABC):
    """Ekrana yazmayan sipariş sınırı. Durum değişince hata veya yeni durum üretir."""

    @property
    @abstractmethod
    def order_id(self) -> str:
        """Siparişin benzersiz kimliği."""

    @property
    @abstractmethod
    def status(self) -> OrderStatus:
        """Güncel durum."""

    @property
    @abstractmethod
    def lines(self) -> Sequence[OrderLine]:
        """Kalemler. Dönen dizi dışarıdan değiştirilemez; tuple kullanın."""

    @property
    @abstractmethod
    def destination(self) -> Address:
        """Teslimat adresi."""

    @abstractmethod
    def request_transition(self, target: OrderStatus) -> None:
        """Hedef duruma geçiş ister.

        Kararı Adım 3'teki OrderState sınıfları verir. Geçersiz geçişte
        InvalidOrderTransitionError fırlatılır. Sözleşmede kilitli kurallar:

        - SHIPPED durumundan çıkılmaz; iptal de edilemez.
        - CANCELLED durumundan çıkılmaz.
        - İleri yol tek adımdır: PENDING, PICKING, PACKED, SHIPPED.
        - Bu siparişin rezervasyonu yokken PACKED olunamaz.
        """
