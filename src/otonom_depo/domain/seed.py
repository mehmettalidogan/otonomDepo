"""Başlangıç deposu. Sonraki adımlar algoritmayı bu veri üzerinde dener."""

from datetime import datetime, timedelta, timezone

from otonom_depo.contracts import Address, HandlingProfile
from otonom_depo.domain.order import Order, OrderBuilder
from otonom_depo.domain.product import ProductFactory, ProductSpec
from otonom_depo.domain.shelf import Shelf
from otonom_depo.domain.warehouse import Warehouse

_OPENING = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def load_demo_warehouse(warehouse_id: str = "WH-ANKARA") -> Warehouse:
    """Ankara deposu: iki koridor, üç raf, üç ürün.

    SKU-SU iki rafta durur; A-01'deki parti daha eskidir.
    Böylece FIFO ve en yakın raf aynı veriyi farklı sıraya dizebilir.
    """

    factory = ProductFactory()
    products = (
        factory.create(ProductSpec("SKU-SU", "Pet şişe su", 0.5, 0.001, HandlingProfile.STANDARD)),
        factory.create(ProductSpec("SKU-VAZO", "Cam vazo", 1.2, 0.008, HandlingProfile.FRAGILE)),
        factory.create(ProductSpec("SKU-ASI", "Soğuk zincir aşı", 0.05, 0.0002, HandlingProfile.COLD_CHAIN)),
    )
    warehouse = Warehouse(warehouse_id)
    for product in products:
        warehouse.register_product(product)
    warehouse.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=50, max_volume_m3=0.2))
    warehouse.add_shelf(Shelf("A-02", "A", 2, max_weight_kg=20, max_volume_m3=0.1))
    warehouse.add_shelf(Shelf("B-01", "B", 1, max_weight_kg=10, max_volume_m3=0.05))
    warehouse.place("SKU-SU", 40, "A-01", _OPENING)
    warehouse.place("SKU-SU", 10, "A-02", _OPENING + timedelta(hours=5))
    warehouse.place("SKU-VAZO", 6, "A-02", _OPENING + timedelta(days=1))
    warehouse.place("SKU-ASI", 30, "B-01", _OPENING + timedelta(days=2))
    return warehouse


def build_demo_order(warehouse: Warehouse) -> Order:
    """Örnek sipariş: 2 su ve 1 vazo. Profil, ürünün kendi metodundan kopyalanır."""

    return (
        OrderBuilder()
        .with_id("ORD-1001")
        .ship_to(Address("Ankara", "Çankaya", "Atatürk Bulvarı No:10"))
        .add_item(warehouse.product("SKU-SU"), 2)
        .add_item(warehouse.product("SKU-VAZO"), 1)
        .build()
    )
