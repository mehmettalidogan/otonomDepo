"""Sipariş karşılama olay şeması ve sonuç modeli (Adım 4)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType

from otonom_depo.contracts import OrderStatus, Shipment
from otonom_depo.picking import PickTask


class FulfillmentEventType(Enum):
    """Cephe katmanında yayınlanan sabit olay tipleri."""

    ORDER_RESERVED = "order_reserved"
    ORDER_STATUS_CHANGED = "order_status_changed"
    PICK_PLAN_CREATED = "pick_plan_created"
    STOCK_COMMITTED = "stock_committed"
    STOCK_CRITICAL = "stock_critical"
    RESTOCK_ORDERED = "restock_ordered"
    SHIPMENT_CREATED = "shipment_created"
    SHIPMENT_REJECTED_AFTER_PACK = "shipment_rejected_after_pack"
    ORDER_CANCELLED = "order_cancelled"
    ORDER_RESTOCKED = "order_restocked"
    FULFILLMENT_FAILED = "fulfillment_failed"


@dataclass(frozen=True, slots=True)
class FulfillmentEvent:
    """İş katmanından gelen değişmez olay kaydı. Simülasyon katmanı bunu gösterir."""

    event_type: FulfillmentEventType
    occurred_at: datetime
    order_id: str | None
    message: str
    details: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.event_type, FulfillmentEventType):
            raise ValueError("event_type FulfillmentEventType olmalı")
        if self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at saat dilimi taşımalı")
        if self.order_id is not None and (not isinstance(self.order_id, str) or not self.order_id.strip()):
            raise ValueError("order_id boş metin olamaz")
        if not isinstance(self.message, str) or not self.message.strip():
            raise ValueError("message boş olamaz")
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))


@dataclass(frozen=True, slots=True)
class FulfillmentResult:
    """Tek bir karşılama veya iptal çağrısının özeti."""

    order_id: str
    status: OrderStatus
    pick_tasks: tuple[PickTask, ...]
    shipment: Shipment | None
    events: tuple[FulfillmentEvent, ...]
