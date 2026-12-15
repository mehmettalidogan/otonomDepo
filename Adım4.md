# Adım 4 — Sipariş karşılama cephesi, kargo stratejisi ve simülasyon

Dilara (destek: Mehmet Ali). Kargo sağlayıcıları ve seçim stratejileri, uçtan uca sipariş karşılama cephesi (`FulfillmentFacade`), atomik toplu iade, olay şeması ve simülasyon döngüsü.

Kod `src/otonom_depo/shipping/`, `src/otonom_depo/fulfillment/` ve `src/otonom_depo/simulation/` altında. Ayrıca `PACKED` sipariş iptalinde çoklu kalem iadesinin atomik kalması için `IInventoryService` ve `InventoryManager` üzerine `receive_stock_batch`, `Order` üzerine de tek kaynak takibi için `reservation_committed` / `mark_reservation_committed` eklendi.

## Tasarım kalıpları

### Strategy (Kargo Seçimi)

`IShippingProvider` sözleşmesine dokunmadan `BaseCarrier` tabanı üzerinden taşıma profili (`HandlingProfile`), azami ağırlık, azami hacim, şehir kapsamı, tarife ve tahmini teslimat günü (`estimated_days`) tanımlanır. Takip kodları (`tracking_code`) ve sevkiyat kimlikleri `uuid.uuid4()` ile üretilir.

| Taşıyıcı | Desteklenen profiller | Kapasite | Hız / tarife odağı |
| --- | --- | --- | --- |
| `StandardCargoProvider` | `STANDARD` | 50 kg, 0,5 m³ | Ekonomik, 3 gün |
| `FragileExpressProvider` | `STANDARD`, `FRAGILE` | 30 kg, 0,3 m³ | Kırılabilir korumalı, 2 gün |
| `ColdChainLogisticsProvider` | `STANDARD`, `FRAGILE`, `COLD_CHAIN` | 25 kg, 0,25 m³ | Soğuk zincir, 1 gün |

`IShippingStrategy.select(order, providers)` yalnızca `can_ship(order)` sağlayan adayları süzer; uygun firma yoksa `ShippingRejectedError` fırlatır. Eksik maliyet veya süre bilgisi sunan minimal `IShippingProvider` sınıfları `float("inf")` kabul edilir.

| Strateji | Sıralama anahtarı (tie-break) |
| --- | --- |
| `LowestCostShippingStrategy` | `(maliyet, tahmini_gün, carrier_name, liste_indeksi)` |
| `FastestShippingStrategy` | `(tahmini_gün, maliyet, carrier_name, liste_indeksi)` |
| `PreferredCarrierStrategy` | Öncelik listesi sırası (opsiyonel `fallback_to_first`) |

### Facade (`FulfillmentFacade`)

`FulfillmentFacade`, stok rezervasyonu, toplama planı (`PickingPlanner`), kargo ön-seçimi, kesin stok düşümü, sevkiyat ve iptal/iade adımlarını tek noktadan koordine eder:

- `fulfill(order)`: `PENDING` veya geçici hata sonrası `PICKING` durumundaki siparişi idempotent biçimde (mevcut `order.reservation_id` korunarak) `SHIPPED` durumuna taşır. `PICKING` durumunda yeniden çağrıldığında `PickingPlanner.plan(order)` güncel toplama stratejisiyle yeniden çalışır ve yeni bir `PICK_PLAN_CREATED` olayı yayınlar (strateji değiştirildiyse yeni görev listesi eski planın yerini alır).
- `ship(order, strategy=None)`: `PACKED` durumundaki siparişi mevcut veya verilen stratejiyle kargolar.
- `cancel(order)`: Siparişi iptal eder; aktif rezervasyonu çözer veya kesin düşülmüş `PACKED` siparişini önce `order.can_transition(OrderStatus.CANCELLED)` (`IOrderState.can_transition`) ile doğrulayıp ardından atomik `receive_stock_batch` ile stoğa iade eder (geçiş izni yoksa veya raf kapasitesi yetmezse sipariş `PACKED` kalır).
- `_validate_order`: `IOrder` ve `_TrackableOrder` protokolünün yanında `status` (`OrderStatus`), `reservation_id` (`str | None`) ve `reservation_committed` (`bool`) alanlarının çalışma anı tiplerini de doğrular.

### Observer ve Olay Şeması

İş sınıfları `print` basmaz. `FulfillmentFacade` bir `IStockObserver` olarak kritik stok uyarılarını yakalar ve tüm adımları salt okunur `MappingProxyType` detayları taşıyan değişmez `FulfillmentEvent` kayıtlarına çevirir:

- İleri geçişlerde `ORDER_STATUS_CHANGED`, iptalde yalnızca `ORDER_CANCELLED` (ve `PACKED` iadesinde ek olarak `ORDER_RESTOCKED`) yayınlanır.
- Kritik stokta `STOCK_CRITICAL`, bağlı `AutoRestockObserver` yeni tedarik emri açtığında `RESTOCK_ORDERED` yayınlanır.
- `FULFILLMENT_FAILED` olayının `details["step"]` alanı sabit sözleşme olarak şu değerlerden birini taşır:
  `fulfill`, `reserve`, `enter_picking`, `plan_picking`, `select_carrier`, `commit_reservation`, `ship`, `cancel`, `cancel_restock`.

### `PACKED` İptalinde Sıralama Tercihi ve Bilinen Sınırlama

`CANCELLED` durumu terminal olduğu ve sözleşmede `CANCELLED → PACKED` geri dönüşü bulunmadığı için `cancel(order)` şu sırayla çalışır:

1. Önce `order.can_transition(OrderStatus.CANCELLED)` ile geçiş izni doğrulanır; reddedilirse `receive_stock_batch` çağrılmadan `InvalidOrderTransitionError` yükseltilir ve sipariş `PACKED` kalır.
2. Ardından atomik `receive_stock_batch` çağrılır; raf kapasitesi yetmezse (`ShelfCapacityError`) hiçbir rafta kısmi değişiklik yapılmaz ve sipariş `PACKED` kalır.
3. En son `order.request_transition(OrderStatus.CANCELLED)` çağrılır.

**Bilinen kalan risk:** `can_transition` geçiş kuralını yan etkisiz olarak doğrular ama `request_transition`'ın sonrasında başarısız olmasını mutlak olarak önlemez. Eğer `receive_stock_batch` stoğu raflara iade ettikten *sonra* `request_transition(OrderStatus.CANCELLED)` istisnai olarak hata verirse, stok raflara dönmüş ama sipariş `PACKED` kalmış olur (`FULFILLMENT_FAILED`, `step="cancel"`). Bunu tamamen kapatmak için `IInventoryService` üzerinde bir iade geri-çekme (compensation) operasyonu ya da stok iadesiyle durum geçişini tek işlemde birleştiren üst seviye bir sözleşme gerekir; her ikisi de sözleşme genişletmesi gerektirdiği için bu adımda kapsam dışı bırakılmıştır.

## Hata ve geri alma (Rollback) tablosu

| Adım | Hata / durum | Sipariş durumu | Stok / rezervasyon etkisi |
| --- | --- | --- | --- |
| 1. `reserve` | `OutOfStockException` | `PENDING` kalır | Kilit açılmaz |
| 2. `bind_reservation` / `PENDING → PICKING` | `ValueError` / `InvalidOrderTransitionError` | `PENDING` kalır | `release_reservation` ile kilit çözülür ve `order.clear_reservation()` ile `reservation_id` temizlenir |
| 3. `PickingPlanner.plan` | `OutOfStockException` / `ValueError` | `PICKING` kalır | Aktif rezervasyon korunur (`fulfill` ile güncel strateji üzerinden yeniden planlanarak devam veya `cancel`) |
| 4. Kargo ön-seçimi (`select`, commit öncesi) | `ShippingRejectedError` | `PICKING` kalır | Fiziksel stok düşülmez; aktif rezervasyon korunur |
| 5. `commit_reservation` | `UnknownReservationError` / `OutOfStockException` / gözlemci hatası | `PICKING` kalır | Ön doğrulamalı `commit_reservation` kısmi düşüm yapmaz; oluşan kısmi `SupplyOrder` varsa `RESTOCK_ORDERED` yine kaydedilir |
| 6. `create_shipment` (`PACKED` sonrası istisnai red) | `ShippingRejectedError` | `PACKED` kalır | `SHIPMENT_REJECTED_AFTER_PACK` yayınlanır; `ship()` veya `cancel()` beklenir |
| 7a. `cancel` (`SHIPPED` / `CANCELLED`) | `InvalidOrderTransitionError` | Değişmez | `OrderState` (`_TerminalState`) her hedefi reddeder; sessiz kabulde dahi `InvalidOrderTransitionError` yükseltilir |
| 7b. `cancel` (`PENDING` / `PICKING`) | Başarılı | `CANCELLED` | Geçiş öncesi okunan `reservation_id` ile `release_reservation` |
| 7c. `cancel` (`PACKED`, kesin düşüm yapılmış) | Başarılı / geçiş reddi / `ShelfCapacityError` | Başarılıysa `CANCELLED`; hata varsa `PACKED` kalır | Ön izin (`can_transition`) reddederse veya kapasite yetmezse stok değişmez; iade sonrası `request_transition` hata verirse stok iade edilmiş halde `PACKED` kalır (bkz. Bilinen Sınırlama) |

## Simülasyon döngüsü

Simülasyon katmanı (`src/otonom_depo/simulation/`) olayları terminalde gösterir:

```bash
# Otomatik demo senaryoları (varsayılan)
PYTHONPATH=src python3.11 -m otonom_depo.simulation --auto

# Etkileşimli menü döngüsü
PYTHONPATH=src python3.11 -m otonom_depo.simulation --interactive
```

## Test

```bash
PYTHONPATH=src python3.11 -m unittest discover -s tests -v
```

Toplam **89 test** tüm kuralları doğrular:

- `test_contracts` (10), `test_domain` (12), `test_inventory` (13), `test_order_states` (10), `test_picking` (12) — toplam **57** (Adım 0–3)
- `test_shipping` (11), `test_fulfillment` (17), `test_simulation` (4) — toplam **32** (Adım 4)
