"""Kargo firması sözleşmesi. Seçim kuralı Adım 4'te ShippingStrategy olur."""

from abc import ABC, abstractmethod

from otonom_depo.contracts.i_order import IOrder
from otonom_depo.contracts.types import Shipment


class IShippingProvider(ABC):
    """Tek bir taşıyıcı. Facade firma seçerken if-else kurmaz, stratejiye sorar."""

    @property
    @abstractmethod
    def carrier_name(self) -> str:
        """Firmanın görünen adı."""

    @abstractmethod
    def can_ship(self, order: IOrder) -> bool:
        """Bu firma siparişin profilini, ağırlığını ve adresini kabul ediyor mu.

        Ürün alt sınıfına göre dal budanmaz. Kalemlerdeki HandlingProfile okunur.
        """

    @abstractmethod
    def create_shipment(self, order: IOrder) -> Shipment:
        """Sevkiyat kaydı açar.

        can_ship yanlışken çağrılırsa ShippingRejectedError fırlatılır.
        """
