"""Simülasyon oturumunu tarayıcıya uygun duruma çeviren ince katman.

Sipariş kurma, karşılama, iptal ve strateji değişimi mevcut sınıflara bırakılır.
Bu modül yalnızca girdiyi doğrular ve sonucu düz veriye çevirir.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import io
from pathlib import Path
from typing import Any

from otonom_depo.contracts import Address, HandlingProfile, OrderStatus, StockAlert
from otonom_depo.domain import OrderBuilder, ProductFactory, ProductSpec, Shelf
from otonom_depo.fulfillment.events import FulfillmentEvent, FulfillmentEventType
from otonom_depo.inventory.observers import SupplyOrder
from otonom_depo.web.depot import DepotFile
from otonom_depo.fulfillment import FulfillmentEvent
from otonom_depo.picking import FifoStrategy, NearestShelfStrategy, PickTask
from otonom_depo.shipping import (
    FastestShippingStrategy,
    LowestCostShippingStrategy,
    PreferredCarrierStrategy,
)
from otonom_depo.simulation import create_default_environment, create_empty_environment
from otonom_depo.simulation.runner import SimulationEnvironment, run_auto_demo

_HANDLING = {
    "standard": HandlingProfile.STANDARD,
    "fragile": HandlingProfile.FRAGILE,
    "cold_chain": HandlingProfile.COLD_CHAIN,
}

_HANDLING_LABELS = {
    HandlingProfile.STANDARD: "Standart",
    HandlingProfile.FRAGILE: "Kırılgan",
    HandlingProfile.COLD_CHAIN: "Soğuk zincir",
}

_STATUS_LABELS = {
    OrderStatus.PENDING: "Bekliyor",
    OrderStatus.PICKING: "Toplanıyor",
    OrderStatus.PACKED: "Paketlendi",
    OrderStatus.SHIPPED: "Sevk edildi",
    OrderStatus.CANCELLED: "İptal",
}

_PICKING = {
    "fifo": FifoStrategy,
    "nearest": NearestShelfStrategy,
}

_SHIPPING = {
    "lowest": LowestCostShippingStrategy,
    "fastest": FastestShippingStrategy,
    "preferred": lambda: PreferredCarrierStrategy(("Soğuk Zincir Lojistik", "Hassas Ekspres")),
}

_CANCELLABLE = {OrderStatus.PENDING, OrderStatus.PICKING, OrderStatus.PACKED}


@dataclass(frozen=True, slots=True)
class ConsoleResult:
    """Tek bir kullanıcı eyleminin özeti. Anlık görüntü ayrıca istenir."""

    ok: bool
    message: str
    events: tuple[FulfillmentEvent, ...] = ()


class WarehouseConsole:
    """Tek bir depo oturumunu tutar. Eşzamanlı çağrılar sunucu kilidiyle sıralanır."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        owner: str = "otonom depo",
        warehouse_id: str = "WH-ANKARA",
        depot_path: Path | None = None,
        depot: object | None = None,
    ) -> None:
        self._clock = clock
        self._owner = _owner_name(owner)
        self._warehouse_id = _warehouse_label(warehouse_id)
        if depot is not None:
            self._depot = depot
        elif depot_path is not None:
            self._depot = DepotFile(depot_path)
        else:
            self._depot = None
        self._sequence = 2000
        self._receipt_seq = 0
        self._actor = ""
        self._shelves: dict[str, dict[str, object]] = {}
        self._wave: list[dict[str, object]] = []
        self._receipts: list[dict[str, object]] = []
        self._returns: list[dict[str, object]] = []
        self._counts: list[dict[str, object]] = []
        self._audits: list[dict[str, object]] = []
        if self._depot is not None and self._depot.exists():
            self._restore(self._depot.read())
        else:
            self._env = self._open_empty() if self._depot is not None else self._open_demo()
            self._persist()

    @property
    def environment(self) -> SimulationEnvironment:
        return self._env

    def snapshot(self) -> dict[str, Any]:
        """Ekranın çizmesi için gereken oturum görüntüsü."""

        env = self._env
        self._remember_shelves()
        products = self._products()
        names = {item["sku"]: item["name"] for item in products}
        return {
            "owner": self._owner,
            "warehouse_id": env.warehouse.warehouse_id,
            "strategies": {
                "picking": {
                    "key": self._picking_key(),
                    "name": env.planner.strategy.name,
                },
                "shipping": {
                    "key": self._shipping_key(),
                    "name": env.facade.shipping_strategy.name,
                },
            },
            "carriers": [
                {
                    "name": provider.carrier_name,
                    "estimated_days": getattr(provider, "estimated_days", None),
                }
                for provider in env.providers
            ],
            "products": products,
            "aisles": self._aisles(names),
            "orders": [self._order_view(order) for order in reversed(tuple(env.orders.values()))],
            "events": [self._event_view(event) for event in reversed(env.facade.events)],
            "supply_orders": [
                {
                    "id": supply.supply_order_id,
                    "sku": supply.sku,
                    "quantity": supply.ordered_quantity,
                    "available": supply.available_quantity,
                    "threshold": supply.threshold,
                }
                for supply in env.restock_observer.orders
            ],
            "alert_count": len(env.restock_observer.alerts),
            "wave": self._wave_view(),
            "receipts": self._receipts,
            "returns": self._returns,
            "counts": self._counts,
            "audits": list(reversed(self._audits)),
        }

    def set_actor(self, actor: str | None) -> None:
        """Son işlemi yapan hesap. Günlük satırına yazılır."""

        self._actor = actor.strip() if isinstance(actor, str) else ""

    def place_order(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Kalemleri `OrderBuilder` ile kurar ve cepheye `fulfill` ettirir."""

        order = self._build_order(payload)
        self._env.orders[order.order_id] = order
        try:
            result = self._env.facade.fulfill(order)
        except Exception as error:
            self._persist()
            return ConsoleResult(ok=False, message=str(error), events=self._events_since_failure(order.order_id))
        self._persist()
        return ConsoleResult(
            ok=True,
            message=f"{order.order_id} sevk edildi",
            events=result.events,
        )

    def stage_order(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Siparişi sevketmeden toplama dalgasına ekler."""

        order = self._build_order(payload)
        self._env.orders[order.order_id] = order
        try:
            result = self._env.facade.stage(order)
        except Exception as error:
            self._persist()
            return ConsoleResult(ok=False, message=str(error), events=self._events_since_failure(order.order_id))
        for task in result.pick_tasks:
            self._wave.append(
                {
                    "order_id": order.order_id,
                    "sku": task.sku,
                    "shelf_id": task.shelf_id,
                    "quantity": task.quantity,
                    "confirmed": False,
                }
            )
        self._persist()
        return ConsoleResult(ok=True, message=f"{order.order_id} toplamaya alındı", events=result.events)

    def confirm_shelf(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Dalga sırasındaki bir sonraki raf kodunu doğrular. Sipariş bitince paketler."""

        code = _text(payload.get("shelf_id"), "raf").upper()
        pending = sorted(
            (row for row in self._wave if row["confirmed"] is False),
            key=lambda row: (str(row["shelf_id"]), str(row["order_id"])),
        )
        if not pending:
            return ConsoleResult(ok=False, message="doğrulanacak toplama görevi yok")
        current = pending[0]
        expected = str(current["shelf_id"])
        if code != expected:
            return ConsoleResult(ok=False, message=f"sıradaki raf {expected}")
        current["confirmed"] = True
        order_id = str(current["order_id"])
        rows = [row for row in self._wave if row["order_id"] == order_id]
        if any(row["confirmed"] is False for row in rows):
            self._persist()
            return ConsoleResult(ok=True, message=f"{expected} doğrulandı. Sıradaki görev duruyor.")
        order = self._env.orders[order_id]
        picks = tuple(PickTask(str(row["sku"]), str(row["shelf_id"]), int(row["quantity"])) for row in rows)
        try:
            result = self._env.facade.pack(order, picks)
        except Exception as error:
            current["confirmed"] = False
            return ConsoleResult(ok=False, message=str(error), events=self._events_since_failure(order_id))
        self._persist()
        return ConsoleResult(ok=True, message=f"{order_id} paketlendi", events=result.events)

    def dispatch_order(self, order_id: str) -> ConsoleResult:
        """Paketlenmiş siparişi seçili kargo stratejisiyle sevk eder."""

        key = _text(order_id, "sipariş")
        order = self._env.orders.get(key)
        if order is None:
            raise ValueError(f"sipariş bulunamadı: {key}")
        start = len(self._env.facade.events)
        try:
            shipment = self._env.facade.ship(order)
        except Exception as error:
            return ConsoleResult(ok=False, message=str(error), events=tuple(self._env.facade.events[start:]))
        self._persist()
        return ConsoleResult(
            ok=True,
            message=f"{key} sevk edildi ({shipment.tracking_code})",
            events=tuple(self._env.facade.events[start:]),
        )

    def cancel_order(self, order_id: str) -> ConsoleResult:
        """Cephe iptalini çağırır. Terminal durumlar mevcut kural gereği reddedilir."""

        key = _text(order_id, "sipariş")
        order = self._env.orders.get(key)
        if order is None:
            raise ValueError(f"sipariş bulunamadı: {key}")
        try:
            result = self._env.facade.cancel(order)
        except Exception as error:
            self._persist()
            return ConsoleResult(ok=False, message=str(error), events=self._events_since_failure(key))
        self._persist()
        return ConsoleResult(ok=True, message=f"{key} iptal edildi", events=result.events)

    def set_strategies(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Çalışma anında toplama ve kargo stratejisini değiştirir."""

        picking = payload.get("picking")
        shipping = payload.get("shipping")
        if picking not in (None, "") :
            factory = _PICKING.get(str(picking))
            if factory is None:
                raise ValueError("toplama stratejisi fifo veya nearest olmalı")
            self._env.facade.use_picking_strategy(factory())
        if shipping not in (None, ""):
            factory = _SHIPPING.get(str(shipping))
            if factory is None:
                raise ValueError("kargo stratejisi lowest, fastest veya preferred olmalı")
            self._env.facade.use_shipping_strategy(factory())
        planner = self._env.planner.strategy.name
        carrier = self._env.facade.shipping_strategy.name
        self._persist()
        return ConsoleResult(ok=True, message=f"Toplama: {planner}. Kargo: {carrier}.")

    def add_product(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Hesabın kataloğuna yeni bir SKU ekler."""

        sku = _text(payload.get("sku"), "sku").upper()
        name = _text(payload.get("name"), "ürün adı")
        handling = _HANDLING.get(str(payload.get("handling", "")).strip().lower())
        if handling is None:
            raise ValueError("taşıma standard, fragile veya cold_chain olmalı")
        product = ProductFactory().create(
            ProductSpec(sku, name, _positive_number(payload.get("weight"), "ağırlık"), _positive_number(payload.get("volume"), "hacim"), handling)
        )
        self._env.warehouse.register_product(product)
        threshold = payload.get("threshold")
        if threshold not in (None, ""):
            self._env.inventory.set_reorder_threshold(sku, _non_negative_int(threshold, "eşik"))
        self._persist()
        return ConsoleResult(ok=True, message=f"{sku} kataloğa eklendi.")

    def add_shelf(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Hesabın deposuna yeni bir raf ekler."""

        shelf_id = _text(payload.get("shelf_id"), "raf").upper()
        aisle = _text(payload.get("aisle"), "koridor").upper()
        shelf = Shelf(
            shelf_id,
            aisle,
            _positive_int(payload.get("bay"), "göz"),
            _positive_number(payload.get("max_weight_kg"), "azami ağırlık"),
            _positive_number(payload.get("max_volume_m3"), "azami hacim"),
        )
        self._env.warehouse.add_shelf(shelf)
        self._remember_shelves()
        self._persist()
        return ConsoleResult(ok=True, message=f"{shelf_id} rafı açıldı.")

    def put_stock(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Seçilen rafa mal koyar. Raf sığmazsa depo reddeder."""

        sku = _text(payload.get("sku"), "sku").upper()
        shelf_id = _text(payload.get("shelf_id"), "raf").upper()
        quantity = _positive_int(payload.get("quantity"), "miktar")
        self._env.warehouse.place(sku, quantity, shelf_id, self._now())
        self._remember_shelves()
        self._persist()
        return ConsoleResult(ok=True, message=f"{shelf_id} rafına {sku} × {quantity} kondu.")

    def receive_goods(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """İrsaliye malını kabul alanına, karantinaya alır. Satışa açmaz."""

        supplier = _text(payload.get("supplier"), "tedarikçi")
        reference = _text(payload.get("reference") or "İrsaliye", "irsaliye")
        raw_lines = payload.get("lines")
        if not isinstance(raw_lines, list) or not raw_lines:
            raise ValueError("en az bir kalem gerekli")
        self._ensure_holding()
        self._receipt_seq += 1
        receipt_id = f"RCV-{self._receipt_seq:04d}"
        lines: list[dict[str, object]] = []
        for raw in raw_lines:
            if not isinstance(raw, dict):
                raise ValueError("kalem nesne olmalı")
            sku = _text(raw.get("sku"), "sku").upper()
            quantity = _positive_int(raw.get("quantity"), "miktar")
            lot_code = _text(raw.get("lot_code") or f"{receipt_id}-{sku}", "parti")
            expires_on = _optional_date(raw.get("expires_on"))
            self._env.warehouse.place(
                sku,
                quantity,
                "KABUL",
                self._now(),
                lot_code=lot_code,
                expires_on=expires_on,
                status="quarantine",
            )
            lines.append(
                {
                    "sku": sku,
                    "quantity": quantity,
                    "lot_code": lot_code,
                    "expires_on": expires_on,
                    "decision": "pending",
                }
            )
        self._receipts.append(
            {
                "id": receipt_id,
                "supplier": supplier,
                "reference": reference,
                "status": "open",
                "lines": lines,
            }
        )
        self._audit(f"{receipt_id} kabul alanına alındı ({supplier})")
        self._remember_shelves()
        self._persist()
        return ConsoleResult(ok=True, message=f"{receipt_id} karantinaya alındı.")

    def inspect_receipt(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Karantinadaki partiyi rafa kabul eder veya hasarlı işaretler."""

        receipt_id = _text(payload.get("receipt_id"), "kabul")
        lot_code = _text(payload.get("lot_code"), "parti")
        decision = _text(payload.get("decision"), "karar")
        if decision not in {"accept", "reject"}:
            raise ValueError("karar accept veya reject olmalı")
        receipt = next((item for item in self._receipts if item["id"] == receipt_id), None)
        if receipt is None:
            raise ValueError(f"kabul kaydı yok: {receipt_id}")
        lines = receipt.get("lines")
        if not isinstance(lines, list):
            raise ValueError("kabul kaydı bozuk")
        line = next((item for item in lines if isinstance(item, dict) and item.get("lot_code") == lot_code), None)
        if not isinstance(line, dict) or line.get("decision") != "pending":
            raise ValueError("bu parti için bekleyen karar yok")
        sku = str(line["sku"])
        shelf_id = ""
        if decision == "accept":
            shelf_id = _text(payload.get("shelf_id"), "raf").upper()
            if shelf_id == "KABUL":
                raise ValueError("kabul alanı satış rafı olamaz")
        quantity, received_at, expires_on = self._env.warehouse.release_lot(sku, lot_code, "KABUL", "quarantine")
        expiry = expires_on if isinstance(expires_on, str) else None
        try:
            if decision == "accept":
                self._env.warehouse.place(
                    sku, quantity, shelf_id, received_at, lot_code=lot_code, expires_on=expiry, status="available"
                )
            else:
                self._env.warehouse.place(
                    sku, quantity, "KABUL", received_at, lot_code=lot_code, expires_on=expiry, status="damaged"
                )
        except Exception:
            self._env.warehouse.place(
                sku, quantity, "KABUL", received_at, lot_code=lot_code, expires_on=expiry, status="quarantine"
            )
            raise
        if decision == "accept":
            line["decision"] = "accepted"
            line["shelf_id"] = shelf_id
            message = f"{lot_code} {shelf_id} rafına kabul edildi"
        else:
            line["decision"] = "rejected"
            message = f"{lot_code} hasarlı olarak ayrıldı"
        if all(item.get("decision") != "pending" for item in receipt["lines"]):  # type: ignore[union-attr]
            receipt["status"] = "closed"
        self._audit(message)
        self._remember_shelves()
        self._persist()
        return ConsoleResult(ok=True, message=message)

    def count_stock(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Raftaki satılabilir adedi sayım sonucuna çeker."""

        shelf_id = _text(payload.get("shelf_id"), "raf").upper()
        sku = _text(payload.get("sku"), "sku").upper()
        counted = _non_negative_int(payload.get("counted"), "sayım")
        current = sum(
            row.quantity
            for row in self._env.warehouse.all_entries()
            if row.shelf_id == shelf_id and row.sku == sku and row.status == "available"
        )
        delta = counted - current
        if delta > 0:
            self._env.warehouse.place(sku, delta, shelf_id, self._now(), lot_code=f"SAYIM-{shelf_id}", status="available")
        elif delta < 0:
            self._env.warehouse.take(sku, -delta, shelf_id)
        self._counts.append(
            {"shelf_id": shelf_id, "sku": sku, "before": current, "counted": counted, "actor": self._actor}
        )
        message = f"{shelf_id} / {sku} sayımı {current} → {counted}"
        self._audit(message)
        self._persist()
        return ConsoleResult(ok=True, message=message)

    def return_order(self, payload: Mapping[str, Any]) -> ConsoleResult:
        """Sevk edilmiş siparişi iade nedeniyle karantinaya geri alır."""

        order_id = _text(payload.get("order_id"), "sipariş")
        reason = _text(payload.get("reason"), "iade nedeni")
        order = self._env.orders.get(order_id)
        if order is None:
            raise ValueError(f"sipariş bulunamadı: {order_id}")
        if order.status is not OrderStatus.SHIPPED:
            raise ValueError("yalnızca sevk edilmiş sipariş iade alınır")
        if any(item.get("order_id") == order_id for item in self._returns):
            raise ValueError("bu sipariş zaten iade alınmış")
        self._ensure_holding()
        lot_code = f"IADE-{order_id}"
        for line in order.lines:
            self._env.warehouse.place(
                line.sku,
                line.quantity,
                "KABUL",
                self._now(),
                lot_code=lot_code,
                status="quarantine",
            )
        self._returns.append({"order_id": order_id, "reason": reason, "actor": self._actor})
        message = f"{order_id} iade alındı: {reason}"
        self._audit(message)
        self._persist()
        return ConsoleResult(ok=True, message=message)

    def reset(self) -> ConsoleResult:
        """Hesap deposunu boşaltır. Örnek oturum demo stoklarına döner."""

        self._sequence = 2000
        self._receipt_seq = 0
        self._shelves = {}
        self._wave = []
        self._receipts = []
        self._returns = []
        self._counts = []
        self._audits = []
        if self._depot is None:
            self._env = self._open_demo()
            message = "Depo başlangıç stoklarıyla yenilendi."
        else:
            self._env = self._open_empty()
            message = "Depo boşaltıldı."
        self._persist()
        return ConsoleResult(ok=True, message=message)

    def run_demo(self) -> ConsoleResult:
        """Örnek Ankara düzenini bu deponun kimliğiyle kurup senaryoları çalıştırır."""

        self._sequence = 2000
        self._receipt_seq = 0
        self._shelves = {}
        self._wave = []
        self._receipts = []
        self._returns = []
        self._counts = []
        self._audits = []
        self._env = self._open_demo()
        run_auto_demo(output=io.StringIO(), clock=self._clock, environment=self._env)
        self._persist()
        shipped = sum(1 for order in self._env.orders.values() if order.status is OrderStatus.SHIPPED)
        return ConsoleResult(
            ok=True,
            message=f"Demo tamamlandı. {len(self._env.orders)} sipariş, {shipped} sevkiyat.",
            events=self._env.facade.events,
        )

    def _build_order(self, payload: Mapping[str, Any]) -> Any:
        city = _text(payload.get("city"), "şehir")
        district = _text(payload.get("district") or "Merkez", "ilçe")
        line = _text(payload.get("line") or "Simülasyon Cad. No:1", "adres")
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise ValueError("en az bir kalem gerekli")

        self._sequence += 1
        order_id = f"ORD-{self._sequence}"
        builder = OrderBuilder().with_id(order_id).ship_to(Address(city, district, line))
        for raw in raw_items:
            if not isinstance(raw, dict):
                raise ValueError("kalem nesne olmalı")
            sku = _text(raw.get("sku"), "sku").upper()
            quantity = _quantity(raw.get("quantity"))
            builder.add_item(self._env.warehouse.product(sku), quantity)
        return builder.build()

    def _wave_view(self) -> list[dict[str, object]]:
        return sorted(
            self._wave,
            key=lambda row: (bool(row["confirmed"]), str(row["shelf_id"]), str(row["order_id"])),
        )

    def _ensure_holding(self) -> None:
        if any(shelf.shelf_id == "KABUL" for shelf in self._env.warehouse.shelves()):
            return
        self._env.warehouse.add_shelf(Shelf("KABUL", "KABUL", 1, 100_000, 1_000))

    def _audit(self, message: str) -> None:
        who = self._actor or self._owner
        self._audits.append({"actor": who, "message": message, "at": self._now().isoformat()})

    def _now(self) -> datetime:
        if self._clock is not None:
            return self._clock()
        return datetime.now(timezone.utc)

    def _open_demo(self) -> SimulationEnvironment:
        env = create_default_environment(clock=self._clock, warehouse_id=self._warehouse_id)
        self._remember_shelves(env)
        return env

    def _open_empty(self) -> SimulationEnvironment:
        env = create_empty_environment(clock=self._clock, warehouse_id=self._warehouse_id)
        self._remember_shelves(env)
        return env

    def _persist(self) -> None:
        if self._depot is None:
            return
        self._depot.write(self._document())

    def _document(self) -> dict[str, Any]:
        env = self._env
        return {
            "owner": self._owner,
            "warehouse_id": env.warehouse.warehouse_id,
            "sequence": self._sequence,
            "picking": self._picking_key(),
            "shipping": self._shipping_key(),
            "catalog": [
                {
                    "sku": product.sku,
                    "name": product.name,
                    "weight": product.unit_weight_kg,
                    "volume": product.unit_volume_m3,
                    "handling": product.handling_profile().value,
                    "threshold": env.inventory.reorder_threshold(product.sku),
                }
                for product in env.warehouse.products()
            ],
            "shelves": [
                {
                    "id": shelf.shelf_id,
                    "aisle": shelf.aisle,
                    "bay": shelf.bay,
                    "max_weight_kg": shelf.max_weight_kg,
                    "max_volume_m3": shelf.max_volume_m3,
                }
                for shelf in env.warehouse.shelves()
            ],
            "lots": [
                {
                    "sku": row.sku,
                    "shelf_id": row.shelf_id,
                    "quantity": row.quantity,
                    "received_at": row.received_at.isoformat(),
                    "lot_code": row.lot_code,
                    "expires_on": row.expires_on,
                    "status": row.status,
                }
                for row in env.warehouse.all_entries()
            ],
            "receipts": self._receipts,
            "returns": self._returns,
            "counts": self._counts,
            "audits": self._audits,
            "receipt_seq": self._receipt_seq,
            "placements": [
                {
                    "sku": row.sku,
                    "shelf_id": row.shelf_id,
                    "quantity": row.quantity,
                    "received_at": row.received_at.isoformat(),
                }
                for row in env.warehouse.all_placements()
            ],
            "locks": [
                {"id": reservation_id, "order_id": order_id, "items": [list(item) for item in items]}
                for reservation_id, order_id, items in env.inventory.locks()
            ],
            "orders": [self._order_record(order) for order in env.orders.values()],
            "wave": self._wave,
            "events": [self._event_record(event) for event in env.facade.events],
            "alerts": [
                {"sku": alert.sku, "available": alert.available_quantity, "threshold": alert.threshold}
                for alert in env.restock_observer.alerts
            ],
            "supply_orders": [
                {
                    "id": supply.supply_order_id,
                    "sku": supply.sku,
                    "quantity": supply.ordered_quantity,
                    "available": supply.available_quantity,
                    "threshold": supply.threshold,
                }
                for supply in env.restock_observer.orders
            ],
        }

    def _restore(self, document: Mapping[str, Any]) -> None:
        stored_id = document.get("warehouse_id")
        if isinstance(stored_id, str) and stored_id.strip():
            self._warehouse_id = stored_id.strip()
        stored_owner = document.get("owner")
        if isinstance(stored_owner, str) and stored_owner.strip():
            self._owner = stored_owner.strip()
        sequence = document.get("sequence")
        if type(sequence) is int and sequence >= 2000:
            self._sequence = sequence
        if "catalog" in document:
            self._env = self._open_empty()
            self._install_catalog(document)
        else:
            self._env = self._open_demo()
        stock_rows = document["lots"] if "lots" in document else document.get("placements")
        self._replace_stock(_rows(stock_rows))
        for lock in _rows(document.get("locks")):
            items = tuple((str(sku), int(quantity)) for sku, quantity in lock["items"])
            self._env.inventory.restore_lock(str(lock["id"]), str(lock["order_id"]), items)
        for record in _rows(document.get("orders")):
            order = self._rehydrate_order(record)
            self._env.orders[order.order_id] = order
            if order.reservation_id is not None:
                self._env.inventory.remember_reservation_id(order.reservation_id)
        self._wave = [dict(row) for row in _rows(document.get("wave"))]
        self._receipts = [dict(row) for row in _rows(document["receipts"])] if "receipts" in document else []
        self._returns = [dict(row) for row in _rows(document["returns"])] if "returns" in document else []
        self._counts = [dict(row) for row in _rows(document["counts"])] if "counts" in document else []
        self._audits = [dict(row) for row in _rows(document["audits"])] if "audits" in document else []
        if type(document.get("receipt_seq")) is int:
            self._receipt_seq = int(document["receipt_seq"])
        self._apply_strategy(document.get("picking"), document.get("shipping"))
        self._env.facade.load_history(tuple(self._rehydrate_event(row) for row in _rows(document.get("events"))))
        self._env.restock_observer.load_history(
            tuple(
                StockAlert(str(row["sku"]), int(row["available"]), int(row["threshold"]))
                for row in _rows(document.get("alerts"))
            ),
            tuple(
                SupplyOrder(
                    str(row["id"]),
                    str(row["sku"]),
                    int(row["quantity"]),
                    int(row["available"]),
                    int(row["threshold"]),
                )
                for row in _rows(document.get("supply_orders"))
            ),
        )
        self._remember_shelves()

    def _install_catalog(self, document: Mapping[str, Any]) -> None:
        factory = ProductFactory()
        for row in _rows(document.get("catalog")):
            product = factory.create(
                ProductSpec(
                    str(row["sku"]),
                    str(row["name"]),
                    float(row["weight"]),
                    float(row["volume"]),
                    HandlingProfile(str(row["handling"])),
                )
            )
            self._env.warehouse.register_product(product)
            if type(row.get("threshold")) is int:
                self._env.inventory.set_reorder_threshold(product.sku, int(row["threshold"]))
        for row in _rows(document.get("shelves")):
            self._env.warehouse.add_shelf(
                Shelf(
                    str(row["id"]),
                    str(row["aisle"]),
                    int(row["bay"]),
                    float(row["max_weight_kg"]),
                    float(row["max_volume_m3"]),
                )
            )
        self._remember_shelves()

    def _replace_stock(self, placements: Sequence[Mapping[str, Any]]) -> None:
        for row in self._env.warehouse.all_entries():
            self._env.warehouse.release_lot(row.sku, row.lot_code, row.shelf_id, row.status)
        for row in placements:
            expires_on = row.get("expires_on")
            self._env.warehouse.place(
                str(row["sku"]),
                int(row["quantity"]),
                str(row["shelf_id"]),
                datetime.fromisoformat(str(row["received_at"])),
                lot_code=str(row.get("lot_code") or ""),
                expires_on=expires_on if isinstance(expires_on, str) and expires_on else None,
                status=str(row.get("status") or "available"),
            )

    def _rehydrate_order(self, record: Mapping[str, Any]) -> Any:
        status = OrderStatus(str(record["status"]))
        builder = (
            OrderBuilder()
            .with_id(str(record["id"]))
            .ship_to(Address(str(record["city"]), str(record["district"]), str(record["line"])))
        )
        for item in record["items"]:
            builder.add_item(self._env.warehouse.product(str(item["sku"])), int(item["quantity"]))
        order = builder.build()
        reservation_id = record.get("reservation_id")
        committed = bool(record.get("committed"))
        if isinstance(reservation_id, str) and reservation_id and status is not OrderStatus.CANCELLED:
            order.bind_reservation(reservation_id)
        steps = {
            OrderStatus.PENDING: (),
            OrderStatus.PICKING: (OrderStatus.PICKING,),
            OrderStatus.PACKED: (OrderStatus.PICKING, OrderStatus.PACKED),
            OrderStatus.SHIPPED: (OrderStatus.PICKING, OrderStatus.PACKED, OrderStatus.SHIPPED),
            OrderStatus.CANCELLED: (OrderStatus.CANCELLED,),
        }[status]
        for step in steps:
            order.request_transition(step)
            if step is OrderStatus.PICKING and committed:
                order.mark_reservation_committed()
        return order

    def _rehydrate_event(self, record: Mapping[str, Any]) -> FulfillmentEvent:
        details = record.get("details")
        return FulfillmentEvent(
            event_type=FulfillmentEventType(str(record["type"])),
            occurred_at=datetime.fromisoformat(str(record["at"])),
            order_id=record.get("order_id") if isinstance(record.get("order_id"), str) else None,
            message=str(record["message"]),
            details=details if isinstance(details, dict) else {},
        )

    def _apply_strategy(self, picking: object, shipping: object) -> None:
        if isinstance(picking, str) and picking in _PICKING:
            self._env.facade.use_picking_strategy(_PICKING[picking]())
        if isinstance(shipping, str) and shipping in _SHIPPING:
            self._env.facade.use_shipping_strategy(_SHIPPING[shipping]())

    def _order_record(self, order: Any) -> dict[str, Any]:
        destination = order.destination
        return {
            "id": order.order_id,
            "status": order.status.value,
            "city": destination.city,
            "district": destination.district,
            "line": destination.line,
            "reservation_id": order.reservation_id,
            "committed": order.reservation_committed,
            "items": [{"sku": item.sku, "quantity": item.quantity} for item in order.lines],
        }

    def _event_record(self, event: FulfillmentEvent) -> dict[str, Any]:
        return {
            "type": event.event_type.value,
            "at": event.occurred_at.isoformat(),
            "order_id": event.order_id,
            "message": event.message,
            "details": _jsonable(event.details),
        }

    def _remember_shelves(self, env: SimulationEnvironment | None = None) -> None:
        source = env or self._env
        self._shelves = {
            shelf.shelf_id: {"aisle": shelf.aisle, "bay": shelf.bay}
            for shelf in source.warehouse.shelves()
        }

    def _products(self) -> list[dict[str, Any]]:
        env = self._env
        items: list[dict[str, Any]] = []
        for product in env.warehouse.products():
            sku = product.sku
            shelves = [
                {
                    "shelf_id": row.shelf_id,
                    "quantity": row.quantity,
                    "aisle": row.aisle,
                    "bay": row.bay,
                }
                for row in sorted(env.inventory.find_stock(sku), key=lambda row: (row.aisle, row.bay, row.shelf_id))
            ]
            handling = product.handling_profile()
            items.append(
                {
                    "sku": product.sku,
                    "name": product.name,
                    "handling": handling.value,
                    "handling_label": _HANDLING_LABELS.get(handling, handling.value),
                    "unit_weight_kg": product.unit_weight_kg,
                    "physical": env.warehouse.quantity_of(sku),
                    "available": env.inventory.available_quantity(sku),
                    "reserved": env.inventory.reserved_quantity(sku),
                    "quarantine": sum(
                        row.quantity
                        for row in env.warehouse.all_entries()
                        if row.sku == sku and row.status == "quarantine"
                    ),
                    "damaged": sum(
                        row.quantity
                        for row in env.warehouse.all_entries()
                        if row.sku == sku and row.status == "damaged"
                    ),
                    "shelves": shelves,
                }
            )
        return items

    def _aisles(self, names: Mapping[str, str]) -> list[dict[str, Any]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        placements = self._env.warehouse.all_entries()
        by_shelf: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
        for row in placements:
            shelf_rows = by_shelf.setdefault(row.shelf_id, {})
            key = (row.sku, row.status)
            current = shelf_rows.get(key)
            if current is None:
                shelf_rows[key] = {
                    "sku": row.sku,
                    "name": names.get(row.sku, row.sku),
                    "quantity": row.quantity,
                    "status": row.status,
                    "entries": 1,
                }
            else:
                current["quantity"] = int(current["quantity"]) + row.quantity
                current["entries"] = int(current["entries"]) + 1
        for shelf_id, meta in sorted(self._shelves.items(), key=lambda item: (str(item[1]["aisle"]), int(item[1]["bay"]), item[0])):
            aisle = str(meta["aisle"])
            grouped.setdefault(aisle, []).append(
                {
                    "shelf_id": shelf_id,
                    "bay": meta["bay"],
                    "lines": list(by_shelf.get(shelf_id, {}).values()),
                }
            )
        return [{"aisle": aisle, "shelves": shelves} for aisle, shelves in grouped.items()]

    def _order_view(self, order: Any) -> dict[str, Any]:
        status = order.status
        destination = order.destination
        return {
            "id": order.order_id,
            "status": status.value,
            "status_label": _STATUS_LABELS.get(status, status.value),
            "cancellable": status in _CANCELLABLE,
            "city": destination.city,
            "district": destination.district,
            "line": destination.line,
            "items": [
                {
                    "sku": item.sku,
                    "quantity": item.quantity,
                    "handling": item.handling.value,
                    "handling_label": _HANDLING_LABELS.get(item.handling, item.handling.value),
                }
                for item in order.lines
            ],
        }

    def _event_view(self, event: FulfillmentEvent) -> dict[str, Any]:
        return {
            "type": event.event_type.value,
            "at": event.occurred_at.isoformat(),
            "order_id": event.order_id,
            "message": event.message,
            "details": _jsonable(event.details),
        }

    def _events_since_failure(self, order_id: str) -> tuple[FulfillmentEvent, ...]:
        matched = [event for event in reversed(self._env.facade.events) if event.order_id == order_id]
        if not matched:
            return ()
        return (matched[0],)

    def _picking_key(self) -> str:
        name = self._env.planner.strategy.name
        if name == "FIFO":
            return "fifo"
        if name == "En yakın raf":
            return "nearest"
        return "custom"

    def _shipping_key(self) -> str:
        name = self._env.facade.shipping_strategy.name
        if name == "En düşük maliyet":
            return "lowest"
        if name == "En hızlı teslimat":
            return "fastest"
        if name == "Öncelikli taşıyıcı":
            return "preferred"
        return "custom"


def _rows(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("depo dosyası bozuk")
    if any(not isinstance(row, dict) for row in value):
        raise ValueError("depo dosyası bozuk")
    return value


def _owner_name(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("depo sahibi boş olamaz")
    return value.strip()


def _warehouse_label(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("depo kimliği boş olamaz")
    return value.strip()


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} boş olamaz")
    return value.strip()


def _positive_number(value: object, label: str) -> float:
    if isinstance(value, str):
        try:
            value = float(value.strip().replace(",", "."))
        except ValueError:
            raise ValueError(f"{label} sayı olmalı") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{label} pozitif sayı olmalı")
    return float(value)


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} pozitif tam sayı olmalı")
    return value


def _optional_date(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("son kullanma YYYY-AA-GG olmalı")
    return value


def _non_negative_int(value: object, label: str) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} negatif olamaz")
    return value


def _quantity(value: object) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if type(value) is not int or value <= 0:
        raise ValueError("miktar pozitif tam sayı olmalı")
    return value


def _jsonable(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, PickTask):
        return {"sku": value.sku, "shelf_id": value.shelf_id, "quantity": value.quantity}
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
