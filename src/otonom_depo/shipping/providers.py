"""Kargo sağlayıcıları (IShippingProvider) ve tarife tabanı (Adım 4)."""

from collections.abc import Iterable, Mapping
import math
import uuid

from otonom_depo.contracts import (
    HandlingProfile,
    IOrder,
    IShippingProvider,
    Shipment,
    ShippingRejectedError,
)

_EPS = 1e-9


def _text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} boş olamaz")
    return value.strip()


def _positive_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} pozitif sonlu sayı olmalı")
    return float(value)


def _non_negative_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} negatif olmayan sonlu sayı olmalı")
    return float(value)


def _positive_int(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} pozitif tam sayı olmalı")
    return value


class BaseCarrier(IShippingProvider):
    """Kısıt, tarife ve teslimat süresi taşıyan somut kargo firması tabanı.

    Sözleşmedeki `IShippingProvider` arayüzünü bozmadan ortak kapasite,
    taşıma profili, şehir kapsamı ve maliyet hesaplamasını sağlar.
    """

    __slots__ = (
        "_carrier_name",
        "_supported_profiles",
        "_max_weight_kg",
        "_max_volume_m3",
        "_base_fee",
        "_per_kg_fee",
        "_estimated_days",
        "_supported_cities",
        "_profile_surcharges",
    )

    def __init__(
        self,
        carrier_name: str,
        *,
        supported_profiles: Iterable[HandlingProfile],
        max_weight_kg: float,
        max_volume_m3: float,
        base_fee: float,
        per_kg_fee: float,
        estimated_days: int,
        supported_cities: Iterable[str] | None = None,
        profile_surcharges: Mapping[HandlingProfile, float] | None = None,
    ) -> None:
        self._carrier_name = _text(carrier_name, "taşıyıcı adı")
        profiles = frozenset(supported_profiles)
        if not profiles or any(not isinstance(p, HandlingProfile) for p in profiles):
            raise ValueError("en az bir geçerli HandlingProfile gerekli")
        self._supported_profiles = profiles
        self._max_weight_kg = _positive_number(max_weight_kg, "azami ağırlık")
        self._max_volume_m3 = _positive_number(max_volume_m3, "azami hacim")
        self._base_fee = _non_negative_number(base_fee, "taban ücret")
        self._per_kg_fee = _non_negative_number(per_kg_fee, "kg başı ücret")
        self._estimated_days = _positive_int(estimated_days, "tahmini teslimat günü")

        if supported_cities is None:
            self._supported_cities: frozenset[str] | None = None
        else:
            cities = frozenset(_text(city, "şehir").casefold() for city in supported_cities)
            if not cities:
                raise ValueError("şehir listesi verildiyse boş olamaz")
            self._supported_cities = cities

        surcharges: dict[HandlingProfile, float] = {}
        if profile_surcharges is not None:
            for profile, fee in profile_surcharges.items():
                if not isinstance(profile, HandlingProfile):
                    raise ValueError("ek ücret anahtarı HandlingProfile olmalı")
                surcharges[profile] = _non_negative_number(fee, "profil ek ücreti")
        self._profile_surcharges = surcharges

    @property
    def carrier_name(self) -> str:
        return self._carrier_name

    @property
    def supported_profiles(self) -> frozenset[HandlingProfile]:
        return self._supported_profiles

    @property
    def max_weight_kg(self) -> float:
        return self._max_weight_kg

    @property
    def max_volume_m3(self) -> float:
        return self._max_volume_m3

    @property
    def base_fee(self) -> float:
        return self._base_fee

    @property
    def per_kg_fee(self) -> float:
        return self._per_kg_fee

    @property
    def estimated_days(self) -> int:
        return self._estimated_days

    @property
    def supported_cities(self) -> frozenset[str] | None:
        return self._supported_cities

    @staticmethod
    def total_weight_kg(order: IOrder) -> float:
        """Sipariş kalemlerinin toplam ağırlığı (kg)."""

        return sum(line.unit_weight_kg * line.quantity for line in order.lines)

    @staticmethod
    def total_volume_m3(order: IOrder) -> float:
        """Sipariş kalemlerinin toplam hacmi (m³)."""

        return sum(line.unit_volume_m3 * line.quantity for line in order.lines)

    def can_ship(self, order: IOrder) -> bool:
        """Profil, ağırlık, hacim ve teslimat şehri uygunluğunu doğrular."""

        if not isinstance(order, IOrder):
            raise ValueError("sipariş IOrder olmalı")
        lines = tuple(order.lines)
        if not lines:
            return False
        if any(line.handling not in self._supported_profiles for line in lines):
            return False
        if self.total_weight_kg(order) > self._max_weight_kg + _EPS:
            return False
        if self.total_volume_m3(order) > self._max_volume_m3 + _EPS:
            return False
        if self._supported_cities is not None:
            city = order.destination.city.strip().casefold()
            if city not in self._supported_cities:
                return False
        return True

    def estimate_cost(self, order: IOrder) -> float:
        """Sipariş için tahmini taşıma maliyetini hesaplar."""

        if not isinstance(order, IOrder):
            raise ValueError("sipariş IOrder olmalı")
        distinct_profiles = {line.handling for line in order.lines}
        surcharge = sum(self._profile_surcharges.get(profile, 0.0) for profile in distinct_profiles)
        total = self._base_fee + self.total_weight_kg(order) * self._per_kg_fee + surcharge
        return round(total, 2)

    def create_shipment(self, order: IOrder) -> Shipment:
        """Uygun sipariş için UUID tabanlı benzersiz takip kodlu sevkiyat açar."""

        if not self.can_ship(order):
            raise ShippingRejectedError(self._carrier_name, order.order_id)
        shipment_id = f"SHP-{uuid.uuid4().hex[:12].upper()}"
        tracking_code = f"TRK-{uuid.uuid4().hex[:12].upper()}"
        return Shipment(
            shipment_id=shipment_id,
            order_id=order.order_id,
            carrier_name=self._carrier_name,
            tracking_code=tracking_code,
        )


class StandardCargoProvider(BaseCarrier):
    """Ekonomik ulusal taşıyıcı; yalnızca standart profilli ürünleri kabul eder."""

    __slots__ = ()

    def __init__(
        self,
        carrier_name: str = "Standart Kargo",
        *,
        max_weight_kg: float = 50.0,
        max_volume_m3: float = 0.5,
        base_fee: float = 45.0,
        per_kg_fee: float = 8.0,
        estimated_days: int = 3,
        supported_cities: Iterable[str] | None = None,
    ) -> None:
        super().__init__(
            carrier_name,
            supported_profiles=(HandlingProfile.STANDARD,),
            max_weight_kg=max_weight_kg,
            max_volume_m3=max_volume_m3,
            base_fee=base_fee,
            per_kg_fee=per_kg_fee,
            estimated_days=estimated_days,
            supported_cities=supported_cities,
        )


class FragileExpressProvider(BaseCarrier):
    """Kırılabilir ve standart ürünler için korumalı hızlı taşıyıcı."""

    __slots__ = ()

    def __init__(
        self,
        carrier_name: str = "Hassas Ekspres",
        *,
        max_weight_kg: float = 30.0,
        max_volume_m3: float = 0.3,
        base_fee: float = 85.0,
        per_kg_fee: float = 14.0,
        estimated_days: int = 2,
        supported_cities: Iterable[str] | None = None,
        fragile_surcharge: float = 25.0,
    ) -> None:
        super().__init__(
            carrier_name,
            supported_profiles=(HandlingProfile.STANDARD, HandlingProfile.FRAGILE),
            max_weight_kg=max_weight_kg,
            max_volume_m3=max_volume_m3,
            base_fee=base_fee,
            per_kg_fee=per_kg_fee,
            estimated_days=estimated_days,
            supported_cities=supported_cities,
            profile_surcharges={HandlingProfile.FRAGILE: fragile_surcharge},
        )


class ColdChainLogisticsProvider(BaseCarrier):
    """Isı kontrollü soğuk zincir lojistiği; tüm taşıma profillerini destekler."""

    __slots__ = ()

    def __init__(
        self,
        carrier_name: str = "Soğuk Zincir Lojistik",
        *,
        max_weight_kg: float = 25.0,
        max_volume_m3: float = 0.25,
        base_fee: float = 140.0,
        per_kg_fee: float = 22.0,
        estimated_days: int = 1,
        supported_cities: Iterable[str] | None = None,
        fragile_surcharge: float = 30.0,
        cold_chain_surcharge: float = 60.0,
    ) -> None:
        super().__init__(
            carrier_name,
            supported_profiles=(
                HandlingProfile.STANDARD,
                HandlingProfile.FRAGILE,
                HandlingProfile.COLD_CHAIN,
            ),
            max_weight_kg=max_weight_kg,
            max_volume_m3=max_volume_m3,
            base_fee=base_fee,
            per_kg_fee=per_kg_fee,
            estimated_days=estimated_days,
            supported_cities=supported_cities,
            profile_surcharges={
                HandlingProfile.FRAGILE: fragile_surcharge,
                HandlingProfile.COLD_CHAIN: cold_chain_surcharge,
            },
        )
