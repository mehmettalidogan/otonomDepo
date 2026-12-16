"""Otonom depo simülasyon döngüsü ve terminal arayüzü (Adım 4)."""

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import sys
from typing import TextIO

from otonom_depo.contracts import (
    Address,
    IShippingProvider,
    OrderStatus,
    OutOfStockException,
    ShippingRejectedError,
)
from otonom_depo.domain import (
    Order,
    OrderBuilder,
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
from otonom_depo.picking import FifoStrategy, NearestShelfStrategy, PickingPlanner
from otonom_depo.shipping import (
    ColdChainLogisticsProvider,
    FastestShippingStrategy,
    FragileExpressProvider,
    LowestCostShippingStrategy,
    PreferredCarrierStrategy,
    StandardCargoProvider,
)


@dataclass
class SimulationEnvironment:
    """Simülasyonun üzerinde çalıştığı tüm depo bileşenleri."""

    warehouse: Warehouse
    inventory: InventoryManager
    planner: PickingPlanner
    restock_observer: AutoRestockObserver
    providers: tuple[IShippingProvider, ...]
    facade: FulfillmentFacade
    orders: dict[str, Order]


def create_empty_environment(
    *,
    clock: Callable[[], datetime] | None = None,
    warehouse_id: str,
) -> SimulationEnvironment:
    """Ürünsüz ve rafsız bir depo oturumu kurar."""

    now_fn = clock or (lambda: datetime.now(timezone.utc))
    return _assemble(Warehouse(warehouse_id), now_fn)


def create_default_environment(
    *,
    clock: Callable[[], datetime] | None = None,
    warehouse_id: str = "WH-ANKARA",
) -> SimulationEnvironment:
    """Örnek depo düzeniyle hazır bir simülasyon ortamı kurar."""

    now_fn = clock or (lambda: datetime.now(timezone.utc))
    environment = _assemble(load_demo_warehouse(warehouse_id), now_fn)
    environment.inventory.set_reorder_threshold("SKU-SU", 15)
    environment.inventory.set_reorder_threshold("SKU-VAZO", 5)
    environment.inventory.set_reorder_threshold("SKU-ASI", 10)
    return environment


def _assemble(warehouse: Warehouse, clock: Callable[[], datetime]) -> SimulationEnvironment:
    inventory = InventoryManager(warehouse, clock=clock)
    restock_observer = AutoRestockObserver(default_order_quantity=10, inventory=inventory)
    planner = PickingPlanner(inventory, FifoStrategy())
    providers: tuple[IShippingProvider, ...] = (
        StandardCargoProvider(),
        FragileExpressProvider(),
        ColdChainLogisticsProvider(),
    )
    facade = FulfillmentFacade(
        inventory,
        planner,
        LowestCostShippingStrategy(),
        providers,
        restock_observer=restock_observer,
        clock=clock,
    )
    return SimulationEnvironment(
        warehouse=warehouse,
        inventory=inventory,
        planner=planner,
        restock_observer=restock_observer,
        providers=providers,
        facade=facade,
        orders={},
    )


def _write_line(out: TextIO, text: str = "") -> None:
    out.write(f"{text}\n")


def _print_events(out: TextIO, events: Sequence[FulfillmentEvent]) -> None:
    for event in events:
        order_tag = event.order_id or "-"
        _write_line(out, f"  [{event.event_type.value}] ({order_tag}) {event.message}")


def _print_stock_summary(out: TextIO, env: SimulationEnvironment) -> None:
    _write_line(out, f"Depo Durumu ({env.warehouse.warehouse_id}):")
    for sku in ("SKU-SU", "SKU-VAZO", "SKU-ASI"):
        physical = env.warehouse.quantity_of(sku)
        available = env.inventory.available_quantity(sku)
        reserved = env.inventory.reserved_quantity(sku)
        shelves = ", ".join(
            f"{row.shelf_id}:{row.quantity}" for row in sorted(env.inventory.find_stock(sku), key=lambda r: r.shelf_id)
        )
        _write_line(
            out,
            f"  - {sku}: fiziksel={physical}, satılabilir={available}, rezerve={reserved} | raflar=[{shelves}]",
        )


def run_auto_demo(
    *,
    output: TextIO | None = None,
    clock: Callable[[], datetime] | None = None,
    environment: SimulationEnvironment | None = None,
) -> tuple[FulfillmentEvent, ...]:
    """Örnek depo üzerinde tüm ana senaryoları adım adım simüle eder.

    `environment` verilirse senaryolar o oturumda çalışır. Verilmezse yeni bir
    örnek depo kurulur. İş kuralları yine `FulfillmentFacade` üzerindedir.
    """

    out = output or sys.stdout
    env = environment if environment is not None else create_default_environment(clock=clock)

    _write_line(out, "=== otonomDepo Simülasyon Döngüsü (Otomatik Demo) ===")
    _print_stock_summary(out, env)

    # Senaryo 1: Örnek sipariş ORD-1001 (Standart + Kırılgan -> En düşük maliyet: Hassas Ekspres)
    _write_line(out, "\n[Senaryo 1] ORD-1001 (Su + Vazo) — En Düşük Maliyet & FIFO")
    order_1 = build_demo_order(env.warehouse)
    env.orders[order_1.order_id] = order_1
    res_1 = env.facade.fulfill(order_1)
    _print_events(out, res_1.events)

    # Senaryo 2: Soğuk zincir + Kritik stok düşümü & Otomatik tedarik
    _write_line(out, "\n[Senaryo 2] ORD-1002 (Vazo x2 + Aşı x3) — Soğuk Zincir & Kritik Stok Tedariki")
    order_2 = (
        OrderBuilder()
        .with_id("ORD-1002")
        .ship_to(Address("İstanbul", "Kadıköy", "Bağdat Cad. No:42"))
        .add_item(env.warehouse.product("SKU-VAZO"), 2)
        .add_item(env.warehouse.product("SKU-ASI"), 3)
        .build()
    )
    env.orders[order_2.order_id] = order_2
    res_2 = env.facade.fulfill(order_2)
    _print_events(out, res_2.events)

    # Senaryo 3: Stok yetersizliği -> atomik ret, kısmi rezervasyon yok
    _write_line(out, "\n[Senaryo 3] ORD-1003 (Yetersiz Stok) — Atomik Rezervasyon Reddi")
    order_3 = (
        OrderBuilder()
        .with_id("ORD-1003")
        .ship_to(Address("İzmir", "Konak", "Kordon Boyu No:5"))
        .add_item(env.warehouse.product("SKU-SU"), 5)
        .add_item(env.warehouse.product("SKU-VAZO"), 99)
        .build()
    )
    env.orders[order_3.order_id] = order_3
    before_3 = len(env.facade.events)
    try:
        env.facade.fulfill(order_3)
    except OutOfStockException as error:
        _write_line(out, f"  Beklenen stok hatası yakalandı: {error} | durum={order_3.status.value}")
    _print_events(out, env.facade.events[before_3:])

    # Senaryo 4: Strateji değişimi + PICKING iptalinde rezervasyon çözme
    _write_line(out, "\n[Senaryo 4] Strateji Değişimi (En Yakın Raf + En Hızlı Kargo) & İptal")
    env.facade.use_picking_strategy(NearestShelfStrategy())
    env.facade.use_shipping_strategy(FastestShippingStrategy())

    order_4 = (
        OrderBuilder()
        .with_id("ORD-1004")
        .ship_to(Address("Ankara", "Yenimahalle", "İvedik OSB No:12"))
        .add_item(env.warehouse.product("SKU-SU"), 4)
        .build()
    )
    env.orders[order_4.order_id] = order_4
    res_4 = env.facade.fulfill(order_4)
    _print_events(out, res_4.events)

    order_5 = (
        OrderBuilder()
        .with_id("ORD-1005")
        .ship_to(Address("Bursa", "Nilüfer", "FSM Bulvarı No:7"))
        .add_item(env.warehouse.product("SKU-ASI"), 5)
        .build()
    )
    env.orders[order_5.order_id] = order_5
    rsv_5 = env.inventory.reserve(order_5.order_id, order_5.lines)
    order_5.bind_reservation(rsv_5)
    order_5.request_transition(OrderStatus.PICKING)
    res_5 = env.facade.cancel(order_5)
    _print_events(out, res_5.events)

    _write_line(out, "\n=== Simülasyon Özeti ===")
    _print_stock_summary(out, env)
    _write_line(out, f"Toplam Kritik Stok Uyarısı: {len(env.restock_observer.alerts)}")
    _write_line(out, f"Toplam Otomatik Tedarik Emri: {len(env.restock_observer.orders)}")
    return env.facade.events


def run_interactive(
    *,
    input_fn: Callable[[str], str] = input,
    output: TextIO | None = None,
    clock: Callable[[], datetime] | None = None,
) -> SimulationEnvironment:
    """Kullanıcının komutlarla yönetebildiği etkileşimli simülasyon döngüsü."""

    out = output or sys.stdout
    env = create_default_environment(clock=clock)
    sequence = 2000

    _write_line(out, "=== otonomDepo Etkileşimli Simülasyon ===")
    while True:
        _write_line(
            out,
            "\n[1] Stok/Raf Durumu  [2] Yeni Sipariş İşle  [3] Sipariş İptal  "
            "[4] Strateji Değiştir  [5] Olay Günlüğü  [6] Demo Çalıştır  [0] Çıkış",
        )
        _write_line(
            out,
            f"Aktif Stratejiler: Toplama={env.planner.strategy.name} | Kargo={env.facade.shipping_strategy.name}",
        )
        try:
            choice = input_fn("Seçiminiz: ").strip()
        except EOFError:
            break

        if choice == "0":
            _write_line(out, "Simülasyon sonlandırıldı.")
            break
        if choice == "1":
            _print_stock_summary(out, env)
        elif choice == "2":
            sequence += 1
            order_id = f"ORD-{sequence}"
            city = input_fn("Teslimat şehri (ör. Ankara): ").strip() or "Ankara"
            sku = (input_fn("SKU (SKU-SU / SKU-VAZO / SKU-ASI): ").strip() or "SKU-SU").upper()
            raw_qty = input_fn("Miktar: ").strip() or "1"
            try:
                qty = int(raw_qty)
                product = env.warehouse.product(sku)
                order = (
                    OrderBuilder()
                    .with_id(order_id)
                    .ship_to(Address(city, "Merkez", "Simülasyon Cad. No:1"))
                    .add_item(product, qty)
                    .build()
                )
                env.orders[order.order_id] = order
                result = env.facade.fulfill(order)
                _print_events(out, result.events)
            except (ValueError, OutOfStockException, ShippingRejectedError) as error:
                _write_line(out, f"İşlem başarısız: {error}")
        elif choice == "3":
            target_id = input_fn("İptal edilecek sipariş ID: ").strip()
            order = env.orders.get(target_id)
            if order is None:
                _write_line(out, f"Sipariş bulunamadı: {target_id}")
                continue
            try:
                result = env.facade.cancel(order)
                _print_events(out, result.events)
            except Exception as error:
                _write_line(out, f"İptal başarısız: {error}")
        elif choice == "4":
            pick_choice = input_fn("Toplama stratejisi ([1] FIFO / [2] En yakın raf): ").strip()
            if pick_choice == "1":
                env.facade.use_picking_strategy(FifoStrategy())
            elif pick_choice == "2":
                env.facade.use_picking_strategy(NearestShelfStrategy())
            ship_choice = input_fn(
                "Kargo stratejisi ([1] En düşük maliyet / [2] En hızlı / [3] Öncelikli): "
            ).strip()
            if ship_choice == "1":
                env.facade.use_shipping_strategy(LowestCostShippingStrategy())
            elif ship_choice == "2":
                env.facade.use_shipping_strategy(FastestShippingStrategy())
            elif ship_choice == "3":
                env.facade.use_shipping_strategy(
                    PreferredCarrierStrategy(("Soğuk Zincir Lojistik", "Hassas Ekspres"))
                )
            _write_line(
                out,
                f"Güncellendi -> Toplama={env.planner.strategy.name}, Kargo={env.facade.shipping_strategy.name}",
            )
        elif choice == "5":
            if not env.facade.events:
                _write_line(out, "Henüz kayıtlı olay yok.")
            else:
                _print_events(out, env.facade.events)
        elif choice == "6":
            run_auto_demo(output=out, clock=None)
        else:
            _write_line(out, "Geçersiz seçim.")

    return env


def main(argv: Sequence[str] | None = None) -> int:
    """Komut satırı giriş noktası."""

    parser = argparse.ArgumentParser(
        prog="python -m otonom_depo.simulation",
        description="otonomDepo Adım 4 simülasyon döngüsü",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--auto",
        action="store_true",
        help="Otomatik demo senaryolarını çalıştırır (varsayılan)",
    )
    mode.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Etkileşimli terminal simülasyonunu başlatır",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.interactive:
        run_interactive()
    else:
        run_auto_demo()
    return 0
