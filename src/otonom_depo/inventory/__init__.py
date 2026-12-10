"""Adım 2 stok yönetimi ve kritik eşik gözlemcileri."""

from otonom_depo.inventory.manager import InventoryManager
from otonom_depo.inventory.observers import AutoRestockObserver, SupplyOrder

__all__ = [
    "AutoRestockObserver",
    "InventoryManager",
    "SupplyOrder",
]
