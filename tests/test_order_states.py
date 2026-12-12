"""Adım 3 durum sınıfları: izinli geçişler, ret, rezervasyon şartı ve Order bağlantısı."""

from dataclasses import dataclass
import unittest

from otonom_depo import (
    CancelledState,
    IOrderState,
    InvalidOrderTransitionError,
    InventoryManager,
    OrderStatus,
    PackedState,
    PendingState,
    PickingState,
    ShippedState,
    build_demo_order,
    load_demo_warehouse,
)
from otonom_depo.domain import order as order_module


@dataclass
class _Context:
    order_id: str = "ORD-T"
    reservation_id: str | None = "RSV-T"


_ALLOWED: dict[type[IOrderState], set[OrderStatus]] = {
    PendingState: {OrderStatus.PICKING, OrderStatus.CANCELLED},
    PickingState: {OrderStatus.PACKED, OrderStatus.CANCELLED},
    PackedState: {OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    ShippedState: set(),
    CancelledState: set(),
}


class TestStateClasses(unittest.TestCase):
    def test_interface_cannot_be_constructed(self) -> None:
        with self.assertRaises(TypeError):
            IOrderState()

    def test_each_state_reports_its_status(self) -> None:
        expected = {
            PendingState: OrderStatus.PENDING,
            PickingState: OrderStatus.PICKING,
            PackedState: OrderStatus.PACKED,
            ShippedState: OrderStatus.SHIPPED,
            CancelledState: OrderStatus.CANCELLED,
        }
        for kind, status in expected.items():
            with self.subTest(kind=kind.__name__):
                self.assertIs(kind().status, status)

    def test_every_pair_follows_the_locked_rules(self) -> None:
        context = _Context()
        for kind, allowed in _ALLOWED.items():
            for target in OrderStatus:
                with self.subTest(state=kind.__name__, target=target.name):
                    state = kind()
                    if target in allowed:
                        self.assertIs(state.handle(context, target).status, target)
                    else:
                        with self.assertRaises(InvalidOrderTransitionError) as caught:
                            state.handle(context, target)
                        self.assertIs(caught.exception.current, state.status)
                        self.assertIs(caught.exception.target, target)

    def test_packing_needs_a_reservation(self) -> None:
        with self.assertRaises(InvalidOrderTransitionError):
            PickingState().handle(_Context(reservation_id=None), OrderStatus.PACKED)
        self.assertIsInstance(PickingState().handle(_Context(), OrderStatus.PACKED), PackedState)

    def test_only_open_states_accept_a_reservation(self) -> None:
        self.assertTrue(PendingState().accepts_reservation)
        self.assertTrue(PickingState().accepts_reservation)
        for kind in (PackedState, ShippedState, CancelledState):
            with self.subTest(kind=kind.__name__):
                self.assertFalse(kind().accepts_reservation)


class TestOrderUsesStates(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouse = load_demo_warehouse()
        self.inventory = InventoryManager(self.warehouse)
        self.order = build_demo_order(self.warehouse)

    def test_temporary_guard_is_gone(self) -> None:
        self.assertFalse(hasattr(order_module, "_ContractTransitionGuard"))
        self.assertIsInstance(self.order.state, PendingState)

    def test_rejected_request_keeps_state(self) -> None:
        before = self.order.state
        with self.assertRaises(InvalidOrderTransitionError):
            self.order.request_transition(OrderStatus.SHIPPED)
        self.assertIs(self.order.state, before)
        self.assertIs(self.order.status, OrderStatus.PENDING)

    def test_full_path_with_inventory(self) -> None:
        reservation = self.inventory.reserve(self.order.order_id, self.order.lines)
        self.order.bind_reservation(reservation)
        self.order.request_transition(OrderStatus.PICKING)
        self.assertIsInstance(self.order.state, PickingState)
        self.inventory.commit_reservation(reservation)
        self.order.request_transition(OrderStatus.PACKED)
        self.order.request_transition(OrderStatus.SHIPPED)
        self.assertIsInstance(self.order.state, ShippedState)
        self.assertEqual(self.inventory.available_quantity("SKU-SU"), 48)
        with self.assertRaises(InvalidOrderTransitionError):
            self.order.request_transition(OrderStatus.CANCELLED)

    def test_reservation_cannot_be_bound_after_packing(self) -> None:
        self.order.bind_reservation("RSV-1")
        self.order.request_transition(OrderStatus.PICKING)
        self.order.request_transition(OrderStatus.PACKED)
        other = build_demo_order(self.warehouse)
        other.request_transition(OrderStatus.CANCELLED)
        with self.assertRaises(ValueError):
            other.bind_reservation("RSV-2")

    def test_cancel_from_packed_clears_reservation(self) -> None:
        self.order.bind_reservation("RSV-1")
        self.order.request_transition(OrderStatus.PICKING)
        self.order.request_transition(OrderStatus.PACKED)
        self.order.request_transition(OrderStatus.CANCELLED)
        self.assertIsInstance(self.order.state, CancelledState)
        self.assertIsNone(self.order.reservation_id)


if __name__ == "__main__":
    unittest.main()
