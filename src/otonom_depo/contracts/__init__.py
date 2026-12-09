"""Adım 0 ortak sözleşmesi.

Ekibin geri kalanı somut depo sınıfları gelmeden bu tipleri sahte nesnelerle kullanır.
"""

from otonom_depo.contracts.enums import HandlingProfile, OrderStatus
from otonom_depo.contracts.exceptions import (
    InvalidOrderTransitionError,
    OutOfStockException,
    ShelfCapacityError,
    ShippingRejectedError,
    UnknownReservationError,
)
from otonom_depo.contracts.i_inventory_service import IInventoryService
from otonom_depo.contracts.i_order import IOrder
from otonom_depo.contracts.i_shipping_provider import IShippingProvider
from otonom_depo.contracts.i_stock_observer import IStockObserver
from otonom_depo.contracts.types import Address, OrderLine, ShelfStock, Shipment, StockAlert

__all__ = [
    "Address",
    "HandlingProfile",
    "IInventoryService",
    "IOrder",
    "IShippingProvider",
    "IStockObserver",
    "InvalidOrderTransitionError",
    "OrderLine",
    "OrderStatus",
    "OutOfStockException",
    "ShelfCapacityError",
    "ShelfStock",
    "Shipment",
    "ShippingRejectedError",
    "StockAlert",
    "UnknownReservationError",
]
