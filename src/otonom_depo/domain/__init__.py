"""Adım 1 çekirdek modeli: ürün, raf, depo ve sipariş."""

from otonom_depo.domain.order import Order, OrderBuilder
from otonom_depo.domain.product import (
    ColdChainProduct,
    FragileProduct,
    Product,
    ProductFactory,
    ProductSpec,
    StandardProduct,
)
from otonom_depo.domain.seed import build_demo_order, load_demo_warehouse
from otonom_depo.domain.shelf import Shelf
from otonom_depo.domain.warehouse import Warehouse

__all__ = [
    "ColdChainProduct",
    "FragileProduct",
    "Order",
    "OrderBuilder",
    "Product",
    "ProductFactory",
    "ProductSpec",
    "Shelf",
    "StandardProduct",
    "Warehouse",
    "build_demo_order",
    "load_demo_warehouse",
]
