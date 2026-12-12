"""Raf toplama stratejileri (Strategy kalıbı).

`find_stock` yerleşimleri sırasız döndürür. Hangi raftan önce alınacağına
strateji karar verir. Planlayıcı stratejinin adını sormaz; yalnızca
`arrange` metodunu çağırır, böylece strateji çalışırken değiştirilebilir.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass

from otonom_depo.contracts import (
    IInventoryService,
    IOrder,
    OrderStatus,
    OutOfStockException,
    ShelfStock,
)


class IPickingStrategy(ABC):
    """Yerleşimleri toplama sırasına dizer. Girdiyi değiştirmez."""

    __slots__ = ()

    @property
    @abstractmethod
    def name(self) -> str:
        """Simülasyonda gösterilecek kısa ad."""

    @abstractmethod
    def arrange(self, placements: Sequence[ShelfStock]) -> tuple[ShelfStock, ...]:
        """Önce gidilecek raf başta olacak şekilde yeni bir tuple döndürür."""


def _checked(placements: Sequence[ShelfStock]) -> tuple[ShelfStock, ...]:
    rows = tuple(placements)
    if any(not isinstance(row, ShelfStock) for row in rows):
        raise ValueError("yerleşimler ShelfStock olmalı")
    return rows


class FifoStrategy(IPickingStrategy):
    """İlk giren ilk çıkar: en eski giriş tarihli raf önce.

    Tarih eşitse koridor, göz ve raf kimliği sırayı sabitler.
    """

    __slots__ = ()

    @property
    def name(self) -> str:
        return "FIFO"

    def arrange(self, placements: Sequence[ShelfStock]) -> tuple[ShelfStock, ...]:
        return tuple(
            sorted(
                _checked(placements),
                key=lambda row: (row.received_at, row.aisle, row.bay, row.shelf_id),
            )
        )


class NearestShelfStrategy(IPickingStrategy):
    """En yakın raf önce.

    Toplayıcı A koridorunun 1. gözünden başlar; yakınlık önce koridor, sonra
    göz numarasıyla ölçülür. Aynı konumda eski giriş önce gelir.
    """

    __slots__ = ()

    @property
    def name(self) -> str:
        return "En yakın raf"

    def arrange(self, placements: Sequence[ShelfStock]) -> tuple[ShelfStock, ...]:
        return tuple(
            sorted(
                _checked(placements),
                key=lambda row: (row.aisle, row.bay, row.received_at, row.shelf_id),
            )
        )


@dataclass(frozen=True, slots=True)
class PickTask:
    """Toplayıcıya verilen tek iş: şu raftan şu kadar al."""

    sku: str
    shelf_id: str
    quantity: int

    def __post_init__(self) -> None:
        if not self.sku.strip() or not self.shelf_id.strip():
            raise ValueError("sku ve raf boş olamaz")
        if type(self.quantity) is not int or self.quantity <= 0:
            raise ValueError("miktar pozitif tam sayı olmalı")


class PickingPlanner:
    """Siparişin toplama listesini seçili stratejiyle çıkarır.

    Diyagramdaki PickingState -> IPickingStrategy bağını bu sınıf taşır:
    liste yalnızca PICKING durumundaki sipariş için çıkarılır. Durum nesnesi
    strateji tutmaz, böylece geçiş kuralları saf kalır.

    Plan rafa dokunmaz. Fiziksel düşüm Adım 2'deki commit_reservation ile olur.
    """

    __slots__ = ("_inventory", "_strategy")

    def __init__(self, inventory: IInventoryService, strategy: IPickingStrategy) -> None:
        if not isinstance(inventory, IInventoryService):
            raise ValueError("stok servisi IInventoryService olmalı")
        self._inventory = inventory
        self._strategy = self._valid(strategy)

    @property
    def strategy(self) -> IPickingStrategy:
        return self._strategy

    def use(self, strategy: IPickingStrategy) -> None:
        """Stratejiyi çalışırken değiştirir."""

        self._strategy = self._valid(strategy)

    def plan_line(self, sku: str, quantity: int) -> tuple[PickTask, ...]:
        """Tek SKU için raf raf toplama listesi.

        Raflardaki fiziksel toplam yetmezse OutOfStockException fırlatılır.
        """

        if type(quantity) is not int or quantity <= 0:
            raise ValueError("miktar pozitif tam sayı olmalı")
        ordered = self._strategy.arrange(self._inventory.find_stock(sku))
        tasks: list[PickTask] = []
        remaining = quantity
        for row in ordered:
            if remaining == 0:
                break
            used = min(row.quantity, remaining)
            tasks.append(PickTask(row.sku, row.shelf_id, used))
            remaining -= used
        if remaining > 0:
            raise OutOfStockException(sku, requested=quantity, available=quantity - remaining)
        return tuple(tasks)

    def plan(self, order: IOrder) -> tuple[PickTask, ...]:
        """Siparişin bütün kalemleri için toplama listesi. Kalem sırası korunur."""

        if not isinstance(order, IOrder):
            raise ValueError("sipariş IOrder olmalı")
        if order.status is not OrderStatus.PICKING:
            raise ValueError(f"{order.order_id}: toplama listesi yalnızca PICKING durumunda çıkarılır")
        needed: dict[str, int] = {}
        for line in order.lines:
            needed[line.sku] = needed.get(line.sku, 0) + line.quantity
        tasks: list[PickTask] = []
        for sku, quantity in needed.items():
            tasks.extend(self.plan_line(sku, quantity))
        return tuple(tasks)

    @staticmethod
    def _valid(strategy: IPickingStrategy) -> IPickingStrategy:
        if not isinstance(strategy, IPickingStrategy):
            raise ValueError("strateji IPickingStrategy olmalı")
        return strategy
