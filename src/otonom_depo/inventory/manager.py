"""Stok yönetimi, atomik rezervasyon ve kritik eşik bildirimi (Adım 2)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from otonom_depo.contracts import (
    IInventoryService,
    IStockObserver,
    OrderLine,
    OutOfStockException,
    ShelfCapacityError,
    ShelfStock,
    StockAlert,
    UnknownReservationError,
)
from otonom_depo.domain import Shelf, Warehouse


_EPS = 1e-9


def _text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} boş olamaz")
    return value.strip()


def _positive_int(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} pozitif tam sayı olmalı")
    return value


def _pick_parts(pick: object) -> tuple[str, str, int]:
    if isinstance(pick, tuple) and len(pick) == 3:
        sku, shelf_id, quantity = pick
    else:
        sku = getattr(pick, "sku", None)
        shelf_id = getattr(pick, "shelf_id", None)
        quantity = getattr(pick, "quantity", None)
    if not isinstance(sku, str) or not sku.strip():
        raise ValueError("toplama görevinin sku değeri boş olamaz")
    if not isinstance(shelf_id, str) or not shelf_id.strip():
        raise ValueError("toplama görevinin rafı boş olamaz")
    amount = _positive_int(quantity, "toplama miktarı")
    return sku.strip(), shelf_id.strip(), amount


@dataclass(frozen=True, slots=True)
class _Reservation:
    """Aktif stok kilidi. Yalnızca kesim veya iptal edilene kadar yaşar."""

    reservation_id: str
    order_id: str
    items: tuple[tuple[str, int], ...]


class InventoryManager(IInventoryService):
    """Fiziksel depo üzerinde rezervasyon, stok düşümü ve kritik eşik takibi yapar.

    İş kuralları gereği ekrana basmaz; kritik stok düşümünü kayıtlı
    `IStockObserver` nesnelerine `StockAlert` olarak yayınlar.
    """

    __slots__ = (
        "_warehouse",
        "_clock",
        "_reservations",
        "_thresholds",
        "_observers",
        "_sequence",
    )

    def __init__(
        self,
        warehouse: Warehouse,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(warehouse, Warehouse):
            raise ValueError("depo Warehouse olmalı")
        self._warehouse = warehouse
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._reservations: dict[str, _Reservation] = {}
        self._thresholds: dict[str, int] = {}
        self._observers: list[IStockObserver] = []
        self._sequence = 0

    def available_quantity(self, sku: str) -> int:
        """Rezerve edilmemiş satılabilir miktar (fiziksel stok - aktif rezervasyonlar)."""

        clean_sku = _text(sku, "sku")
        sellable = sum(row.quantity for row in self._warehouse.sellable_placements(clean_sku))
        reserved = self.reserved_quantity(clean_sku)
        return max(0, sellable - reserved)

    def reserved_quantity(self, sku: str) -> int:
        """SKU için aktif rezervasyonlarda kilitli toplam miktar."""

        clean_sku = _text(sku, "sku")
        total = 0
        for reservation in self._reservations.values():
            for item_sku, quantity in reservation.items:
                if item_sku == clean_sku:
                    total += quantity
        return total

    def reserve(self, order_id: str, lines: Sequence[OrderLine]) -> str:
        """Kalemlerin tamamını atomik olarak siparişe kilitler.

        Herhangi bir SKU için satılabilir stok yetersizse `OutOfStockException`
        fırlatır ve hiçbir kalem için kısmi rezervasyon bırakmaz.
        """

        clean_order_id = _text(order_id, "sipariş kimliği")
        stored = tuple(lines)
        if not stored or any(not isinstance(line, OrderLine) for line in stored):
            raise ValueError("en az bir geçerli sipariş kalemi gerekli")

        requested_by_sku: dict[str, int] = {}
        for line in stored:
            requested_by_sku[line.sku] = requested_by_sku.get(line.sku, 0) + line.quantity

        for sku, requested in requested_by_sku.items():
            available = self.available_quantity(sku)
            if requested > available:
                raise OutOfStockException(sku, requested=requested, available=available)

        self._sequence += 1
        reservation_id = f"RSV-{self._sequence:04d}"
        self._reservations[reservation_id] = _Reservation(
            reservation_id=reservation_id,
            order_id=clean_order_id,
            items=tuple(requested_by_sku.items()),
        )
        return reservation_id

    def release_reservation(self, reservation_id: str) -> None:
        """Aktif rezervasyonu iptal edip kilitli stoğu serbest bırakır."""

        key = self._lookup_key(reservation_id)
        if key not in self._reservations:
            raise UnknownReservationError(reservation_id)
        del self._reservations[key]

    def commit_reservation(
        self,
        reservation_id: str,
        *,
        picks: Sequence[object] | None = None,
    ) -> None:
        """Rezervasyonu kesin fiziksel stok düşümüne çevirir ve eşikleri denetler.

        `picks` verilirse düşüm bu raf listesinden yapılır. Verilmezse en eski
        girişten düşülür. Gözlemci hata verirse düşülen mal yerine konur ve
        rezervasyon durur.
        """

        key = self._lookup_key(reservation_id)
        reservation = self._reservations.get(key)
        if reservation is None:
            raise UnknownReservationError(reservation_id)

        movements: list[tuple[str, int, str]] = []
        removed = False
        try:
            if picks is None:
                for sku, quantity in reservation.items:
                    physical = self._warehouse.quantity_of(sku)
                    if physical < quantity:
                        raise OutOfStockException(sku, requested=quantity, available=physical)
                for sku, quantity in reservation.items:
                    self._deduct_from_warehouse(sku, quantity, movements)
            else:
                self._deduct_picks(reservation, picks, movements)
            del self._reservations[key]
            removed = True
            for sku, _ in reservation.items:
                self._notify_if_critical(sku)
        except Exception:
            self._restore_movements(movements)
            if removed:
                self._reservations[key] = reservation
            raise

    def receive_stock(self, sku: str, quantity: int) -> None:
        """Tedarik girişini kapasitesi uygun ilk rafa yerleştirir."""

        clean_sku = _text(sku, "sku")
        amount = _positive_int(quantity, "miktar")
        self._warehouse.product(clean_sku)
        received_at = self._clock()
        if received_at.tzinfo is None:
            raise ValueError("received_at saat dilimi taşımalı")

        for shelf_id, part in self._plan_receipt(clean_sku, amount):
            self._warehouse.place(clean_sku, part, shelf_id, received_at)

    def receive_stock_batch(self, items: Sequence[tuple[str, int]]) -> None:
        """Birden fazla kalemi ön kapasite simülasyonuyla atomik olarak raflara yerleştirir."""

        raw_items = tuple(items)
        if not raw_items:
            raise ValueError("en az bir geçerli mal kabul kalemi gerekli")

        aggregated: dict[str, int] = {}
        for entry in raw_items:
            if not isinstance(entry, tuple) or len(entry) != 2:
                raise ValueError("her kalem (sku, miktar) ikilisi olmalı")
            raw_sku, raw_qty = entry
            clean_sku = _text(raw_sku, "sku")
            amount = _positive_int(raw_qty, "miktar")
            self._warehouse.product(clean_sku)
            aggregated[clean_sku] = aggregated.get(clean_sku, 0) + amount

        received_at = self._clock()
        if received_at.tzinfo is None:
            raise ValueError("received_at saat dilimi taşımalı")

        shelves: tuple[Shelf, ...] = tuple(self._warehouse._shelves.values())
        remaining_weight = {
            shelf.shelf_id: shelf.max_weight_kg - shelf.used_weight_kg for shelf in shelves
        }
        remaining_volume = {
            shelf.shelf_id: shelf.max_volume_m3 - shelf.used_volume_m3 for shelf in shelves
        }
        existing_by_sku = {
            sku: {row.shelf_id for row in self._warehouse.placements_of(sku)}
            for sku in aggregated
        }

        placement_plan: list[tuple[str, int, str]] = []
        for sku, amount in aggregated.items():
            product = self._warehouse.product(sku)
            extra_weight = product.weight_of(amount)
            extra_volume = product.volume_of(amount)
            existing_ids = existing_by_sku[sku]
            ordered_shelves = [s for s in shelves if s.shelf_id in existing_ids] + [
                s for s in shelves if s.shelf_id not in existing_ids
            ]

            chosen_shelf_id: str | None = None
            for shelf in ordered_shelves:
                weight_ok = extra_weight <= remaining_weight[shelf.shelf_id] + _EPS
                volume_ok = extra_volume <= remaining_volume[shelf.shelf_id] + _EPS
                if weight_ok and volume_ok:
                    chosen_shelf_id = shelf.shelf_id
                    break

            if chosen_shelf_id is None:
                raise ShelfCapacityError(sku, amount)

            remaining_weight[chosen_shelf_id] -= extra_weight
            remaining_volume[chosen_shelf_id] -= extra_volume
            existing_by_sku[sku].add(chosen_shelf_id)
            placement_plan.append((sku, amount, chosen_shelf_id))

        for sku, amount, shelf_id in placement_plan:
            self._warehouse.place(sku, amount, shelf_id, received_at)

    def find_stock(self, sku: str) -> tuple[ShelfStock, ...]:
        """SKU'nun miktarı sıfırdan büyük raf yerleşimlerini döndürür."""

        clean_sku = _text(sku, "sku")
        return tuple(row for row in self._warehouse.sellable_placements(clean_sku) if row.quantity > 0)

    def set_reorder_threshold(self, sku: str, threshold: int) -> None:
        """SKU için kritik stok eşiğini tanımlar."""

        clean_sku = _text(sku, "sku")
        if type(threshold) is not int or threshold < 0:
            raise ValueError("eşik negatif olamaz")
        self._thresholds[clean_sku] = threshold

    def reorder_threshold(self, sku: str) -> int | None:
        """Tanımlı eşik. Eşik yoksa otomatik tedarik bu SKU için susar."""

        return self._thresholds.get(_text(sku, "sku"))

    def attach(self, observer: IStockObserver) -> None:
        """Kritik stok gözlemcisi kaydeder."""

        if not isinstance(observer, IStockObserver):
            raise ValueError("gözlemci IStockObserver olmalı")
        if observer not in self._observers:
            self._observers.append(observer)

    def detach(self, observer: IStockObserver) -> None:
        """Kritik stok gözlemcisinin kaydını siler."""

        if observer in self._observers:
            self._observers.remove(observer)

    def locks(self) -> tuple[tuple[str, str, tuple[tuple[str, int], ...]], ...]:
        """Aktif kilitler: rezervasyon kimliği, sipariş kimliği, kalemler."""

        return tuple(
            (item.reservation_id, item.order_id, item.items) for item in self._reservations.values()
        )

    def restore_lock(self, reservation_id: str, order_id: str, items: Sequence[tuple[str, int]]) -> None:
        """Diskten okunan aktif kilidi geri koyar. Yeni mal kabulü yapmaz."""

        key = self._lookup_key(reservation_id)
        clean_order_id = _text(order_id, "sipariş kimliği")
        if not key:
            raise ValueError("rezervasyon kimliği boş olamaz")
        if key in self._reservations:
            raise ValueError(f"rezervasyon zaten var: {key}")
        requested: dict[str, int] = {}
        for sku, quantity in items:
            clean_sku = _text(sku, "sku")
            amount = _positive_int(quantity, "miktar")
            requested[clean_sku] = requested.get(clean_sku, 0) + amount
        for sku, amount in requested.items():
            available = self.available_quantity(sku)
            if amount > available:
                raise OutOfStockException(sku, requested=amount, available=available)
        self._reservations[key] = _Reservation(
            reservation_id=key,
            order_id=clean_order_id,
            items=tuple(requested.items()),
        )
        self.remember_reservation_id(key)

    def remember_reservation_id(self, reservation_id: str) -> None:
        """Sonraki rezervasyon numarası, görülen kimliğin üstünden devam eder."""

        key = self._lookup_key(reservation_id)
        prefix = "RSV-"
        if key.startswith(prefix) and key.removeprefix(prefix).isdigit():
            self._sequence = max(self._sequence, int(key.removeprefix(prefix)))

    @staticmethod
    def _lookup_key(reservation_id: str) -> str:
        if not isinstance(reservation_id, str):
            raise ValueError("rezervasyon kimliği metin olmalı")
        return reservation_id.strip()

    def _deduct_from_warehouse(
        self,
        sku: str,
        quantity: int,
        movements: list[tuple[str, int, str]] | None = None,
    ) -> None:
        placements = sorted(
            self._warehouse.placements_of(sku),
            key=lambda row: (row.received_at, row.aisle, row.bay, row.shelf_id),
        )
        remaining = quantity
        for row in placements:
            if remaining == 0:
                break
            used = min(row.quantity, remaining)
            self._warehouse.take(sku, used, row.shelf_id)
            if movements is not None:
                movements.append((sku, used, row.shelf_id))
            remaining -= used

    def _deduct_picks(
        self,
        reservation: _Reservation,
        picks: Sequence[object],
        movements: list[tuple[str, int, str]],
    ) -> None:
        expected = dict(reservation.items)
        actual: dict[str, int] = {}
        parsed: list[tuple[str, str, int]] = []
        for pick in picks:
            sku, shelf_id, quantity = _pick_parts(pick)
            parsed.append((sku, shelf_id, quantity))
            actual[sku] = actual.get(sku, 0) + quantity
        if actual != expected:
            raise ValueError("toplama planı rezervasyon miktarıyla uyuşmuyor")
        for sku, shelf_id, quantity in parsed:
            self._warehouse.take(sku, quantity, shelf_id)
            movements.append((sku, quantity, shelf_id))

    def _restore_movements(self, movements: Sequence[tuple[str, int, str]]) -> None:
        if not movements:
            return
        received_at = self._clock()
        if received_at.tzinfo is None:
            raise ValueError("received_at saat dilimi taşımalı")
        for sku, quantity, shelf_id in reversed(tuple(movements)):
            self._warehouse.place(sku, quantity, shelf_id, received_at)

    def _plan_receipt(self, sku: str, amount: int) -> tuple[tuple[str, int], ...]:
        """Tek rafa sığıyorsa oraya, sığmıyorsa raflara bölerek yerleştirme planı.

        Plan bitmeden rafa mal konmaz. Toplam sığmazsa hiçbir satır dönmez,
        `ShelfCapacityError` fırlatılır.
        """

        product = self._warehouse.product(sku)
        shelves = self._candidate_shelves(sku)
        for shelf in shelves:
            if self._units_that_fit(shelf, product) >= amount:
                return ((shelf.shelf_id, amount),)
        remaining = amount
        plan: list[tuple[str, int]] = []
        used_extra: dict[str, tuple[float, float]] = {}
        for shelf in shelves:
            if remaining == 0:
                break
            already_w, already_v = used_extra.get(shelf.shelf_id, (0.0, 0.0))
            room = self._units_that_fit(shelf, product, extra_weight=already_w, extra_volume=already_v)
            if room <= 0:
                continue
            part = min(room, remaining)
            plan.append((shelf.shelf_id, part))
            used_extra[shelf.shelf_id] = (
                already_w + product.weight_of(part),
                already_v + product.volume_of(part),
            )
            remaining -= part
        if remaining > 0:
            raise ShelfCapacityError(sku, amount)
        return tuple(plan)

    @staticmethod
    def _units_that_fit(
        shelf: Shelf,
        product: object,
        *,
        extra_weight: float = 0.0,
        extra_volume: float = 0.0,
    ) -> int:
        weight_left = shelf.max_weight_kg - shelf.used_weight_kg - extra_weight
        volume_left = shelf.max_volume_m3 - shelf.used_volume_m3 - extra_volume
        unit_weight = getattr(product, "unit_weight_kg")
        unit_volume = getattr(product, "unit_volume_m3")
        if unit_weight <= 0 or unit_volume <= 0 or weight_left <= _EPS or volume_left <= _EPS:
            return 0
        by_weight = int((weight_left / unit_weight) + _EPS)
        by_volume = int((volume_left / unit_volume) + _EPS)
        return max(0, min(by_weight, by_volume))

    def _notify_if_critical(self, sku: str) -> None:
        threshold = self._thresholds.get(sku)
        if threshold is None:
            return
        available = self.available_quantity(sku)
        if available < threshold:
            alert = StockAlert(sku=sku, available_quantity=available, threshold=threshold)
            for observer in tuple(self._observers):
                observer.on_stock_critical(alert)

    def _candidate_shelves(self, sku: str) -> tuple[Shelf, ...]:
        shelves: tuple[Shelf, ...] = tuple(self._warehouse._shelves.values())
        existing_ids = {row.shelf_id for row in self._warehouse.placements_of(sku)}
        preferred = [shelf for shelf in shelves if shelf.shelf_id in existing_ids]
        others = [shelf for shelf in shelves if shelf.shelf_id not in existing_ids]
        return tuple(preferred + others)
