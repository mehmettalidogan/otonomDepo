"""Sipariş karşılama cephesi (Facade kalıbı, Adım 4)."""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
import inspect
from typing import Protocol, runtime_checkable

from otonom_depo.contracts import (
    IInventoryService,
    IOrder,
    IShippingProvider,
    IStockObserver,
    InvalidOrderTransitionError,
    OrderStatus,
    Shipment,
    ShippingRejectedError,
    StockAlert,
)
from otonom_depo.fulfillment.events import (
    FulfillmentEvent,
    FulfillmentEventType,
    FulfillmentResult,
)
from otonom_depo.inventory import AutoRestockObserver
from otonom_depo.picking import IPickingStrategy, PickTask, PickingPlanner
from otonom_depo.shipping import IShippingStrategy


@runtime_checkable
class _TrackableOrder(Protocol):
    """Rezervasyon durumunu kendi üzerinde tek kaynak olarak taşıyan sipariş protokolü."""

    @property
    def order_id(self) -> str: ...

    @property
    def status(self) -> OrderStatus: ...

    @property
    def reservation_id(self) -> str | None: ...

    @property
    def reservation_committed(self) -> bool: ...

    def bind_reservation(self, reservation_id: str) -> None: ...

    def clear_reservation(self) -> None: ...

    def mark_reservation_committed(self) -> None: ...

    def can_transition(self, target: OrderStatus) -> bool: ...

    def request_transition(self, target: OrderStatus) -> None: ...


class FulfillmentFacade(IStockObserver):
    """Sipariş karşılama sürecini uçtan uca koordine eden cephe sınıfı.

    Ekrana basmaz; tüm durum geçişlerini, toplama görevlerini, kargo seçimini,
    iptal/iade işlemlerini ve kritik stok uyarılarını `FulfillmentEvent` olarak
    kaydeder.
    """

    __slots__ = (
        "_inventory",
        "_picking_planner",
        "_shipping_strategy",
        "_providers",
        "_restock_observer",
        "_clock",
        "_events",
        "_active_order_id",
    )

    def __init__(
        self,
        inventory: IInventoryService,
        picking_planner: PickingPlanner,
        shipping_strategy: IShippingStrategy,
        providers: Sequence[IShippingProvider],
        *,
        restock_observer: AutoRestockObserver | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(inventory, IInventoryService):
            raise ValueError("stok servisi IInventoryService olmalı")
        if not isinstance(picking_planner, PickingPlanner):
            raise ValueError("toplama planlayıcısı PickingPlanner olmalı")
        if not isinstance(shipping_strategy, IShippingStrategy):
            raise ValueError("kargo stratejisi IShippingStrategy olmalı")
        provider_tuple = tuple(providers)
        if any(not isinstance(provider, IShippingProvider) for provider in provider_tuple):
            raise ValueError("taşıyıcılar IShippingProvider olmalı")
        if restock_observer is not None and not isinstance(restock_observer, AutoRestockObserver):
            raise ValueError("restock_observer AutoRestockObserver olmalı")

        self._inventory = inventory
        self._picking_planner = picking_planner
        self._shipping_strategy = shipping_strategy
        self._providers = provider_tuple
        self._restock_observer = restock_observer
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._events: list[FulfillmentEvent] = []
        self._active_order_id: str | None = None

        self._inventory.attach(self)
        if self._restock_observer is not None:
            self._inventory.attach(self._restock_observer)

    @property
    def events(self) -> tuple[FulfillmentEvent, ...]:
        """Şimdiye kadar kaydedilen tüm olayların değişmez kopyası."""

        return tuple(self._events)

    def load_history(self, events: Sequence[FulfillmentEvent]) -> None:
        """Kapatılıp açılan oturumun günlük kayıtlarını geri yükler."""

        if self._events:
            raise ValueError("olay günlüğü dolu")
        if any(not isinstance(event, FulfillmentEvent) for event in events):
            raise ValueError("olay FulfillmentEvent olmalı")
        self._events.extend(events)

    @property
    def picking_planner(self) -> PickingPlanner:
        return self._picking_planner

    @property
    def shipping_strategy(self) -> IShippingStrategy:
        return self._shipping_strategy

    @property
    def providers(self) -> tuple[IShippingProvider, ...]:
        return self._providers

    def use_picking_strategy(self, strategy: IPickingStrategy) -> None:
        """Çalışma anında raf toplama stratejisini değiştirir."""

        self._picking_planner.use(strategy)

    def use_shipping_strategy(self, strategy: IShippingStrategy) -> None:
        """Çalışma anında kargo seçim stratejisini değiştirir."""

        if not isinstance(strategy, IShippingStrategy):
            raise ValueError("kargo stratejisi IShippingStrategy olmalı")
        self._shipping_strategy = strategy

    def on_stock_critical(self, alert: StockAlert) -> None:
        """Stok servisinin yayınladığı kritik eşik uyarısını olaya çevirir."""

        if not isinstance(alert, StockAlert):
            raise ValueError("uyarı StockAlert olmalı")
        self._record(
            FulfillmentEventType.STOCK_CRITICAL,
            self._active_order_id,
            f"Kritik stok uyarısı: {alert.sku} (uygun={alert.available_quantity}, eşik={alert.threshold})",
            {
                "sku": alert.sku,
                "available_quantity": alert.available_quantity,
                "threshold": alert.threshold,
            },
        )

    def fulfill(self, order: IOrder) -> FulfillmentResult:
        """Siparişi rezervasyondan sevkiyata kadar yürütür.

        Geçici planlama veya kargo uygunluk hatası nedeniyle `PICKING` aşamasında
        kalmış bir sipariş için yeniden çağrıldığında mevcut `order.reservation_id`
        üzerinden idempotent biçimde devam eder; ikinci rezervasyon açmaz.
        Yeniden çağrıda toplama planı güncel stratejiyle yeniden hesaplanır ve yeni
        bir `PICK_PLAN_CREATED` olayı yayınlanır.
        """

        tracked = self._validate_order(order)
        start_idx = len(self._events)

        if tracked.status in (OrderStatus.PACKED, OrderStatus.SHIPPED, OrderStatus.CANCELLED):
            error = InvalidOrderTransitionError(tracked.order_id, tracked.status, OrderStatus.PICKING)
            self._record_failure(tracked.order_id, "fulfill", error)
            raise error

        if tracked.status is OrderStatus.PENDING:
            self._reserve_and_enter_picking(tracked)

        pick_tasks = self._plan_picking(tracked)
        provider = self._preselect_carrier(tracked)
        self._commit_and_pack(tracked, pick_tasks)
        shipment = self._dispatch_with_provider(tracked, provider)

        return FulfillmentResult(
            order_id=tracked.order_id,
            status=tracked.status,
            pick_tasks=pick_tasks,
            shipment=shipment,
            events=tuple(self._events[start_idx:]),
        )

    def stage(self, order: IOrder) -> FulfillmentResult:
        """Siparişi toplama dalgasına alır. Rezerve eder, planı üretir, sevk etmez."""

        tracked = self._validate_order(order)
        start_idx = len(self._events)
        if tracked.status in (OrderStatus.PACKED, OrderStatus.SHIPPED, OrderStatus.CANCELLED):
            error = InvalidOrderTransitionError(tracked.order_id, tracked.status, OrderStatus.PICKING)
            self._record_failure(tracked.order_id, "stage", error)
            raise error
        if tracked.status is OrderStatus.PENDING:
            self._reserve_and_enter_picking(tracked)
        pick_tasks = self._plan_picking(tracked)
        return FulfillmentResult(
            order_id=tracked.order_id,
            status=tracked.status,
            pick_tasks=pick_tasks,
            shipment=None,
            events=tuple(self._events[start_idx:]),
        )

    def pack(self, order: IOrder, picks: Sequence[PickTask]) -> FulfillmentResult:
        """Doğrulanmış toplama listesinden düşer ve siparişi paketler."""

        tracked = self._validate_order(order)
        start_idx = len(self._events)
        if tracked.status is not OrderStatus.PICKING:
            error = InvalidOrderTransitionError(tracked.order_id, tracked.status, OrderStatus.PACKED)
            self._record_failure(tracked.order_id, "pack", error)
            raise error
        confirmed = tuple(picks)
        if any(not isinstance(task, PickTask) for task in confirmed):
            raise ValueError("doğrulanan görevler PickTask olmalı")
        self._commit_and_pack(tracked, confirmed)
        return FulfillmentResult(
            order_id=tracked.order_id,
            status=tracked.status,
            pick_tasks=confirmed,
            shipment=None,
            events=tuple(self._events[start_idx:]),
        )

    def ship(
        self,
        order: IOrder,
        *,
        strategy: IShippingStrategy | None = None,
    ) -> Shipment:
        """`PACKED` durumundaki siparişi seçilen stratejiyle kargolar."""

        tracked = self._validate_order(order)
        if strategy is not None and not isinstance(strategy, IShippingStrategy):
            raise ValueError("kargo stratejisi IShippingStrategy olmalı")

        if tracked.status is not OrderStatus.PACKED:
            error = InvalidOrderTransitionError(tracked.order_id, tracked.status, OrderStatus.SHIPPED)
            self._record_failure(tracked.order_id, "ship", error)
            raise error

        active_strategy = strategy or self._shipping_strategy
        try:
            provider = active_strategy.select(tracked, self._providers)
        except ShippingRejectedError as error:
            self._record(
                FulfillmentEventType.SHIPMENT_REJECTED_AFTER_PACK,
                tracked.order_id,
                f"{tracked.order_id} için uygun taşıyıcı bulunamadı; sipariş PACKED kaldı",
                {
                    "carrier_name": error.carrier_name,
                    "stock_committed": True,
                    "next_actions": ("ship", "cancel"),
                },
            )
            raise
        return self._dispatch_with_provider(tracked, provider)

    def cancel(self, order: IOrder) -> FulfillmentResult:
        """Siparişi iptal eder; durumuna göre rezervasyonu çözer veya stoğu iade eder."""

        tracked = self._validate_order(order)
        start_idx = len(self._events)

        if tracked.status in (OrderStatus.SHIPPED, OrderStatus.CANCELLED):
            try:
                tracked.request_transition(OrderStatus.CANCELLED)
            except InvalidOrderTransitionError as error:
                self._record_failure(tracked.order_id, "cancel", error)
                raise
            error = InvalidOrderTransitionError(tracked.order_id, tracked.status, OrderStatus.CANCELLED)
            self._record_failure(tracked.order_id, "cancel", error)
            raise error

        previous_status = tracked.status
        reservation_id = tracked.reservation_id
        committed = tracked.reservation_committed

        if previous_status is OrderStatus.PACKED and committed:
            if not tracked.can_transition(OrderStatus.CANCELLED):
                error = InvalidOrderTransitionError(tracked.order_id, tracked.status, OrderStatus.CANCELLED)
                self._record_failure(tracked.order_id, "cancel", error)
                raise error

            restock_items = self._aggregate_lines(tracked)
            try:
                self._inventory.receive_stock_batch(restock_items)
            except Exception as error:
                self._record_failure(tracked.order_id, "cancel_restock", error)
                raise

            try:
                tracked.request_transition(OrderStatus.CANCELLED)
            except Exception as error:
                self._record_failure(tracked.order_id, "cancel", error)
                raise

            self._record(
                FulfillmentEventType.ORDER_CANCELLED,
                tracked.order_id,
                f"{tracked.order_id} iptal edildi (önceki durum: {previous_status.value})",
                {"previous_status": previous_status.value, "restocked": True},
            )
            self._record(
                FulfillmentEventType.ORDER_RESTOCKED,
                tracked.order_id,
                f"{tracked.order_id} kalemleri atomik olarak stoğa iade edildi",
                {"items": restock_items},
            )
        else:
            tracked.request_transition(OrderStatus.CANCELLED)
            if reservation_id is not None:
                self._inventory.release_reservation(reservation_id)
            self._record(
                FulfillmentEventType.ORDER_CANCELLED,
                tracked.order_id,
                f"{tracked.order_id} iptal edildi (önceki durum: {previous_status.value})",
                {
                    "previous_status": previous_status.value,
                    "released_reservation_id": reservation_id,
                    "restocked": False,
                },
            )

        return FulfillmentResult(
            order_id=tracked.order_id,
            status=tracked.status,
            pick_tasks=(),
            shipment=None,
            events=tuple(self._events[start_idx:]),
        )

    def _reserve_and_enter_picking(self, order: _TrackableOrder) -> None:
        created_reservation_id: str | None = None
        if order.reservation_id is None:
            try:
                created_reservation_id = self._inventory.reserve(order.order_id, order.lines)
            except Exception as error:
                self._record_failure(order.order_id, "reserve", error)
                raise
            self._record(
                FulfillmentEventType.ORDER_RESERVED,
                order.order_id,
                f"{order.order_id} için stok rezerve edildi ({created_reservation_id})",
                {"reservation_id": created_reservation_id},
            )

        try:
            if order.reservation_id is None and created_reservation_id is not None:
                order.bind_reservation(created_reservation_id)
            order.request_transition(OrderStatus.PICKING)
        except Exception as error:
            if created_reservation_id is not None and order.status is OrderStatus.PENDING:
                self._inventory.release_reservation(created_reservation_id)
                if order.reservation_id == created_reservation_id:
                    order.clear_reservation()
            self._record_failure(order.order_id, "enter_picking", error)
            raise

        self._record(
            FulfillmentEventType.ORDER_STATUS_CHANGED,
            order.order_id,
            f"{order.order_id}: pending -> picking",
            {"from_status": OrderStatus.PENDING.value, "to_status": OrderStatus.PICKING.value},
        )

    def _plan_picking(self, order: _TrackableOrder) -> tuple[PickTask, ...]:
        if order.reservation_id is None:
            error = ValueError(f"{order.order_id}: PICKING durumunda bağlı rezervasyon yok")
            self._record_failure(order.order_id, "plan_picking", error)
            raise error
        try:
            tasks = self._picking_planner.plan(order)
        except Exception as error:
            self._record_failure(order.order_id, "plan_picking", error)
            raise

        self._record(
            FulfillmentEventType.PICK_PLAN_CREATED,
            order.order_id,
            f"{order.order_id} için {len(tasks)} toplama görevi oluşturuldu ({self._picking_planner.strategy.name})",
            {
                "strategy": self._picking_planner.strategy.name,
                "task_count": len(tasks),
                "tasks": tasks,
            },
        )
        return tasks

    def _preselect_carrier(self, order: _TrackableOrder) -> IShippingProvider:
        try:
            return self._shipping_strategy.select(order, self._providers)
        except Exception as error:
            self._record_failure(order.order_id, "select_carrier", error)
            raise

    def _commit_and_pack(self, order: _TrackableOrder, picks: Sequence[PickTask]) -> None:
        reservation_id = order.reservation_id
        if reservation_id is None:
            error = ValueError(f"{order.order_id}: kesin düşüm için rezervasyon yok")
            self._record_failure(order.order_id, "commit_reservation", error)
            raise error

        before_orders = len(self._restock_observer.orders) if self._restock_observer is not None else 0
        self._active_order_id = order.order_id
        try:
            self._commit_reservation(reservation_id, picks)
        except Exception as error:
            self._emit_new_restock_orders(order.order_id, before_orders)
            self._record_failure(order.order_id, "commit_reservation", error)
            raise
        finally:
            self._active_order_id = None

        order.mark_reservation_committed()
        self._record(
            FulfillmentEventType.STOCK_COMMITTED,
            order.order_id,
            f"{order.order_id} için rezervasyon kesin düşüme çevrildi ({reservation_id})",
            {"reservation_id": reservation_id},
        )
        self._emit_new_restock_orders(order.order_id, before_orders)

        order.request_transition(OrderStatus.PACKED)
        self._record(
            FulfillmentEventType.ORDER_STATUS_CHANGED,
            order.order_id,
            f"{order.order_id}: picking -> packed",
            {"from_status": OrderStatus.PICKING.value, "to_status": OrderStatus.PACKED.value},
        )

    def _commit_reservation(self, reservation_id: str, picks: Sequence[PickTask]) -> None:
        commit = self._inventory.commit_reservation
        if "picks" in inspect.signature(commit).parameters:
            commit(reservation_id, picks=picks)
            return
        commit(reservation_id)

    def _dispatch_with_provider(
        self,
        order: _TrackableOrder,
        provider: IShippingProvider,
    ) -> Shipment:
        try:
            shipment = provider.create_shipment(order)
        except ShippingRejectedError as error:
            self._record(
                FulfillmentEventType.SHIPMENT_REJECTED_AFTER_PACK,
                order.order_id,
                f"{provider.carrier_name} sevkiyatı PACKED sonrasında reddetti; stok düşüldü, ship() veya cancel() gerekli",
                {
                    "carrier_name": error.carrier_name,
                    "stock_committed": True,
                    "next_actions": ("ship", "cancel"),
                },
            )
            raise

        self._record(
            FulfillmentEventType.SHIPMENT_CREATED,
            order.order_id,
            f"Sevkiyat oluşturuldu: {shipment.carrier_name} ({shipment.tracking_code})",
            {
                "shipment_id": shipment.shipment_id,
                "carrier_name": shipment.carrier_name,
                "tracking_code": shipment.tracking_code,
            },
        )
        order.request_transition(OrderStatus.SHIPPED)
        self._record(
            FulfillmentEventType.ORDER_STATUS_CHANGED,
            order.order_id,
            f"{order.order_id}: packed -> shipped",
            {"from_status": OrderStatus.PACKED.value, "to_status": OrderStatus.SHIPPED.value},
        )
        return shipment

    def _emit_new_restock_orders(self, order_id: str, before_orders: int) -> None:
        if self._restock_observer is None:
            return
        for supply_order in self._restock_observer.orders[before_orders:]:
            self._record(
                FulfillmentEventType.RESTOCK_ORDERED,
                order_id,
                f"Otomatik tedarik emri: {supply_order.supply_order_id} ({supply_order.sku} x{supply_order.ordered_quantity})",
                {
                    "supply_order_id": supply_order.supply_order_id,
                    "sku": supply_order.sku,
                    "ordered_quantity": supply_order.ordered_quantity,
                },
            )

    @staticmethod
    def _validate_order(order: object) -> _TrackableOrder:
        if not isinstance(order, IOrder) or not isinstance(order, _TrackableOrder):
            raise ValueError("sipariş IOrder ve rezervasyon takip arayüzünü uygulamalı")
        if not isinstance(order.status, OrderStatus):
            raise ValueError("sipariş durumu OrderStatus olmalı")
        if order.reservation_id is not None and not isinstance(order.reservation_id, str):
            raise ValueError("rezervasyon kimliği metin veya None olmalı")
        if type(order.reservation_committed) is not bool:
            raise ValueError("reservation_committed bool olmalı")
        return order

    @staticmethod
    def _aggregate_lines(order: IOrder) -> tuple[tuple[str, int], ...]:
        totals: dict[str, int] = {}
        for line in order.lines:
            totals[line.sku] = totals.get(line.sku, 0) + line.quantity
        return tuple(totals.items())

    def _record_failure(self, order_id: str | None, step: str, error: Exception) -> None:
        self._record(
            FulfillmentEventType.FULFILLMENT_FAILED,
            order_id,
            f"{step} adımında hata: {error}",
            {"step": step, "error_type": type(error).__name__, "error": str(error)},
        )

    def _record(
        self,
        event_type: FulfillmentEventType,
        order_id: str | None,
        message: str,
        details: Mapping[str, object],
    ) -> None:
        occurred_at = self._clock()
        if occurred_at.tzinfo is None:
            raise ValueError("occurred_at saat dilimi taşımalı")
        self._events.append(
            FulfillmentEvent(
                event_type=event_type,
                occurred_at=occurred_at,
                order_id=order_id,
                message=message,
                details=details,
            )
        )
