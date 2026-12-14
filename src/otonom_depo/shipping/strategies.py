"""Kargo firması seçim stratejileri (Strategy kalıbı, Adım 4)."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
import math

from otonom_depo.contracts import IOrder, IShippingProvider, ShippingRejectedError


class IShippingStrategy(ABC):
    """Siparişe uygun taşıyıcıyı `IShippingProvider` adayları arasından seçer."""

    __slots__ = ()

    @property
    @abstractmethod
    def name(self) -> str:
        """Simülasyonda gösterilecek strateji adı."""

    @abstractmethod
    def select(self, order: IOrder, providers: Sequence[IShippingProvider]) -> IShippingProvider:
        """Uygun taşıyıcıyı döndürür; hiçbiri uygun değilse `ShippingRejectedError` fırlatır."""


def _eligible_providers(
    order: IOrder,
    providers: Sequence[IShippingProvider],
) -> list[tuple[int, IShippingProvider]]:
    if not isinstance(order, IOrder):
        raise ValueError("sipariş IOrder olmalı")
    candidates = tuple(providers)
    if any(not isinstance(provider, IShippingProvider) for provider in candidates):
        raise ValueError("taşıyıcılar IShippingProvider olmalı")
    eligible = [(idx, provider) for idx, provider in enumerate(candidates) if provider.can_ship(order)]
    if not eligible:
        raise ShippingRejectedError("Uygun taşıyıcı yok", order.order_id)
    return eligible


def _provider_cost(provider: IShippingProvider, order: IOrder) -> float:
    estimate_cost = getattr(provider, "estimate_cost", None)
    if not callable(estimate_cost):
        return float("inf")
    value = estimate_cost(order)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value):
        return float("inf")
    return float(value)


def _provider_eta(provider: IShippingProvider) -> float:
    eta = getattr(provider, "estimated_days", None)
    if isinstance(eta, bool) or not isinstance(eta, (int, float)) or math.isnan(eta):
        return float("inf")
    return float(eta)


class LowestCostShippingStrategy(IShippingStrategy):
    """Siparişi taşıyabilen firmalar arasından en düşük maliyetliyi seçer.

    Eşitlikte sıralama anahtarı: (maliyet, tahmini_gün, carrier_name, liste_indeksi).
    Maliyet/süre bilgisi sunmayan minimal sağlayıcılar `inf` kabul edilir ve
    bilinen tarifeli firmaların gerisinde kalır.
    """

    __slots__ = ()

    @property
    def name(self) -> str:
        return "En düşük maliyet"

    def select(self, order: IOrder, providers: Sequence[IShippingProvider]) -> IShippingProvider:
        eligible = _eligible_providers(order, providers)
        _, selected = min(
            eligible,
            key=lambda item: (
                _provider_cost(item[1], order),
                _provider_eta(item[1]),
                item[1].carrier_name,
                item[0],
            ),
        )
        return selected


class FastestShippingStrategy(IShippingStrategy):
    """Siparişi taşıyabilen firmalar arasından en kısa teslimat süresini seçer.

    Eşitlikte sıralama anahtarı: (tahmini_gün, maliyet, carrier_name, liste_indeksi).
    Süre/maliyet bilgisi sunmayan minimal sağlayıcılar `inf` kabul edilir.
    """

    __slots__ = ()

    @property
    def name(self) -> str:
        return "En hızlı teslimat"

    def select(self, order: IOrder, providers: Sequence[IShippingProvider]) -> IShippingProvider:
        eligible = _eligible_providers(order, providers)
        _, selected = min(
            eligible,
            key=lambda item: (
                _provider_eta(item[1]),
                _provider_cost(item[1], order),
                item[1].carrier_name,
                item[0],
            ),
        )
        return selected


class PreferredCarrierStrategy(IShippingStrategy):
    """Sözleşmeli/öncelikli taşıyıcı listesi sırasına göre ilk uygun firmayı seçer."""

    __slots__ = ("_preferred_names", "_fallback_to_first")

    def __init__(
        self,
        preferred_names: Sequence[str],
        *,
        fallback_to_first: bool = True,
    ) -> None:
        cleaned: list[str] = []
        for item in preferred_names:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("öncelikli taşıyıcı adı boş olamaz")
            cleaned.append(item.strip().casefold())
        if not cleaned:
            raise ValueError("en az bir öncelikli taşıyıcı adı gerekli")
        if type(fallback_to_first) is not bool:
            raise ValueError("fallback_to_first bool olmalı")
        self._preferred_names = tuple(cleaned)
        self._fallback_to_first = fallback_to_first

    @property
    def name(self) -> str:
        return "Öncelikli taşıyıcı"

    @property
    def preferred_names(self) -> tuple[str, ...]:
        return self._preferred_names

    def select(self, order: IOrder, providers: Sequence[IShippingProvider]) -> IShippingProvider:
        eligible = _eligible_providers(order, providers)
        for preferred in self._preferred_names:
            for _, provider in eligible:
                if provider.carrier_name.strip().casefold() == preferred:
                    return provider
        if self._fallback_to_first:
            return eligible[0][1]
        raise ShippingRejectedError("Öncelikli taşıyıcı uygun değil", order.order_id)
