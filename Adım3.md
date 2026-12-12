# Adım 3 — Sipariş durumları ve toplama stratejileri

Ziya. Siparişin yaşam döngüsünü yöneten durum sınıfları ve raflardan toplama sırasını belirleyen stratejiler. Cephe (`FulfillmentFacade`), kargo stratejisi ve simülasyon ekranı bu adımda yok.

Kod `src/otonom_depo/states/` ve `src/otonom_depo/picking/` altında. `Order`, Adım 1'deki geçici `_ContractTransitionGuard` yerine bu durum sınıflarına bağlandı.

## Tasarım kalıpları

### State

Her sipariş durumu ayrı bir sınıftır ve yalnızca kendi çıkışlarını bilir. `Order.request_transition` isteği o anki durum nesnesine iletir, dönen nesneyi yeni durum olarak saklar. `Order` içinde durumu soran `if` zinciri yoktur.

| Durum sınıfı | İzin verdiği hedef | Rezervasyon bağlanır mı |
| --- | --- | --- |
| `PendingState` | `PICKING`, `CANCELLED` | Evet |
| `PickingState` | `PACKED` (rezervasyon varsa), `CANCELLED` | Evet |
| `PackedState` | `SHIPPED`, `CANCELLED` | Hayır |
| `ShippedState` | yok | Hayır |
| `CancelledState` | yok | Hayır |

Listede olmayan her istek `InvalidOrderTransitionError` fırlatır ve durum değişmez. `ShippedState` ile `CancelledState` ortak `_TerminalState` tabanından türer; her isteği reddeder.

`bind_reservation` da durumu sormaz: `accepts_reservation` özelliğine bakar. İptalde bağlı rezervasyon kimliği silinir.

### Strategy

`find_stock` yerleşimleri sırasız döndürür. Sırayı `IPickingStrategy.arrange` verir:

| Strateji | Sıralama anahtarı | Ne zaman |
| --- | --- | --- |
| `FifoStrategy` | giriş tarihi → koridor → göz → raf | Eski mal önce çıksın (son kullanma riski) |
| `NearestShelfStrategy` | koridor → göz → giriş tarihi → raf | Toplayıcı az yürüsün |

Toplayıcının A koridoru 1. gözden başladığı kabul edilir. Eşitlikte son anahtar raf kimliğidir, böylece aynı girdi her zaman aynı sırayı verir. `arrange` girdiyi değiştirmez, yeni `tuple` döndürür.

`PickingPlanner`, stratejiyi kullanan bağlamdır (context). Stratejinin adını sormaz, yalnızca `arrange` çağırır. `use(strategy)` ile strateji çalışırken değiştirilir.

### Soyutlama ve çok biçimlilik

`IOrderState` ve `IPickingStrategy` soyut sınıflardır, doğrudan kurulamaz. Durum sınıfları somut `Order`'a değil, `order_id` ve `reservation_id` taşıyan `TransitionContext` protokolüne bakar. Planlayıcı `Warehouse`'a değil, Adım 0'daki `IInventoryService` ve `IOrder` sözleşmelerine bağlıdır.

## Toplama planı

`PickingPlanner.plan(order)` yalnızca `PICKING` durumundaki sipariş için çalışır. Aynı SKU'lu kalemleri toplar, her SKU için yerleşimleri stratejiyle dizer ve raf raf `PickTask(sku, shelf_id, quantity)` listesi çıkarır. Raflardaki fiziksel toplam yetmezse `OutOfStockException` fırlatılır.

Plan rafa dokunmaz; yalnızca toplayıcıya "nereden, ne kadar" bilgisini verir.

## Bilinen sınırlar

- **Fiziksel düşüm stratejiyi izlemez.** Adım 2'deki `commit_reservation` stoğu her zaman en eski girişten düşer. `NearestShelfStrategy` başka raf gösterse bile kayıtlı stok FIFO düşülür. Planın düşüme de yansıması isteniyorsa `commit_reservation` bir strateji ya da `PickTask` listesi almalı. Bu, Adım 2 ile Adım 4 arasında kararlaştırılacak.
- **Örnek depo iki stratejiyi ayırmaz.** `WH-ANKARA`'da SU'nun A-01'deki partisi hem daha eski hem daha yakın; iki strateji de A-01, A-02 sırası verir. Testler bu yüzden eski partinin uzak rafta (B-03) durduğu ayrı bir depo kurar.
- **İptal rezervasyonu stoktan çözmez.** `Order` iptalde yalnızca kimliği siler. Kilidi açmak için cephe, iptalden önce `release_reservation(order.reservation_id)` çağırmalıdır (Adım 4).
- **Diyagram farkı.** Diyagramdaki `PickingState → IPickingStrategy` bağını `PickingPlanner` taşır. Durum nesnesi strateji tutmaz; böylece geçiş kuralları stok servisine bağımlı olmaz.

## Bu adımda yazılmayanlar

| Konu | Sahibi |
| --- | --- |
| `FulfillmentFacade`, kargo stratejisi, simülasyon ekranı | Dilara, Adım 4 |

İş sınıflarında `print` yoktur.

## Test

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

`tests/test_order_states.py` her durum ve hedef çiftini kilitli kurallara karşı dener, rezervasyonsuz paketlemenin reddini, reddedilen istekte durumun korunmasını ve `InventoryManager` ile baştan sona sipariş yolunu doğrular. `tests/test_picking.py` iki stratejinin aynı veriyi farklı sıraya dizdiğini, planın birden çok rafa yayılmasını, strateji değişimini ve stok yetmezliğinde `OutOfStockException` fırlatılmasını kontrol eder.
