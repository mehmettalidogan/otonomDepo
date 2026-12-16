"""Arayüz imzalarının kullandığı değişmez veri taşıyıcıları."""

from dataclasses import dataclass
from datetime import datetime

from otonom_depo.contracts.enums import HandlingProfile


def _positive_int(value: object, label: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} pozitif tam sayı olmalı")


@dataclass(frozen=True, slots=True)
class Address:
    """Teslimat adresi. Kargo sağlayıcısı siparişten bunu okur."""

    city: str
    district: str
    line: str

    def __post_init__(self) -> None:
        if not self.city.strip() or not self.district.strip() or not self.line.strip():
            raise ValueError("adres alanları boş olamaz")


@dataclass(frozen=True, slots=True)
class OrderLine:
    """Sipariş kalemi.

    Ağırlık, hacim ve taşıma profili sipariş kurulurken üründen kopyalanır.
    Kargo katmanı somut Product sınıfına bağlanmadan bu anlık görüntüyü kullanır.
    """

    sku: str
    quantity: int
    unit_weight_kg: float
    unit_volume_m3: float
    handling: HandlingProfile

    def __post_init__(self) -> None:
        if not self.sku.strip():
            raise ValueError("sku boş olamaz")
        _positive_int(self.quantity, "miktar")
        if isinstance(self.unit_weight_kg, bool) or not isinstance(self.unit_weight_kg, (int, float)):
            raise ValueError("birim ağırlık sayı olmalı")
        if isinstance(self.unit_volume_m3, bool) or not isinstance(self.unit_volume_m3, (int, float)):
            raise ValueError("birim hacim sayı olmalı")
        if self.unit_weight_kg < 0 or self.unit_volume_m3 < 0:
            raise ValueError("birim ağırlık ve hacim negatif olamaz")
        if not isinstance(self.handling, HandlingProfile):
            raise ValueError("taşıma profili HandlingProfile olmalı")


@dataclass(frozen=True, slots=True)
class ShelfStock:
    """Bir SKU'nun tek raftaki yerleşimi.

    find_stock sıra garantisi vermez. FIFO received_at'e, en yakın raf
    aisle ve bay değerine göre kendi stratejisinde sıralanır.
    """

    sku: str
    shelf_id: str
    quantity: int
    received_at: datetime
    aisle: str
    bay: int
    lot_code: str = ""
    expires_on: str | None = None
    status: str = "available"

    def __post_init__(self) -> None:
        if not self.sku.strip() or not self.shelf_id.strip() or not self.aisle.strip():
            raise ValueError("sku, raf ve koridor boş olamaz")
        _positive_int(self.quantity, "miktar")
        if self.received_at.tzinfo is None:
            raise ValueError("received_at saat dilimi taşımalı")
        _positive_int(self.bay, "raf gözü")


@dataclass(frozen=True, slots=True)
class StockAlert:
    """Kritik eşiğin altına inen stok. Gözlemci tedarik emrini bundan başlatır."""

    sku: str
    available_quantity: int
    threshold: int

    def __post_init__(self) -> None:
        if not self.sku.strip():
            raise ValueError("sku boş olamaz")
        if type(self.available_quantity) is not int or self.available_quantity < 0:
            raise ValueError("uygun miktar negatif olamaz")
        if type(self.threshold) is not int or self.threshold < 0:
            raise ValueError("eşik negatif olamaz")


@dataclass(frozen=True, slots=True)
class Shipment:
    """Oluşturulmuş sevkiyat. Simülasyon bu kaydı olaya çevirip ekrana basar."""

    shipment_id: str
    order_id: str
    carrier_name: str
    tracking_code: str

    def __post_init__(self) -> None:
        fields = (self.shipment_id, self.order_id, self.carrier_name, self.tracking_code)
        if any(not field.strip() for field in fields):
            raise ValueError("sevkiyat alanları boş olamaz")
