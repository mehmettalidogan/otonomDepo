"""Ürün hiyerarşisi ve kurulum fabrikası.

Taşıma profili alt sınıfta belirlenir. Çağıran kod Fragile / ColdChain diye dallanmaz.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from otonom_depo.contracts import HandlingProfile


def _text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} boş olamaz")
    return value.strip()


def _positive_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{label} pozitif sayı olmalı")
    return float(value)


class Product(ABC):
    """Depodaki bir SKU'nun değişmez tanımı. Doğrudan kurulamaz."""

    __slots__ = ("_sku", "_name", "_unit_weight_kg", "_unit_volume_m3")

    def __init__(self, sku: str, name: str, unit_weight_kg: float, unit_volume_m3: float) -> None:
        self._sku = _text(sku, "sku")
        self._name = _text(name, "ad")
        self._unit_weight_kg = _positive_number(unit_weight_kg, "birim ağırlık")
        self._unit_volume_m3 = _positive_number(unit_volume_m3, "birim hacim")

    @property
    def sku(self) -> str:
        return self._sku

    @property
    def name(self) -> str:
        return self._name

    @property
    def unit_weight_kg(self) -> float:
        return self._unit_weight_kg

    @property
    def unit_volume_m3(self) -> float:
        return self._unit_volume_m3

    def weight_of(self, quantity: int) -> float:
        return self._unit_weight_kg * quantity

    def volume_of(self, quantity: int) -> float:
        return self._unit_volume_m3 * quantity

    @abstractmethod
    def handling_profile(self) -> HandlingProfile:
        """Kargo ve yerleşim bu metodu okur; ürün sınıfının adını sormaz."""


class StandardProduct(Product):
    """Ek taşıma koşulu olmayan ürün."""

    __slots__ = ()

    def handling_profile(self) -> HandlingProfile:
        return HandlingProfile.STANDARD


class FragileProduct(Product):
    """Kırılabilir ürün."""

    __slots__ = ()

    def handling_profile(self) -> HandlingProfile:
        return HandlingProfile.FRAGILE


class ColdChainProduct(Product):
    """Soğuk zincir gerektiren ürün."""

    __slots__ = ()

    def handling_profile(self) -> HandlingProfile:
        return HandlingProfile.COLD_CHAIN


@dataclass(frozen=True, slots=True)
class ProductSpec:
    """Fabrikanın ham girdisi. Sınıf seçimini taşımaz, yalnızca profili söyler."""

    sku: str
    name: str
    unit_weight_kg: float
    unit_volume_m3: float
    handling: HandlingProfile

    def __post_init__(self) -> None:
        if not isinstance(self.handling, HandlingProfile):
            raise ValueError("taşıma profili HandlingProfile olmalı")


class ProductFactory:
    """Profili somut ürün sınıfına çevirir. Çağıran `if` ile sınıf seçmez."""

    _KINDS: dict[HandlingProfile, type[Product]] = {
        HandlingProfile.STANDARD: StandardProduct,
        HandlingProfile.FRAGILE: FragileProduct,
        HandlingProfile.COLD_CHAIN: ColdChainProduct,
    }

    def create(self, spec: ProductSpec) -> Product:
        kind = self._KINDS[spec.handling]
        return kind(spec.sku, spec.name, spec.unit_weight_kg, spec.unit_volume_m3)
