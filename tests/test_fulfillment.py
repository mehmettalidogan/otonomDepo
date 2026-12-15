"""Adım 4.2 FulfillmentFacade, olay şeması ve atomik toplu iade testleri."""

from collections.abc import Sequence
from datetime import datetime, timezone
import unittest

from otonom_depo.contracts import (
    Address,
    HandlingProfile,
    IOrder,
    IShippingProvider,
    IStockObserver,
    InvalidOrderTransitionError,
    OrderStatus,
    OutOfStockException,
    ShelfCapacityError,
    Shipment,
    ShippingRejectedError,
    StockAlert,
)
from otonom_depo.domain import (
    Order,
    OrderBuilder,
    ProductFactory,
    ProductSpec,
    Shelf,
    Warehouse,
    build_demo_order,
    load_demo_warehouse,
)
from otonom_depo.fulfillment import (
    FulfillmentEvent,
    FulfillmentEventType,
    FulfillmentFacade,
)
from otonom_depo.inventory import AutoRestockObserver, InventoryManager
from otonom_depo.picking import FifoStrategy, NearestShelfStrategy, PickTask, PickingPlanner
from otonom_depo.shipping import (
    ColdChainLogisticsProvider,
    FastestShippingStrategy,
    FragileExpressProvider,
    LowestCostShippingStrategy,
    PreferredCarrierStrategy,
    StandardCargoProvider,
)
from otonom_depo.states import IOrderState, ShippedState, TransitionContext

_NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)


def _address(city: str = "Ankara") -> Address:
    return Address(city, "Çankaya", "Atatürk Bulvarı No:10")


class _FlakyCreateCarrier(IShippingProvider):
    """can_ship True döner ama create_shipment aşamasında beklenmedik şekilde reddeder."""

    @property
    def carrier_name(self) -> str:
        return "Arızalı Kargo"

    def can_ship(self, order: IOrder) -> bool:
        return True

    def create_shipment(self, order: IOrder) -> Shipment:
        raise ShippingRejectedError(self.carrier_name, order.order_id)


class _NonCancellablePackedState(IOrderState):
    """PACKED durumundayken iptali reddeden gerçek IOrderState alt sınıfı."""

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.PACKED

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> IOrderState | None:
        if target is OrderStatus.SHIPPED:
            return ShippedState()
        return None

    def handle(self, order: TransitionContext, target: OrderStatus) -> IOrderState:
        next_state = self._resolve(order, target)
        if next_state is None:
            raise self._reject(order, target)
        return next_state


class _NonCancellablePickingState(IOrderState):
    """PICKING durumundan _NonCancellablePackedState durumuna geçen gerçek IOrderState."""

    @property
    def status(self) -> OrderStatus:
        return OrderStatus.PICKING

    @property
    def accepts_reservation(self) -> bool:
        return True

    def _resolve(self, order: TransitionContext, target: OrderStatus) -> IOrderState | None:
        if target is OrderStatus.PACKED and order.reservation_id is not None:
            return _NonCancellablePackedState()
        return None

    def handle(self, order: TransitionContext, target: OrderStatus) -> IOrderState:
        next_state = self._resolve(order, target)
        if next_state is None:
            raise self._reject(order, target)
        return next_state


class _CustomInitialStateOrder(Order):
    """Başlangıç durumunu yapıcı parametresiyle alan Order alt sınıfı."""

    def __init__(
        self,
        order_id: str,
        destination: Address,
        lines: Sequence[object],
        *,
        initial: IOrderState,
    ) -> None:
        super().__init__(order_id, destination, lines)  # type: ignore[arg-type]
        self._state = initial


class _CountingInventory(InventoryManager):
    """receive_stock_batch çağrı sayısını doğrulayan envanter casusu."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.receive_stock_batch_calls = 0

    def receive_stock_batch(self, items: Sequence[tuple[str, int]]) -> None:
        self.receive_stock_batch_calls += 1
        super().receive_stock_batch(items)


class _FailOnFirstPickingOrder(Order):
    """İlk PENDING -> PICKING geçişinde hata fırlatıp sonrakinde izin veren sipariş."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._fail_once = True

    def request_transition(self, target: OrderStatus) -> None:
        if target is OrderStatus.PICKING and self._fail_once:
            self._fail_once = False
            raise InvalidOrderTransitionError(self.order_id, self.status, target)
        super().request_transition(target)


class _FailingObserver(IStockObserver):
    def on_stock_critical(self, alert: StockAlert) -> None:
        raise RuntimeError("bildirim kanalı çöktü")


class _BadTypedOrder(Order):
    @property
    def reservation_committed(self) -> bool:  # type: ignore[override]
        return "yes"  # type: ignore[return-value]


class TestBatchRestockAtomicity(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = Warehouse("WH-BATCH")
        factory = ProductFactory()
        self.warehouse.register_product(
            factory.create(ProductSpec("SKU-A", "Ürün A", 2.0, 0.01, HandlingProfile.STANDARD))
        )
        self.warehouse.register_product(
            factory.create(ProductSpec("SKU-B", "Ürün B", 5.0, 0.02, HandlingProfile.STANDARD))
        )
        self.warehouse.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=10.0, max_volume_m3=1.0))
        self.inventory = InventoryManager(self.warehouse, clock=lambda: _NOW)

    def test_receive_stock_batch_is_atomic_when_second_item_exceeds_capacity(self) -> None:
        # SKU-A (2*2=4kg) tek başına sığar ama ardından SKU-B (2*5=10kg) sığmaz -> hiçbiri eklenmemeli
        with self.assertRaises(ShelfCapacityError) as caught:
            self.inventory.receive_stock_batch((("SKU-A", 2), ("SKU-B", 2)))
        self.assertEqual(caught.exception.sku, "SKU-B")
        self.assertEqual(self.warehouse.quantity_of("SKU-A"), 0)
        self.assertEqual(self.warehouse.quantity_of("SKU-B"), 0)

    def test_receive_stock_batch_places_all_items_and_does_not_trigger_restock_observer(self) -> None:
        observer = AutoRestockObserver(default_order_quantity=5)
        self.inventory.attach(observer)
        self.inventory.set_reorder_threshold("SKU-A", 10)
        self.inventory.receive_stock_batch((("SKU-A", 2), ("SKU-B", 1)))
        self.assertEqual(self.warehouse.quantity_of("SKU-A"), 2)
        self.assertEqual(self.warehouse.quantity_of("SKU-B"), 1)
        self.assertEqual(observer.alerts, ())
        self.assertEqual(observer.orders, ())


class TestFulfillmentFacade(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(self.warehouse, clock=lambda: _NOW)
        self.planner = PickingPlanner(self.inventory, FifoStrategy())
        self.providers = (
            StandardCargoProvider(),
            FragileExpressProvider(),
            ColdChainLogisticsProvider(),
        )
        self.restock = AutoRestockObserver(default_order_quantity=10, inventory=self.inventory)
        self.facade = FulfillmentFacade(
            self.inventory,
            self.planner,
            LowestCostShippingStrategy(),
            self.providers,
            restock_observer=self.restock,
            clock=lambda: _NOW,
        )

    def test_event_details_are_immutable_mapping_proxy(self) -> None:
        event = FulfillmentEvent(
            event_type=FulfillmentEventType.ORDER_RESERVED,
            occurred_at=_NOW,
            order_id="ORD-1",
            message="Rezerve edildi",
            details={"reservation_id": "RSV-0001"},
        )
        with self.assertRaises(TypeError):
            event.details["reservation_id"] = "MUTATED"  # type: ignore[index]

    def test_fulfill_demo_order_end_to_end(self) -> None:
        order = build_demo_order(self.warehouse)
        result = self.facade.fulfill(order)

        self.assertEqual(result.order_id, "ORD-1001")
        self.assertIs(result.status, OrderStatus.SHIPPED)
        self.assertIs(order.status, OrderStatus.SHIPPED)
        self.assertTrue(order.reservation_committed)
        self.assertIsNotNone(result.shipment)
        assert result.shipment is not None
        self.assertEqual(result.shipment.carrier_name, "Hassas Ekspres")
        self.assertEqual(
            result.pick_tasks,
            (PickTask("SKU-SU", "A-01", 2), PickTask("SKU-VAZO", "A-02", 1)),
        )
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 48)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 5)

        event_types = [e.event_type for e in result.events]
        self.assertEqual(
            event_types,
            [
                FulfillmentEventType.ORDER_RESERVED,
                FulfillmentEventType.ORDER_STATUS_CHANGED,
                FulfillmentEventType.PICK_PLAN_CREATED,
                FulfillmentEventType.STOCK_COMMITTED,
                FulfillmentEventType.ORDER_STATUS_CHANGED,
                FulfillmentEventType.SHIPMENT_CREATED,
                FulfillmentEventType.ORDER_STATUS_CHANGED,
            ],
        )

    def test_critical_stock_and_auto_restock_events_are_recorded_without_printing(self) -> None:
        self.inventory.set_reorder_threshold("SKU-VAZO", 5)
        order = (
            OrderBuilder()
            .with_id("ORD-CRIT")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-VAZO"), 2)
            .build()
        )
        result = self.facade.fulfill(order)
        event_types = [e.event_type for e in result.events]
        self.assertIn(FulfillmentEventType.STOCK_CRITICAL, event_types)
        self.assertIn(FulfillmentEventType.RESTOCK_ORDERED, event_types)
        self.assertEqual(len(self.restock.orders), 1)
        # 6 - 2 = 4 (< 5 eşiği) -> AutoRestockObserver 10 adet tedarik eder -> 14
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 14)

    def test_out_of_stock_on_reserve_leaves_order_pending_and_no_partial_lock(self) -> None:
        order = (
            OrderBuilder()
            .with_id("ORD-OOS")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-SU"), 5)
            .add_item(self.warehouse.product("SKU-VAZO"), 99)
            .build()
        )
        with self.assertRaises(OutOfStockException):
            self.facade.fulfill(order)
        self.assertIs(order.status, OrderStatus.PENDING)
        self.assertIsNone(order.reservation_id)
        self.assertEqual(self.inventory.reserved_quantity("SKU-SU"), 0)
        self.assertEqual(self.facade.events[-1].event_type, FulfillmentEventType.FULFILLMENT_FAILED)

    def test_precommit_carrier_rejection_keeps_picking_and_allows_idempotent_retry(self) -> None:
        # Yalnızca standart kargo varken soğuk zincir siparişi ön-seçimde reddedilir
        facade = FulfillmentFacade(
            self.inventory,
            PickingPlanner(self.inventory, FifoStrategy()),
            LowestCostShippingStrategy(),
            (StandardCargoProvider(), ColdChainLogisticsProvider()),
            clock=lambda: _NOW,
        )
        # Önce katı bir tercih stratejisiyle soğuk zincir siparişi başarısız olsun
        facade.use_shipping_strategy(PreferredCarrierStrategy(("Standart Kargo",), fallback_to_first=False))
        cold_order = (
            OrderBuilder()
            .with_id("ORD-COLD")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-ASI"), 3)
            .build()
        )

        with self.assertRaises(ShippingRejectedError):
            facade.fulfill(cold_order)

        # Sipariş PICKING kalır, rezervasyon korunur ve fiziksel stok düşülmez
        self.assertIs(cold_order.status, OrderStatus.PICKING)
        first_reservation_id = cold_order.reservation_id
        self.assertIsNotNone(first_reservation_id)
        self.assertFalse(cold_order.reservation_committed)
        self.assertEqual(self.warehouse.quantity_of("SKU-ASI"), 30)
        self.assertEqual(self.inventory.available_quantity("SKU-ASI"), 27)
        self.assertEqual(self.inventory.reserved_quantity("SKU-ASI"), 3)

        # Strateji düzeltilip ikinci kez fulfill çağrıldığında ikinci rezervasyon açılmadan tamamlanır
        facade.use_shipping_strategy(LowestCostShippingStrategy())
        resumed = facade.fulfill(cold_order)
        self.assertIs(resumed.status, OrderStatus.SHIPPED)
        self.assertIsNotNone(resumed.shipment)
        assert resumed.shipment is not None
        self.assertEqual(resumed.shipment.carrier_name, "Soğuk Zincir Lojistik")
        self.assertEqual(self.warehouse.quantity_of("SKU-ASI"), 27)
        self.assertEqual(self.inventory.reserved_quantity("SKU-ASI"), 0)
        # Yeniden denemede ORDER_RESERVED tekrar yayınlanmamış olmalı
        self.assertNotIn(
            FulfillmentEventType.ORDER_RESERVED,
            [e.event_type for e in resumed.events],
        )

    def test_unexpected_reject_after_pack_leaves_packed_and_supports_ship_retry_or_cancel_restock(self) -> None:
        flaky = _FlakyCreateCarrier()
        facade = FulfillmentFacade(
            self.inventory,
            PickingPlanner(self.inventory, FifoStrategy()),
            PreferredCarrierStrategy(("Arızalı Kargo",), fallback_to_first=False),
            (flaky, StandardCargoProvider()),
            restock_observer=self.restock,
            clock=lambda: _NOW,
        )
        order_retry = (
            OrderBuilder()
            .with_id("ORD-RETRY-SHIP")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-SU"), 4)
            .build()
        )

        with self.assertRaises(ShippingRejectedError):
            facade.fulfill(order_retry)

        self.assertIs(order_retry.status, OrderStatus.PACKED)
        self.assertTrue(order_retry.reservation_committed)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), 46)
        self.assertEqual(
            facade.events[-1].event_type,
            FulfillmentEventType.SHIPMENT_REJECTED_AFTER_PACK,
        )

        # Başka strateji ile ship() çağrısı siparişi tamamlar
        shipment = facade.ship(order_retry, strategy=LowestCostShippingStrategy())
        self.assertEqual(shipment.carrier_name, "Standart Kargo")
        self.assertIs(order_retry.status, OrderStatus.SHIPPED)

        # İkinci sipariş aynı şekilde PACKED kalıp cancel() ile stoğa atomik iade edilsin
        order_cancel = (
            OrderBuilder()
            .with_id("ORD-CANCEL-PACKED")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-SU"), 5)
            .build()
        )
        with self.assertRaises(ShippingRejectedError):
            facade.fulfill(order_cancel)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), 41)

        cancel_result = facade.cancel(order_cancel)
        self.assertIs(cancel_result.status, OrderStatus.CANCELLED)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), 46)
        self.assertEqual(self.restock.orders, ())
        cancel_types = [e.event_type for e in cancel_result.events]
        self.assertEqual(
            cancel_types,
            [FulfillmentEventType.ORDER_CANCELLED, FulfillmentEventType.ORDER_RESTOCKED],
        )

    def test_cancel_packed_keeps_order_packed_if_restock_fails_capacity(self) -> None:
        # Küçük raf: 20 adet SKU-SU çıkarılıp yer başkasının malıyla doldurulursa iade sığmaz
        small_wh = Warehouse("WH-SMALL")
        water = ProductFactory().create(ProductSpec("SKU-SU", "Su", 1.0, 0.01, HandlingProfile.STANDARD))
        filler = ProductFactory().create(ProductSpec("SKU-DOLGU", "Dolgu", 1.0, 0.01, HandlingProfile.STANDARD))
        small_wh.register_product(water)
        small_wh.register_product(filler)
        small_wh.add_shelf(Shelf("A-01", "A", 1, max_weight_kg=10.0, max_volume_m3=1.0))
        small_wh.place("SKU-SU", 5, "A-01", _NOW)

        inv = InventoryManager(small_wh, clock=lambda: _NOW)
        facade = FulfillmentFacade(
            inv,
            PickingPlanner(inv, FifoStrategy()),
            PreferredCarrierStrategy(("Arızalı Kargo",), fallback_to_first=False),
            (_FlakyCreateCarrier(),),
            clock=lambda: _NOW,
        )
        order = OrderBuilder().with_id("ORD-FULL").ship_to(_address()).add_item(water, 5).build()
        with self.assertRaises(ShippingRejectedError):
            facade.fulfill(order)
        self.assertIs(order.status, OrderStatus.PACKED)

        # Boşalan rafı başka ürünle doldur
        inv.receive_stock("SKU-DOLGU", 8)
        with self.assertRaises(ShelfCapacityError):
            facade.cancel(order)

        # Sipariş CANCELLED olmamalı, PACKED kalmalı ve SKU-SU geri eklenmemiş olmalı
        self.assertIs(order.status, OrderStatus.PACKED)
        self.assertEqual(small_wh.quantity_of("SKU-SU"), 0)

    def test_cancel_in_picking_releases_reservation_and_shipped_cannot_be_cancelled(self) -> None:
        order = build_demo_order(self.warehouse)
        reservation_id = self.inventory.reserve(order.order_id, order.lines)
        order.bind_reservation(reservation_id)
        order.request_transition(OrderStatus.PICKING)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 48)

        cancel_res = self.facade.cancel(order)
        self.assertIs(cancel_res.status, OrderStatus.CANCELLED)
        self.assertIsNone(order.reservation_id)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 50)

        shipped = (
            OrderBuilder()
            .with_id("ORD-DONE")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-SU"), 1)
            .build()
        )
        self.facade.fulfill(shipped)
        with self.assertRaises(InvalidOrderTransitionError):
            self.facade.cancel(shipped)
        self.assertIs(shipped.status, OrderStatus.SHIPPED)

    def test_runtime_strategy_switching(self) -> None:
        self.facade.use_picking_strategy(NearestShelfStrategy())
        self.facade.use_shipping_strategy(FastestShippingStrategy())
        order = build_demo_order(self.warehouse)
        result = self.facade.fulfill(order)
        assert result.shipment is not None
        self.assertEqual(result.shipment.carrier_name, "Soğuk Zincir Lojistik")
        self.assertIsInstance(self.facade.picking_planner.strategy, NearestShelfStrategy)

    def test_cancel_packed_aborts_before_restock_if_transition_is_disallowed(self) -> None:
        counting_inv = _CountingInventory(self.warehouse, clock=lambda: _NOW)
        facade = FulfillmentFacade(
            counting_inv,
            PickingPlanner(counting_inv, FifoStrategy()),
            LowestCostShippingStrategy(),
            self.providers,
            clock=lambda: _NOW,
        )
        order = _CustomInitialStateOrder(
            "ORD-LOCKED-PACK",
            _address(),
            build_demo_order(self.warehouse).lines,
            initial=_NonCancellablePickingState(),
        )
        rsv = counting_inv.reserve(order.order_id, order.lines)
        order.bind_reservation(rsv)
        counting_inv.commit_reservation(rsv)
        order.mark_reservation_committed()
        order.request_transition(OrderStatus.PACKED)

        self.assertIsInstance(order.state, _NonCancellablePackedState)
        self.assertFalse(order.can_transition(OrderStatus.CANCELLED))
        before_su = self.warehouse.quantity_of("SKU-SU")
        before_vazo = self.warehouse.quantity_of("SKU-VAZO")

        with self.assertRaises(InvalidOrderTransitionError):
            facade.cancel(order)

        # Geçiş reddedildiği için receive_stock_batch hiç çağrılmamalı ve FULFILLMENT_FAILED kaydedilmeli
        self.assertEqual(counting_inv.receive_stock_batch_calls, 0)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), before_su)
        self.assertEqual(self.warehouse.quantity_of("SKU-VAZO"), before_vazo)
        self.assertIs(order.status, OrderStatus.PACKED)
        self.assertEqual(facade.events[-1].event_type, FulfillmentEventType.FULFILLMENT_FAILED)
        self.assertEqual(facade.events[-1].details["step"], "cancel")

    def test_can_transition_is_side_effect_free(self) -> None:
        order = build_demo_order(self.warehouse)
        rsv = self.inventory.reserve(order.order_id, order.lines)
        order.bind_reservation(rsv)
        before_state = order.state

        self.assertTrue(order.can_transition(OrderStatus.PICKING))
        self.assertTrue(order.can_transition(OrderStatus.CANCELLED))
        self.assertFalse(order.can_transition(OrderStatus.PACKED))
        self.assertIs(order.status, OrderStatus.PENDING)
        self.assertIs(order.state, before_state)
        self.assertEqual(order.reservation_id, rsv)

        order.request_transition(OrderStatus.PICKING)
        picking_state = order.state
        self.assertTrue(order.can_transition(OrderStatus.PACKED))
        self.assertTrue(order.can_transition(OrderStatus.CANCELLED))
        self.assertIs(order.status, OrderStatus.PICKING)
        self.assertIs(order.state, picking_state)
        self.assertEqual(order.reservation_id, rsv)

    def test_picking_transition_failure_after_bind_clears_reservation_id_for_retry(self) -> None:
        order = _FailOnFirstPickingOrder(
            "ORD-FAIL-PICK",
            _address(),
            build_demo_order(self.warehouse).lines,
        )
        with self.assertRaises(InvalidOrderTransitionError):
            self.facade.fulfill(order)

        # Kilit hem stoktan hem siparişten temizlenmiş olmalı
        self.assertIs(order.status, OrderStatus.PENDING)
        self.assertIsNone(order.reservation_id)
        self.assertEqual(self.inventory.reserved_quantity("SKU-SU"), 0)
        self.assertEqual(self.inventory.reserved_quantity("SKU-VAZO"), 0)

        # İkinci çağrı yeni rezervasyonla temiz biçimde tamamlanmalı
        resumed = self.facade.fulfill(order)
        self.assertIs(resumed.status, OrderStatus.SHIPPED)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 48)
        self.assertEqual(self.inventory.available_quantity("SKU-VAZO"), 5)

    def test_real_terminal_states_reject_cancel_via_order_state(self) -> None:
        shipped = build_demo_order(self.warehouse)
        self.assertTrue(shipped.can_transition(OrderStatus.PICKING))
        self.assertFalse(shipped.can_transition(OrderStatus.PACKED))
        self.facade.fulfill(shipped)

        self.assertFalse(shipped.can_transition(OrderStatus.CANCELLED))
        before_su = self.warehouse.quantity_of("SKU-SU")
        with self.assertRaises(InvalidOrderTransitionError):
            self.facade.cancel(shipped)
        self.assertIs(shipped.status, OrderStatus.SHIPPED)
        self.assertEqual(self.warehouse.quantity_of("SKU-SU"), before_su)
        self.assertEqual(self.facade.events[-1].event_type, FulfillmentEventType.FULFILLMENT_FAILED)

        cancelled = (
            OrderBuilder()
            .with_id("ORD-TERM-CANCEL")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-SU"), 1)
            .build()
        )
        self.facade.cancel(cancelled)
        self.assertFalse(cancelled.can_transition(OrderStatus.CANCELLED))
        with self.assertRaises(InvalidOrderTransitionError):
            self.facade.cancel(cancelled)
        self.assertIs(cancelled.status, OrderStatus.CANCELLED)

    def test_partial_restock_orders_are_recorded_even_if_later_observer_fails(self) -> None:
        self.inventory.set_reorder_threshold("SKU-VAZO", 5)
        self.inventory.attach(_FailingObserver())
        order = (
            OrderBuilder()
            .with_id("ORD-OBS-FAIL")
            .ship_to(_address())
            .add_item(self.warehouse.product("SKU-VAZO"), 2)
            .build()
        )
        with self.assertRaises(RuntimeError):
            self.facade.fulfill(order)

        types = [e.event_type for e in self.facade.events]
        self.assertIn(FulfillmentEventType.STOCK_CRITICAL, types)
        self.assertIn(FulfillmentEventType.RESTOCK_ORDERED, types)
        self.assertEqual(types[-1], FulfillmentEventType.FULFILLMENT_FAILED)
        self.assertLess(types.index(FulfillmentEventType.RESTOCK_ORDERED), types.index(FulfillmentEventType.FULFILLMENT_FAILED))

    def test_validate_order_rejects_wrong_attribute_types(self) -> None:
        bad = _BadTypedOrder(
            "ORD-BAD",
            _address(),
            build_demo_order(self.warehouse).lines,
        )
        with self.assertRaises(ValueError):
            self.facade.fulfill(bad)


if __name__ == "__main__":
    unittest.main()
