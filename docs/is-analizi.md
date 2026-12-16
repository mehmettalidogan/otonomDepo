# otonomDepo — iş analizi

Tarih: 16 Aralık 2026  
Kapsam: depodaki kodun bugünkü hali (`src/otonom_depo`).  
Okuyucu: iş analisti, ürün sahibi ve sonraki geliştirmeyi devralan kişi.

Bu belge bir e-ticaret deposunun sipariş karşılama simülasyonunu iş diliyle anlatır. Sistem stok kaydı tutmakla kalmaz; rezervasyon, raf sırası, paketleme, kargo seçimi ve kritik stok tedarikini kurallarla yürütür.

## 1. İşin amacı

Depo, bir siparişi dört iş sonucuna bağlar:

1. Satılabilir mal, sipariş onaylanınca başkasına satılmaz (rezervasyon).
2. Toplayıcıya hangi raftan kaç adet alacağı yazılıdır ve stok o raflardan düşer.
3. Ürünün taşıma profili (standart, kırılabilir, soğuk zincir) kargo firmasını belirler. Karar, ürün sınıfının adına bakılarak verilmez.
4. Satılabilir adet eşiğin altına inince tedarik emri oluşur ve mal, sığıyorsa rafa geri girer.

Simülasyon tek süreçte, tek depo oturumunda çalışır. Eşzamanlı sipariş kuyruğu, gerçek el terminali ve dış ERP bu sürümde yoktur. Tarayıcı, bu kuralların ön yüzüdür.

## 2. Paydaşlar ve yetkiler

Kayıt olan kişi kendi boş deposunun **sahibi** olur. Sahip, aynı depoya amir, toplayıcı veya paketleyici ekler. Parola düz metin saklanmaz (tuz + HMAC, 200.000 tur). Hesap, oturum, üyelik ve depo belgesi SQLite’tadır (`data/accounts.db`; yol `accounts.json` verilirse sonek `.db` olur).

| Rol | Kim | Yapabildiği |
| --- | --- | --- |
| Sahip (`owner`) | Depoyu açan hesap | Ürün, raf, mal kabul, sipariş, strateji, demo, depoyu sıfırlama, ekip |
| Amir (`supervisor`) | Sahibin eklediği kişi | Ürün, raf, stok, sipariş, toplama, sevk, iptal, sayım, iade. Sıfırlama ve demo yok |
| Toplayıcı (`picker`) | Saha | Yalnızca sıradaki raf kodunu doğrulama (`/api/confirm`) |
| Paketleyici (`packer`) | Sevkiyat | Yalnızca paketlenmiş siparişi sevk etme (`/api/dispatch`) |

Sayfalar giriş ister. Açık sayfalar yalnızca kayıt ve giriş ekranlarıdır.

## 3. Sistem bağlamı

```mermaid
flowchart LR
    sahip["Sahip / amir"]
    toplayici["Toplayıcı"]
    paketleyici["Paketleyici"]
    web["Tarayıcı\npanel, stok, kabul,\nsipariş, çıkış, günlük"]
    konsol["WarehouseConsole"]
    cephe["FulfillmentFacade"]
    cekirdek["Depo çekirdeği\nürün, raf, stok, durum"]
    db[("SQLite\nhesap ve depo belgesi")]

    sahip --> web
    toplayici --> web
    paketleyici --> web
    web --> konsol
    konsol --> cephe
    cephe --> cekirdek
    konsol --> db
```

İş sınıfları ekrana yazmaz. Olan biten `FulfillmentEvent` olarak günlüğe düşer; sayfa bu günlüğü gösterir.

## 4. İş süreçleri

### 4.1 Depoyu kurmak

Sahip ürün kartı açar, raf tanımlar, mal koyar. Ürün kartı SKU, ad, birim ağırlık, birim hacim ve taşıma profilinden oluşur. Profil somut sınıfı seçer: standart, kırılabilir veya soğuk zincir. Rafın azami ağırlığı ve hacmi vardır; sığmayan mal girmez.

### 4.2 Mal kabul

İrsaliye doğrudan satış rafına düşmez.

```mermaid
stateDiagram-v2
    [*] --> Karantina: irsaliye kabul alanı
    Karantina --> Satılabilir: kabul, hedef raf
    Karantina --> Hasarli: red
    Satılabilir --> [*]
    Hasarli --> [*]
```

- Kabul, partiyi `KABUL` rafına `quarantine` durumunda koyar. Satılabilir miktara girmez.
- Amir kabul ederse parti hedef rafa `available` olur. Hedef `KABUL` olamaz.
- Red, partiyi `damaged` bırakır. Hasarlı mal satılmaz.
- Yerleştirme patlarsa parti karantinaya geri konur.
- Sayım, raftaki satılabilir adedi sayılan değere çeker (fazla mal yeni parti, eksik mal raftan düşülür).

### 4.3 Siparişin iki yolu

Ekranda iki kapı vardır.

| Kapı | Ne işe yarar | Stok ne zaman düşer |
| --- | --- | --- |
| Tek çağrı (`/siparis`, `fulfill`) | Demo ve eski uçtan uca yol | Plan üretilir üretilmez, aynı raflardan |
| Çıkış dalgası (`/cikis`) | Toplama, raf doğrulama, ayrı sevk | Son raf doğrulanınca `pack` |

Çıkış dalgası asıl operasyon akışıdır:

```mermaid
sequenceDiagram
    actor Amir
    actor Toplayici
    actor Paketleyici
    participant Cephe as FulfillmentFacade
    participant Stok as InventoryManager
    participant Plan as PickingPlanner
    participant Kargo as IShippingStrategy

    Amir->>Cephe: stage
    Cephe->>Stok: reserve (ya hep ya hiç)
    Cephe->>Cephe: PENDING → PICKING
    Cephe->>Plan: plan
    Plan-->>Amir: raf görevleri
    loop Sıradaki raf kodu
        Toplayici->>Cephe: confirm(raf)
    end
    Cephe->>Stok: commit(planlanan raflar)
    Cephe->>Cephe: PICKING → PACKED
    Paketleyici->>Kargo: ship
    Kargo-->>Paketleyici: takip kodu
    Cephe->>Cephe: PACKED → SHIPPED
```

Doğrulama, bekleyen görevler arasından raf kodu (sonra sipariş no) en küçük olanı ister. Yanlış kod stoğu değiştirmez. Siparişin bütün görevleri doğrulanınca paketleme bir kez çalışır. Paketleme hata verirse son doğrulama geri alınır.

### 4.4 Sipariş durumları

İleri yol tek adımdır. Atlama yoktur. `SHIPPED` ve `CANCELLED` kapalıdır.

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PICKING: rezervasyon bağlandı
    PENDING --> CANCELLED: iptal, kilit varsa çözülür
    PICKING --> PACKED: rezervasyon var ve stok düştü
    PICKING --> CANCELLED: iptal, kilit çözülür
    PACKED --> SHIPPED: uygun taşıyıcı seçildi
    PACKED --> CANCELLED: önce iade sığmalı
    SHIPPED --> [*]
    CANCELLED --> [*]
```

Rezervasyonu olmayan sipariş `PACKED` olamaz. Uygun taşıyıcı yoksa sipariş `PACKED` kalır; stok geri gelmez, sonraki adım yeniden sevk veya iptaldir.

Müşteri iadesi ayrı bir iştir. Yalnızca `SHIPPED` sipariş iade alınır. Kalemler `KABUL` rafına karantinaya döner. Sipariş durumu `SHIPPED` kalır; aynı sipariş ikinci kez iade alınmaz.

### 4.5 İptal

| Durum | Stok |
| --- | --- |
| `PENDING` veya `PICKING`, kilit var, düşüm yok | Kilit çözülür, mal rafta durur |
| `PACKED`, düşüm yapılmış | Kalemler atomik olarak rafa iade edilir, sonra durum `CANCELLED` olur. Sığmazsa iptal olmaz, sipariş `PACKED` kalır |
| `SHIPPED` veya `CANCELLED` | Reddedilir |

### 4.6 Kritik stok

Kesin düşümden sonra satılabilir adet eşiğin altındaysa `InventoryManager` bir `StockAlert` yayınlar. İki dinleyici vardır:

- `FulfillmentFacade` uyarıyı günlüğe yazar.
- `AutoRestockObserver` malı rafa koymayı dener. Mal girdikten sonra tedarik emri listeye eklenir. Sığmazsa emir “başarılı” görünmez.

Gözlemci hata verirse düşülen adet yerine konur ve rezervasyon silinmez. Düşüm “ya oldu ya hiç olmadı” sınırına çekilmiştir.

Tek rafa sığmayan kabul, deponun toplam boşluğu yetiyorsa raflara bölünür. Bölme planı bitmeden hiçbir parça konmaz.

## 5. İş kuralları (kilitli)

- Rezervasyon ya tamamen tutulur ya hiç tutulmaz. Yetmeyen kalemde `OutOfStockException`, kısmi kilit yok.
- `find_stock` sıra sözü vermez. Sırayı toplama stratejisi verir.
- Liste verilmiş düşüm, plandaki raftan yapılır. Liste yoksa eski giriş sırası durur (tek başına çağrılan stok servisi).
- Kargo firması `OrderLine.handling` okur. Kırılabilir kalem standart kargoya çıkmaz.
- Soğuk zincir firması bütün profilleri taşıyabilir; hassas ekspres standart ve kırılganı; standart kargo yalnız standardı. Ağırlık, hacim ve şehir kapsamı da eler.
- Karantina ve hasarlı parti satılabilir stoğa girmez.
- İş katmanı `print` basmaz.

## 6. Yazılım katmanları

```mermaid
flowchart TB
    subgraph sunum["Sunum"]
        html["static HTML / app.js"]
        http["web/server.py"]
        konsol["WarehouseConsole"]
        hesap["AccountBook"]
    end
    subgraph orkestrasyon["Orkestrasyon"]
        cephe["FulfillmentFacade"]
        olay["FulfillmentEvent"]
        sim["simulation/runner.py"]
    end
    subgraph kurallar["Kurallar"]
        durum["states"]
        toplama["picking"]
        kargo["shipping"]
        stok["InventoryManager"]
        gozlem["AutoRestockObserver"]
    end
    subgraph cekirdek["Çekirdek ve sözleşme"]
        domain["Product, Shelf, Warehouse, Order"]
        contracts["IOrder, IInventoryService,\nIShippingProvider, IStockObserver"]
    end

    html --> http --> konsol
    hesap --> konsol
    konsol --> cephe
    sim --> cephe
    cephe --> durum
    cephe --> toplama
    cephe --> kargo
    cephe --> stok
    stok --> gozlem
    stok --> domain
    cephe --> contracts
    domain --> contracts
```

| Katman | Paket | İş sorumluluğu |
| --- | --- | --- |
| Sözleşme | `contracts` | Kimliğin, durumun, stok ve kargo imzalarının değişmez hali |
| Çekirdek | `domain` | Ürün, raf, parti, depo, sipariş. Rezervasyon burada yok |
| Stok | `inventory` | Kilit, düşüm, eşik, tedarik |
| Durum | `states` | Siparişin hangi adıma geçebileceği |
| Toplama | `picking` | Hangi raftan önce alınacağı |
| Kargo | `shipping` | Hangi firmanın taşıyacağı ve tarife |
| Cephe | `fulfillment` | Bu parçaları tek sipariş hikâyesine bağlamak |
| Simülasyon | `simulation` | Komut satırı demo ve menü |
| Web | `web` | Oturum, yetki, ekran, kalıcılık |

## 7. Tasarım desenleri — nerede, neden

Desen, sınıf adına yapıştırılmış bir etiket değildir. Aşağıdakiler çağrı yönü kodda durduğu için yazıldı.

### 7.1 Strategy — toplama sırası

**Nerede:** `picking/strategies.py`  
**Arabirim:** `IPickingStrategy.arrange`  
**Seçenekler:** `FifoStrategy` (en eski giriş, eşitlikte koridor / göz / raf), `NearestShelfStrategy` (önce koridor, sonra göz; aynı yerde eski giriş)  
**Kim kullanır:** `PickingPlanner`. Planlayıcı stratejinin adını sormaz, `arrange` çağırır. `use()` ile çalışma anında değişir. Cephe bunu `use_picking_strategy` ile ekrana açar.

Plan rafı değiştirmez. Düşümü `FulfillmentFacade.pack` / `fulfill`, bu plandaki `PickTask` listesiyle `InventoryManager.commit_reservation(..., picks=)` üzerinden yapar.

### 7.2 Strategy — kargo seçimi

**Nerede:** `shipping/strategies.py`  
**Arabirim:** `IShippingStrategy.select`  
**Seçenekler:**

| Sınıf | Seçim |
| --- | --- |
| `LowestCostShippingStrategy` | Taşıyabilenler arasında en düşük maliyet; eşitlikte gün, firma adı, liste sırası |
| `FastestShippingStrategy` | En kısa teslim günü; eşitlikte maliyet |
| `PreferredCarrierStrategy` | Sözleşmeli isim sırası; yoksa ilk uygun firma veya red |

Adaylar önce `can_ship` ile elenir. Hiçbiri uygun değilse `ShippingRejectedError`. Strateji, sağlayıcı somut sınıfına `isinstance` ile bakmaz.

### 7.3 State — sipariş yaşam döngüsü

**Nerede:** `states/order_states.py`, kullanan `domain/order.py`  
**Arabirim:** `IOrderState.handle`  
**Durumlar:** `PendingState`, `PickingState`, `PackedState`, `ShippedState`, `CancelledState`

`Order.request_transition` kararı kendisi vermez; o anki durum nesnesine iletir ve dönen nesneyi saklar. Geçersiz istekte hata fırlatılır, durum değişmez. `can_transition` yan etkisizdir. Rezervasyon bağlamak yalnızca `PENDING` ve `PICKING` iken serbesttir (`accepts_reservation`).

`PickingState` toplama stratejisini tutmaz. Listeyi `PickingPlanner` çıkarır; böylece geçiş kuralları saf kalır.

### 7.4 Observer — kritik stok

**Nerede:** `contracts/i_stock_observer.py`, yayın `inventory/manager.py`, dinleyiciler `inventory/observers.py` ve `fulfillment/facade.py`  
**Olay:** `on_stock_critical(StockAlert)`

`InventoryManager.attach` dinleyici ekler. Cephe kurulurken kendini ve varsa `AutoRestockObserver`'ı bağlar. Stok servisi kimin günlüğe yazdığını veya tedarik ettiğini bilmez.

### 7.5 Facade — sipariş karşılama

**Nerede:** `fulfillment/facade.py`, sınıf `FulfillmentFacade`  
**Gizlediği iş birliği:** rezervasyon, durum geçişi, toplama planı, kargo seçimi, kesin düşüm, iptal iadesi, olay kaydı.

Ekran ve simülasyon `stage`, `pack`, `ship`, `cancel`, `fulfill` çağırır. İçerideki servislerin sırasını bilmez. `fulfill` tek çağrıda rezervasyondan sevkiyata gider; `PICKING`’de kalmış siparişte ikinci rezervasyon açmaz.

Cephe aynı zamanda gözlemcidir: kritik stok uyarısını `STOCK_CRITICAL` olayına çevirir.

### 7.6 Factory — ürün sınıfı

**Nerede:** `domain/product.py`, sınıf `ProductFactory`  
**Girdi:** `ProductSpec` (SKU, ad, ağırlık, hacim, `HandlingProfile`)  
**Çıktı:** `StandardProduct`, `FragileProduct` veya `ColdChainProduct`

Çağıran `if` ile sınıf seçmez. Eşleme `_KINDS` sözlüğündedir. Her alt sınıf `handling_profile()` ile kendi profilini döndürür. Sipariş kalemi bu profili kopyalar (`OrderBuilder.add_item`); sonrasında kargo ürün nesnesine değil kalem profiline bakar.

### 7.7 Builder — sipariş kurulumu

**Nerede:** `domain/order.py`, sınıf `OrderBuilder`  
**Adımlar:** `with_id`, `ship_to`, `add_item`, `build`

Eksik kimlik, adres veya kalemle `build` sipariş üretmez. Web konsolu yeni siparişi bu builder ile kurar.

### 7.8 Template method — kargo firması

**Nerede:** `shipping/providers.py`  
**İskelet:** `BaseCarrier` — kapasite, profil, şehir, `can_ship`, maliyet, `create_shipment`  
**Özelleştirme:** kurucu parametreleri. `StandardCargoProvider`, `FragileExpressProvider` ve `ColdChainLogisticsProvider` algoritmayı yeniden yazmaz; desteklenen profil, tarife ve ek ücreti tabana verir.

Sözleşme `IShippingProvider` üç şeyi zorunlu kılar: `carrier_name`, `can_ship`, `create_shipment`. Tarife metotları (`estimate_cost`, `estimated_days`) sözleşmede yoktur. Strateji bunları yoksa sonsuz maliyet / süre sayar; tarifesiz minimal sağlayıcı, tarifeli firmanın gerisinde kalır.

### 7.9 Arayüz ve bağımlılığın tersine çevrilmesi

**Nerede:** `contracts/`  
**Arayüzler:** `IOrder`, `IInventoryService`, `IShippingProvider`, `IStockObserver`

Cephe somut `Warehouse` veya `Shelf` bilmez; `IInventoryService` görür. Karşılığı `InventoryManager`’dır. Bu bir GoF deseni değil, katman kuralıdır: üst katman sözleşmeye, alt katman gövdeye bağlanır.

`TransitionContext` ve `_TrackableOrder` protokolleri durum ve cephenin somut `Order` sınıfına kilitlenmesini gevşetir. Sipariş bu alanları taşıdığı sürece durum sınıfı çalışır.

### 7.10 Değer nesneleri

Dondurulmuş taşıyıcılar kimliği ve davranışı ayırır: `Address`, `OrderLine`, `ShelfStock`, `StockAlert`, `Shipment`, `PickTask`, `SupplyOrder`, `FulfillmentEvent`, `ProductSpec`. Kurulduktan sonra alan değişmez. Olay günlüğü ve toplama listesi bu yüzden sonradan sessizce bozulmaz.

### 7.11 Desenlerin birbirine değdiği yer

```mermaid
flowchart LR
    builder["Builder\nOrderBuilder"] --> order["Order"]
    factory["Factory\nProductFactory"] --> order
    order --> state["State\nIOrderState"]
    facade["Facade\nFulfillmentFacade"] --> order
    facade --> pick["Strategy\nIPickingStrategy"]
    facade --> ship["Strategy\nIShippingStrategy"]
    facade --> inv["InventoryManager"]
    inv --> obs["Observer\nIStockObserver"]
    ship --> carrier["Template\nBaseCarrier"]
    facade -. kendisi de dinler .-> obs
```

| Desen | Dosya | Tetikleyen iş |
| --- | --- | --- |
| Factory | `domain/product.py` | Ürün kartı açılışı |
| Builder | `domain/order.py` | Sipariş kalemlerinin kurulması |
| State | `states/order_states.py` | Her durum geçişi ve iptal |
| Strategy (raf) | `picking/strategies.py` | Toplama planı |
| Strategy (kargo) | `shipping/strategies.py` | Sevk |
| Observer | `inventory/manager.py`, `observers.py`, `facade.py` | Eşik altı kesin düşüm |
| Facade | `fulfillment/facade.py` | `stage`, `pack`, `ship`, `cancel`, `fulfill` |
| Template method | `shipping/providers.py` | `can_ship` ve tarife |
| Değer nesnesi | `contracts/types.py`, `picking`, `events` | Hatlar, görevler, olaylar |

## 8. Güncel sınıf ilişkisi

Adım 0 diyagramı (`docs/class-diagram.md`) sözleşmeyi dondurur. Aşağıdaki çizim bugünkü gövdeyi gösterir.

```mermaid
classDiagram
    direction TB

    class IOrder {
        <<interface>>
        +request_transition()
    }
    class IInventoryService {
        <<interface>>
        +reserve()
        +commit_reservation()
        +receive_stock()
    }
    class IStockObserver {
        <<interface>>
        +on_stock_critical()
    }
    class IShippingProvider {
        <<interface>>
        +can_ship()
        +create_shipment()
    }
    class IOrderState {
        <<interface>>
        +handle()
    }
    class IPickingStrategy {
        <<interface>>
        +arrange()
    }
    class IShippingStrategy {
        <<interface>>
        +select()
    }

    class Product
    class ProductFactory
    class Order
    class OrderBuilder
    class Warehouse
    class Shelf
    class InventoryManager
    class AutoRestockObserver
    class PickingPlanner
    class FulfillmentFacade
    class BaseCarrier
    class WarehouseConsole
    class AccountBook

    ProductFactory --> Product
    OrderBuilder --> Order
    Order ..|> IOrder
    Order --> IOrderState
    Warehouse o-- Shelf
    Warehouse o-- Product
    InventoryManager ..|> IInventoryService
    InventoryManager --> Warehouse
    InventoryManager --> IStockObserver
    AutoRestockObserver ..|> IStockObserver
    FulfillmentFacade ..|> IStockObserver
    FulfillmentFacade --> IInventoryService
    FulfillmentFacade --> PickingPlanner
    FulfillmentFacade --> IShippingStrategy
    PickingPlanner --> IPickingStrategy
    PickingPlanner --> IInventoryService
    IShippingStrategy --> IShippingProvider
    BaseCarrier ..|> IShippingProvider
    WarehouseConsole --> FulfillmentFacade
    AccountBook --> WarehouseConsole
```

Somut durumlar `IOrderState` altındadır. Somut raf stratejileri `FifoStrategy` ve `NearestShelfStrategy`. Somut kargo stratejileri `LowestCostShippingStrategy`, `FastestShippingStrategy`, `PreferredCarrierStrategy`. Somut taşıyıcılar `BaseCarrier` altındadır.

## 9. Ekranlar ve uçlar

| Adres | İş | Yazma ucu | Rol |
| --- | --- | --- | --- |
| `/` | Panel | — | giriş yapmış herkes okur |
| `/stok` | Ürün, raf, stok | `/api/products`, `/api/shelves`, `/api/stock` | sahip, amir |
| `/kabul` | İrsaliye, muayene, sayım | `/api/receive`, `/api/inspect`, `/api/count` | sahip, amir |
| `/siparis` | Tek çağrılı sevk | `/api/orders` | sahip, amir |
| `/siparisler` | Liste, iptal, iade | `/api/cancel`, `/api/return` | sahip, amir |
| `/cikis` | Dalga, raf doğrulama, sevk | `/api/stage`, `/api/confirm`, `/api/dispatch` | stage: sahip/amir; confirm: +toplayıcı; dispatch: +paketleyici |
| `/gunluk` | Olay günlüğü | — | giriş yapmış herkes |
| `/kayit`, `/giris` | Hesap | `/api/register`, `/api/login` | herkese açık |

Anlık görüntü `GET /api/snapshot`. Strateji değişimi `POST /api/strategies` (sahip, amir). Demo ve sıfırlama yalnız sahip.

## 10. Kalıcılık

| Veri | Nerede | Not |
| --- | --- | --- |
| Kullanıcı, oturum, üyelik | SQLite `users`, `sessions`, `members` | Parola özeti |
| Depo belgesi | SQLite `warehouses.document`, sürüm sütunu | İki yazma aynı satırın üstüne binmez |
| Eski JSON hesap dosyası | Varsa SQLite’a taşınır | `AccountBook._migrate_json` |
| Tek dosya depo | `DepotFile` | JSON; hesap kapısı kapalı oturumda |

Sunucu, konsol çağrılarını bir kilit ile sıraya koyar. Ayrı tarayıcılar aynı depoda birbirinin yazmasını ezmez; yine de bu bir iş kuyruğu değil, süreç içi kilittir.

## 11. Olay günlüğü

Cephe şu tipleri üretir: `order_reserved`, `order_status_changed`, `pick_plan_created`, `stock_committed`, `stock_critical`, `restock_ordered`, `shipment_created`, `shipment_rejected_after_pack`, `order_cancelled`, `order_restocked`, `fulfillment_failed`.

Günlük satırı iş kanıtıdır. Stok hareketinin kendisi raf ve rezervasyon kayıtlarındadır.

## 12. Bilinçli sınırlar

- Gerçek zamanlı çok kullanıcılı WMS, barkod donanımı ve taşıyıcı entegrasyonu yok. Raf “doğrulaması”, sıradaki görevin raf kimliğini metin olarak karşılaştırmaktır.
- Dalga, oturumdaki doğrulanmamış görevlerdir. Strateji planın rafını belirler; el terminali bekleyenler arasında raf koduna göre sıradaki kodu ister.
- Sevk edilmiş siparişin iadesi durumu geri almaz; mal karantinaya döner.
- Takip kodu `uuid` ile üretilir. Aynı senaryo ikinci kez birebir aynı kodu vermez.
- Komut satırı simülasyonu (`python -m otonom_depo.simulation`) tarayıcı oturumundan ayrı bir depo kurar.

## 13. Sözlük

| Terim | Anlamı |
| --- | --- |
| SKU | Ürün kimliği |
| Rezervasyon | Satılabilir adedi siparişe kilitlemek; raf henüz boşalmaz |
| Kesin düşüm | Planlanan raftan fiziksel adedin inmesi |
| Taşıma profili | `STANDARD`, `FRAGILE`, `COLD_CHAIN` |
| Dalga | Toplanmayı bekleyen raf görevleri |
| Karantina | Satışa kapalı kabul veya iade partisi |
| Cephe | `FulfillmentFacade`; ekranın tek iş kapısı |
