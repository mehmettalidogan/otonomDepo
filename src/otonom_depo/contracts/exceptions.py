"""Arayüzlerin fırlatmayı taahhüt ettiği hatalar. İş kuralının gövdesi sonraki adımlardadır."""

from otonom_depo.contracts.enums import OrderStatus


class OutOfStockException(Exception):
    """Rezervasyon, istenen miktarın tamamını kilitleyemediğinde."""

    def __init__(self, sku: str, requested: int, available: int) -> None:
        self.sku = sku
        self.requested = requested
        self.available = available
        super().__init__(f"{sku}: istenen {requested}, uygun {available}")


class UnknownReservationError(Exception):
    """Bırakılmak veya kesinleştirilmek istenen rezervasyon yoksa."""

    def __init__(self, reservation_id: str) -> None:
        self.reservation_id = reservation_id
        super().__init__(reservation_id)


class ShelfCapacityError(Exception):
    """Gelen malın ağırlığı veya hacmi hiçbir rafa sığmadığında."""

    def __init__(self, sku: str, quantity: int) -> None:
        self.sku = sku
        self.quantity = quantity
        super().__init__(f"{sku} için {quantity} adet sığmıyor")


class InvalidOrderTransitionError(Exception):
    """Durum sınıfının izin vermediği bir geçiş istendiğinde."""

    def __init__(self, order_id: str, current: OrderStatus, target: OrderStatus) -> None:
        self.order_id = order_id
        self.current = current
        self.target = target
        super().__init__(f"{order_id}: {current.value} -> {target.value} geçersiz")


class ShippingRejectedError(Exception):
    """Seçilen taşıyıcı siparişi kabul etmediğinde."""

    def __init__(self, carrier_name: str, order_id: str) -> None:
        self.carrier_name = carrier_name
        self.order_id = order_id
        super().__init__(f"{carrier_name} siparişi reddetti: {order_id}")
