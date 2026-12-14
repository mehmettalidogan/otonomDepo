"""Adım 4.1 kargo sağlayıcıları ve seçim stratejileri birim testleri."""

import unittest

from otonom_depo.contracts import (
    Address,
    HandlingProfile,
    IOrder,
    IShippingProvider,
    Shipment,
    ShippingRejectedError,
)
from otonom_depo.domain import (
    OrderBuilder,
    ProductFactory,
    ProductSpec,
    build_demo_order,
    load_demo_warehouse,
)
from otonom_depo.shipping import (
    BaseCarrier,
    ColdChainLogisticsProvider,
    FastestShippingStrategy,
    FragileExpressProvider,
    IShippingStrategy,
    LowestCostShippingStrategy,
    PreferredCarrierStrategy,
    StandardCargoProvider,
)


def _address(city: str = "Ankara") -> Address:
    return Address(city, "Çankaya", "Atatürk Bulvarı No:10")


def _order_with(
    profile: HandlingProfile,
    *,
    quantity: int = 1,
    weight: float = 1.0,
    volume: float = 0.01,
    city: str = "Ankara",
    order_id: str = "ORD-SHIP",
) -> IOrder:
    product = ProductFactory().create(ProductSpec("SKU-X", "Test", weight, volume, profile))
    return (
        OrderBuilder()
        .with_id(order_id)
        .ship_to(_address(city))
        .add_item(product, quantity)
        .build()
    )


class _MinimalFakeCarrier(IShippingProvider):
    """Yalnızca IShippingProvider sözleşmesini uygulayan minimal taşıyıcı."""

    def __init__(self, name: str, *, accepts: bool = True) -> None:
        self._name = name
        self._accepts = accepts

    @property
    def carrier_name(self) -> str:
        return self._name

    def can_ship(self, order: IOrder) -> bool:
        return self._accepts

    def create_shipment(self, order: IOrder) -> Shipment:
        if not self.can_ship(order):
            raise ShippingRejectedError(self._name, order.order_id)
        return Shipment("SHP-FAKE", order.order_id, self._name, "TRK-FAKE")


class TestShippingProviders(unittest.TestCase):
    def test_profiles_determine_carrier_eligibility(self) -> None:
        standard_carrier = StandardCargoProvider()
        fragile_carrier = FragileExpressProvider()
        cold_carrier = ColdChainLogisticsProvider()

        std_order = _order_with(HandlingProfile.STANDARD)
        fragile_order = _order_with(HandlingProfile.FRAGILE)
        cold_order = _order_with(HandlingProfile.COLD_CHAIN)

        self.assertTrue(standard_carrier.can_ship(std_order))
        self.assertFalse(standard_carrier.can_ship(fragile_order))
        self.assertFalse(standard_carrier.can_ship(cold_order))

        self.assertTrue(fragile_carrier.can_ship(std_order))
        self.assertTrue(fragile_carrier.can_ship(fragile_order))
        self.assertFalse(fragile_carrier.can_ship(cold_order))

        self.assertTrue(cold_carrier.can_ship(std_order))
        self.assertTrue(cold_carrier.can_ship(fragile_order))
        self.assertTrue(cold_carrier.can_ship(cold_order))

    def test_weight_volume_and_city_limits_are_enforced(self) -> None:
        regional = StandardCargoProvider(
            max_weight_kg=5.0,
            max_volume_m3=0.05,
            supported_cities=("Ankara", "İzmir"),
        )
        self.assertTrue(regional.can_ship(_order_with(HandlingProfile.STANDARD, quantity=5, weight=1.0, volume=0.01, city="ankara")))
        self.assertFalse(regional.can_ship(_order_with(HandlingProfile.STANDARD, quantity=6, weight=1.0, volume=0.005, city="Ankara")))
        self.assertFalse(regional.can_ship(_order_with(HandlingProfile.STANDARD, quantity=2, weight=1.0, volume=0.03, city="Ankara")))
        self.assertFalse(regional.can_ship(_order_with(HandlingProfile.STANDARD, quantity=1, weight=1.0, volume=0.01, city="İstanbul")))

    def test_create_shipment_rejects_ineligible_order_and_generates_unique_tracking(self) -> None:
        standard_carrier = StandardCargoProvider()
        fragile_order = _order_with(HandlingProfile.FRAGILE)
        with self.assertRaises(ShippingRejectedError) as caught:
            standard_carrier.create_shipment(fragile_order)
        self.assertEqual(caught.exception.carrier_name, standard_carrier.carrier_name)
        self.assertEqual(caught.exception.order_id, fragile_order.order_id)

        std_order = _order_with(HandlingProfile.STANDARD)
        s1 = standard_carrier.create_shipment(std_order)
        s2 = standard_carrier.create_shipment(std_order)
        self.assertEqual(s1.order_id, std_order.order_id)
        self.assertEqual(s1.carrier_name, standard_carrier.carrier_name)
        self.assertTrue(s1.tracking_code.startswith("TRK-"))
        self.assertNotEqual(s1.tracking_code, s2.tracking_code)
        self.assertNotEqual(s1.shipment_id, s2.shipment_id)


class TestShippingStrategies(unittest.TestCase):
    def test_interface_cannot_be_instantiated(self) -> None:
        with self.assertRaises(TypeError):
            IShippingStrategy()

    def test_lowest_cost_and_fastest_diverge_on_demo_order(self) -> None:
        warehouse = load_demo_warehouse()
        demo_order = build_demo_order(warehouse)
        providers = (
            StandardCargoProvider(),
            FragileExpressProvider(),
            ColdChainLogisticsProvider(),
        )
        cheapest = LowestCostShippingStrategy().select(demo_order, providers)
        fastest = FastestShippingStrategy().select(demo_order, providers)
        self.assertIsInstance(cheapest, FragileExpressProvider)
        self.assertIsInstance(fastest, ColdChainLogisticsProvider)

    def test_standard_order_picks_standard_as_cheapest_and_cold_as_fastest(self) -> None:
        order = _order_with(HandlingProfile.STANDARD, quantity=2)
        providers = (
            ColdChainLogisticsProvider(),
            FragileExpressProvider(),
            StandardCargoProvider(),
        )
        self.assertIsInstance(LowestCostShippingStrategy().select(order, providers), StandardCargoProvider)
        self.assertIsInstance(FastestShippingStrategy().select(order, providers), ColdChainLogisticsProvider)

    def test_tie_break_rules_are_deterministic(self) -> None:
        order = _order_with(HandlingProfile.STANDARD, quantity=1, weight=1.0, volume=0.01)

        # Eşit maliyet: daha kısa ETA kazanır
        slow = BaseCarrier(
            "Alfa Kargo",
            supported_profiles=(HandlingProfile.STANDARD,),
            max_weight_kg=20,
            max_volume_m3=0.5,
            base_fee=50,
            per_kg_fee=10,
            estimated_days=3,
        )
        fast_same_cost = BaseCarrier(
            "Zeta Kargo",
            supported_profiles=(HandlingProfile.STANDARD,),
            max_weight_kg=20,
            max_volume_m3=0.5,
            base_fee=50,
            per_kg_fee=10,
            estimated_days=1,
        )
        self.assertIs(
            LowestCostShippingStrategy().select(order, (slow, fast_same_cost)),
            fast_same_cost,
        )

        # Eşit ETA: daha ucuz olan kazanır
        expensive_fast = BaseCarrier(
            "Alfa Ekspres",
            supported_profiles=(HandlingProfile.STANDARD,),
            max_weight_kg=20,
            max_volume_m3=0.5,
            base_fee=90,
            per_kg_fee=10,
            estimated_days=1,
        )
        self.assertIs(
            FastestShippingStrategy().select(order, (expensive_fast, fast_same_cost)),
            fast_same_cost,
        )

        # Hem maliyet hem ETA eşitse alfabetik carrier_name kazanır
        beta = BaseCarrier(
            "Beta Kargo",
            supported_profiles=(HandlingProfile.STANDARD,),
            max_weight_kg=20,
            max_volume_m3=0.5,
            base_fee=50,
            per_kg_fee=10,
            estimated_days=2,
        )
        alpha = BaseCarrier(
            "Alfa Kargo",
            supported_profiles=(HandlingProfile.STANDARD,),
            max_weight_kg=20,
            max_volume_m3=0.5,
            base_fee=50,
            per_kg_fee=10,
            estimated_days=2,
        )
        self.assertIs(LowestCostShippingStrategy().select(order, (beta, alpha)), alpha)
        self.assertIs(FastestShippingStrategy().select(order, (beta, alpha)), alpha)

    def test_minimal_fake_provider_does_not_beat_known_cost_or_eta(self) -> None:
        order = _order_with(HandlingProfile.STANDARD)
        fake = _MinimalFakeCarrier("AAA Bilinmeyen Fake")
        real = ColdChainLogisticsProvider()
        self.assertIs(LowestCostShippingStrategy().select(order, (fake, real)), real)
        self.assertIs(FastestShippingStrategy().select(order, (fake, real)), real)

        # Yalnızca minimal fake varsa isim sırasına göre deterministik seçim yapılır
        fake_b = _MinimalFakeCarrier("B-Fake")
        fake_a = _MinimalFakeCarrier("A-Fake")
        self.assertIs(LowestCostShippingStrategy().select(order, (fake_b, fake_a)), fake_a)

    def test_preferred_carrier_strategy_with_and_without_fallback(self) -> None:
        fragile_order = _order_with(HandlingProfile.FRAGILE)
        providers = (
            StandardCargoProvider(),
            FragileExpressProvider(),
            ColdChainLogisticsProvider(),
        )
        strategy = PreferredCarrierStrategy(("Standart Kargo", "Soğuk Zincir Lojistik"))
        self.assertIsInstance(strategy.select(fragile_order, providers), ColdChainLogisticsProvider)

        only_standard_pref = PreferredCarrierStrategy(("Standart Kargo",), fallback_to_first=True)
        self.assertIsInstance(only_standard_pref.select(fragile_order, providers), FragileExpressProvider)

        strict_pref = PreferredCarrierStrategy(("Standart Kargo",), fallback_to_first=False)
        with self.assertRaises(ShippingRejectedError):
            strict_pref.select(fragile_order, providers)

    def test_raises_when_no_provider_can_ship_or_empty(self) -> None:
        cold_order = _order_with(HandlingProfile.COLD_CHAIN)
        with self.assertRaises(ShippingRejectedError):
            LowestCostShippingStrategy().select(cold_order, (StandardCargoProvider(), FragileExpressProvider()))
        with self.assertRaises(ShippingRejectedError):
            LowestCostShippingStrategy().select(cold_order, ())

    def test_rejects_invalid_arguments(self) -> None:
        order = _order_with(HandlingProfile.STANDARD)
        with self.assertRaises(ValueError):
            LowestCostShippingStrategy().select("not-an-order", (StandardCargoProvider(),))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            LowestCostShippingStrategy().select(order, ("not-a-provider",))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            PreferredCarrierStrategy(())


if __name__ == "__main__":
    unittest.main()
