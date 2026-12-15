"""Stok servisi sözleşmesi. Gövde Adım 2'de InventoryManager olur."""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from otonom_depo.contracts.i_stock_observer import IStockObserver
from otonom_depo.contracts.types import OrderLine, ShelfStock


class IInventoryService(ABC):
    """Depo stoğuna tek giriş.

    Sipariş durumu ve toplama stratejisi Warehouse sınıfına değil bu arayüze bağlanır.
    """

    @abstractmethod
    def available_quantity(self, sku: str) -> int:
        """Rezerve edilmemiş satılabilir miktar."""

    @abstractmethod
    def reserve(self, order_id: str, lines: Sequence[OrderLine]) -> str:
        """Kalemlerin tamamını siparişe kilitler.

        Kısmi kilit bırakılmaz. Bir kalem yetmezse OutOfStockException fırlatılır
        ve hiçbir kalem tutulmaz.

        Returns:
            Rezervasyon kimliği.
        """

    @abstractmethod
    def release_reservation(self, reservation_id: str) -> None:
        """İptalde kilidi çözer. Kimlik yoksa UnknownReservationError."""

    @abstractmethod
    def commit_reservation(self, reservation_id: str) -> None:
        """Kilidi kesin stok düşümüne çevirir. Paketlenmeden önce çağrılır.

        Kimlik yoksa UnknownReservationError. Düşüm eşiği aşarsa kayıtlı
        gözlemcilerin on_stock_critical metodu çağrılır.
        """

    @abstractmethod
    def receive_stock(self, sku: str, quantity: int) -> None:
        """Tedarik girişini kapasitesi uygun rafa yerleştirir.

        Raf seçimini servis yapar. Hiçbir raf ağırlık veya hacmi kabul etmezse
        ShelfCapacityError fırlatılır.
        """

    @abstractmethod
    def receive_stock_batch(self, items: Sequence[tuple[str, int]]) -> None:
        """Birden fazla SKU kalemini atomik olarak raflara yerleştirir.

        Tüm kalemler için uygun raf kapasitesi doğrulanmadan hiçbir rafta
        değişiklik yapılmaz; sığmayan kalem olursa ShelfCapacityError fırlatılır.
        """

    @abstractmethod
    def find_stock(self, sku: str) -> Sequence[ShelfStock]:
        """SKU'nun miktarı sıfırdan büyük raf yerleşimleri.

        Dönüş sırası tanımsızdır. FIFO ve en yakın raf sıralamayı kendisi yapar.
        """

    @abstractmethod
    def set_reorder_threshold(self, sku: str, threshold: int) -> None:
        """Satılabilir miktar bu değerin altına inince kritik stok olayı yayınlanır."""

    @abstractmethod
    def attach(self, observer: IStockObserver) -> None:
        """Kritik stok gözlemcisi ekler."""

    @abstractmethod
    def detach(self, observer: IStockObserver) -> None:
        """Gözlemci kaydını kaldırır."""
