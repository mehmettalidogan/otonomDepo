"""Sözleşmenin ortak sabitleri. Somut sınıflar bu değerleri kendileri üretmez."""

from enum import Enum


class OrderStatus(Enum):
    """Siparişin yaşam döngüsü. Geçiş kuralları Adım 3'teki durum sınıflarındadır."""

    PENDING = "pending"
    PICKING = "picking"
    PACKED = "packed"
    SHIPPED = "shipped"
    CANCELLED = "cancelled"


class HandlingProfile(Enum):
    """Ürünün taşınma biçimi. Kargo seçimi bu profile göre stratejiye bırakılır."""

    STANDARD = "standard"
    FRAGILE = "fragile"
    COLD_CHAIN = "cold_chain"
