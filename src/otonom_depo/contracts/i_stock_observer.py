"""Kritik stok gözlemcisi.

Plandaki sahibi Nergis'tir (Adım 2). İmza burada durur; böylece stok servisi
somut gözlemci sınıfını beklemeden derlenir. Gözlemci ekrana basmaz, tedarik
emrini başlatır. Basımı simülasyon katmanı yapar.
"""

from abc import ABC, abstractmethod

from otonom_depo.contracts.types import StockAlert


class IStockObserver(ABC):
    @abstractmethod
    def on_stock_critical(self, alert: StockAlert) -> None:
        """Satılabilir miktar, SKU eşiğinin altına indiğinde çağrılır."""
