# otonomDepo

Bir e-ticaret veya lojistik deposundaki siparişin alınmasından, ürünlerin raflardan toplanmasına, stok takibinden kargolanmasına kadar geçen süreci simüle eder. Sadece veritabanı kaydı tutmaz; kurallar, durumlar ve otomatik tetikleyicilerle çalışır.

Dil: Python 3.11+. Çalışma sırası bayrak yarışıdır. Bu depo şu an **Adım 0**'dır: ortak sözleşme. Somut iş sınıfları sonraki adımlarda, kendi sahiplerinde yazılır.

## Sahiplik

| Adım | Kim | Ne teslim eder |
| --- | --- | --- |
| 0 | Ortak sözleşme (bu dal) | Sınıf diyagramı, `IOrder`, `IInventoryService`, `IShippingProvider` |
| 1 | Mehmet Ali | `Product` hiyerarşisi, `Shelf`, `Warehouse`, `Order`, Factory, Builder, örnek depo verisi |
| 2 | Nergis | `InventoryManager`, rezervasyon, kritik stokta tedarik, `OutOfStockException` davranışı |
| 3 | Ziya | Sipariş durumları, `FifoStrategy`, `NearestShelfStrategy` |
| 4 | Dilara (destek: Mehmet Ali) | `FulfillmentFacade`, kargo stratejisi, simülasyon döngüsü |

## Adım 0'da olanlar

Kod `src/otonom_depo/contracts/` altındadır. Hepsi soyut sözleşme veya değişmez veri taşıyıcısıdır; depo davranışı yoktur.

- `IOrder` — kimlik, durum, kalemler, adres ve `request_transition`.
- `IInventoryService` — satılabilir miktar, rezervasyon, kesin düşüm, mal kabul, raf yerleşimini okuma.
- `IShippingProvider` — firmanın siparişi taşıyıp taşıyamayacağı ve sevkiyat kaydı.
- `IStockObserver` — kritik stok olayı. Plandaki sahibi Nergis'tir; imza burada çünkü stok servisi ona bağlanır. Tedarik gövdesi Adım 2'dedir.

Yanlarında duran tipler, bu üç arayüz imza verebilsin diye var: `OrderStatus`, `HandlingProfile`, `OrderLine`, `Address`, `ShelfStock`, `StockAlert`, `Shipment` ve sözleşmenin adlandırdığı hatalar.

## Kilitli kurallar

Durum geçişini `if` zinciri değil, Adım 3'teki durum sınıfları yönetir. Şimdiden değişmeyecek olanlar:

- `SHIPPED` durumundan çıkılmaz, iptal de edilmez.
- `CANCELLED` durumundan çıkılmaz.
- İleri yol tek adımdır: `PENDING` → `PICKING` → `PACKED` → `SHIPPED`.
- Rezervasyonu olmayan sipariş `PACKED` olamaz.
- Rezervasyon ya tamamen tutulur ya hiç tutulmaz. Yetmeyen kalemde `OutOfStockException` fırlatılır.
- `find_stock` sıra sözü vermez. FIFO `received_at`, en yakın raf `aisle` / `bay` ile kendi stratejisinde sıralanır.
- Kargo firması, ürün sınıfına dallanmadan `OrderLine.handling` profiline bakar. Firmayı `IShippingStrategy` seçer.
- `Product` sıradan üründür. `FragileProduct` ve `ColdChainProduct` yalnızca taşıma profilini değiştirir. Bu sınıflar Adım 1'de yazılır.
- İş sınıfları ekrana basmaz. Kritik stok, `IStockObserver.on_stock_critical` ile yayınlanır. Simülasyon katmanı bu olayı Adım 4'te gösterir.

## Diyagram

- [Mermaid](docs/class-diagram.md)
- [PlantUML](docs/class-diagram.puml)

## Test

İş kuralını doğrulamaz. Arayüzlerin kurulamadığını ve sahte bir sınıfın sözleşmeyi tatmin edebildiğini kontrol eder.

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
