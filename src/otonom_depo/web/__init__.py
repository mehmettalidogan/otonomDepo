"""Tarayıcı arayüzü. İş kurallarını çağırır, domain modelini değiştirmez."""

from otonom_depo.web.console import WarehouseConsole
from otonom_depo.web.server import serve

__all__ = ["WarehouseConsole", "serve"]
