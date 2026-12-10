# Adım 2 — Stok yönetimi ve otomatik tetikleyiciler

Nergis. Fiziksel depo üzerinde atomik stok rezervasyonu, rezervasyon iptali, kesin stok düşümü, mal kabulde raf seçimi ve kritik stok eşiği altına inildiğinde gözlemcileri tetikleyen tedarik yapısı. Sipariş durum sınıfları, raf toplama stratejileri ve simülasyon arayüzü bu adımda yok.

Kod `src/otonom_depo/inventory/` altında. Sözleşmedeki `OutOfStockException`, `UnknownReservationError`, `ShelfCapacityError`, `StockAlert`, `IInventoryService` ve `IStockObserver` doğrudan `src/otonom_depo/contracts/` modülünden kullanılır.

## Tasarım kalıpları

### Soyutlama

`InventoryManager`, Adım 0'daki `IInventoryService` arayüzünü uygular. Üst katmanlar (`OrderState`, `FulfillmentFacade`) `Warehouse` nesnesine doğrudan dokunmaz; satılabilir stok sorgusu, rezervasyon, mal kabul ve raf yerleşimi okumasını bu sözleşme üzerinden yapar.

### Kapsülleme

Aktif kilitler modül içi değişmez `_Reservation` kayıtlarında tutulur ve dışarıya açılmaz. Satılabilir miktar her zaman `fiziksel stok - aktif rezervasyonlar` formülüyle hesaplanır. Gözlemcinin ürettiği `SupplyOrder` nesneleri `frozen=True` veri taşıyıcısıdır; uyarı ve emir geçmişi dışarıya yalnızca `tuple` olarak verilir.

### Observer

Kritik stok takibi Observer kalıbıyla çalışır:

| Rol | Sınıf | Görev |
| --- | --- | --- |
| Konu (Subject) | `InventoryManager` | `attach` / `detach` ile gözlemci yönetir; kesin düşüm sonrası eşik altına inen SKU için `StockAlert` yayınlar |
| Gözlemci arayüzü | `IStockObserver` | `on_stock_critical(alert)` sözleşmesini tanımlar |
| Somut gözlemci | `AutoRestockObserver` | Uyarıyı yakalar, `SupplyOrder` tedarik emri üretir; isteğe bağlı olarak bağlı `IInventoryService` üzerinden otomatik mal kabulü (`receive_stock`) başlatır |

## Rezervasyon ve stok yaşam döngüsü

- **Atomik rezervasyon (`reserve`):** Sipariş kalemleri önce SKU bazında toplanır ve tüm kalemler için `available_quantity(sku)` kontrol edilir. Tek bir kalem bile yetersizse `OutOfStockException(sku, requested, available)` fırlatılır ve hiçbir kalem için kısmi kilit bırakılmaz.
- **İptal (`release_reservation`):** Aktif kilidi siler ve rezerve miktarı yeniden satılabilir stoğa katar. Tanımsız veya daha önce kapatılmış kimlikte `UnknownReservationError` fırlatılır.
- **Kesin düşüm (`commit_reservation`):** Aktif kilidi kaldırır ve fiziksel stoğu `Warehouse` raflarından en eski girişten başlayarak düşer. Tanımsız veya tekrar kullanılan kimlikte `UnknownReservationError` fırlatılır.
- **Mal kabul (`receive_stock`):** Ürünü önce aynı SKU'yu halihazırda barındıran raflara, sığmazsa diğer uygun raflara yerleştirmeyi dener. Hiçbir raf ağırlık veya hacmi kabul etmezse `ShelfCapacityError` fırlatılır ve mevcut raf durumu değişmez.
- **Yerleşim okuma (`find_stock`):** Miktarı sıfırdan büyük `ShelfStock` kayıtlarını sıra garantisi vermeden `tuple` olarak döndürür.

## Kritik eşik ve tedarik tetikleyicisi

`set_reorder_threshold(sku, threshold)` ile ürün bazlı kritik eşik tanımlanır. Yalnızca geçici rezervasyonda değil, `commit_reservation` ile kesin stok düşümü gerçekleştiğinde satılabilir miktar eşiğin altına (`available_quantity < threshold`) inerse kayıtlı tüm `IStockObserver` nesnelerinin `on_stock_critical` metodu `StockAlert` ile çağrılır. Böylece iptal edilen siparişler yanlış tedarik emri üretmez.

## Bu adımda yazılmayanlar

| Konu | Sahibi |
| --- | --- |
| `OrderState`, `FifoStrategy`, `NearestShelfStrategy` | Ziya, Adım 3 |
| `FulfillmentFacade`, kargo stratejisi, simülasyon ekranı | Dilara, Adım 4 |

İş sınıflarında `print` yoktur.

## Test

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

`tests/test_inventory.py` yeterli stok rezervasyonu, çok kalemli siparişte atomik `OutOfStockException`, rezervasyon iptali, çok raflı kesin stok düşümü, raf kapasiteli mal kabul ve kritik eşikte `IStockObserver` / `AutoRestockObserver` tetiklenmesini doğrular.
