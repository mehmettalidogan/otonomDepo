# Adım 1 — Çekirdek nesneler

Mehmet Ali. Ürün hiyerarşisi, rafın ağırlık/hacim kuralı, siparişin kurulması ve başlangıç deposu. Stok motoru, durum sınıfları ve arayüz bu adımda yok.

Kod `src/otonom_depo/domain/` altında. Örnek veri `load_demo_warehouse()` ve `build_demo_order()`.

## Tasarım kalıpları

### Soyutlama

`Product` soyut sınıftır, doğrudan kurulamaz. Alt sınıflar `handling_profile()` metodunu kendileri doldurur. `Order`, Adım 0'daki `IOrder` arayüzünü uygular; depo ve kargo somut sınıfın iç alanlarını değil bu sözleşmeyi görür.

### Kalıtım

`StandardProduct`, `FragileProduct` ve `ColdChainProduct`, `Product` tabanından türer. Ağırlık, hacim ve kimlik tabanda tutulur. Alt sınıflar yalnızca taşıma profilini değiştirir. Plandaki iki özel tip `FragileProduct` ve `ColdChainProduct`'tır. Sıradan ürün için `StandardProduct` eklendi; taban soyut kaldığı için üçüncü somut sınıf gerekti.

### Kapsülleme

Ürün alanları dışarıdan yazılmaz; okumak için property vardır. Rafın giriş listesi (`_Lot`) modülün dışında yoktur. Yerleştirme sığmazsa `ShelfCapacityError` fırlatılır ve raftaki eski mal yerinde kalır. Sipariş kalemleri `tuple` olarak saklanır. Rezervasyon kimliği `bind_reservation` ile bağlanır, alana doğrudan yazılmaz.

### Çok biçimlilik

Kargo profili `product.handling_profile()` ile okunur. Çağıran kod `isinstance` ile kırılgan ya da soğuk zincir diye dallanmaz. `OrderBuilder.add_item` bu metodun dönüşünü kaleme kopyalar. Fabrika da aynı profili sınıf seçiminde kullanır.

### Factory

`ProductFactory`, Simple Factory'dir. `ProductSpec` içinde SKU, ad, ağırlık, hacim ve `HandlingProfile` vardır. `create`, profili bir sözlükten sınıfa çevirir:

| Profil | Sınıf |
| --- | --- |
| `STANDARD` | `StandardProduct` |
| `FRAGILE` | `FragileProduct` |
| `COLD_CHAIN` | `ColdChainProduct` |

Çağıran kod alt sınıfı kendisi kurmaz.

### Builder

`OrderBuilder` siparişi parça parça toplar: `with_id`, `ship_to`, `add_item`, `build`. `build` çağrılınca kimlik, adres ve en az bir kalem yoksa sipariş oluşmaz. Aynı SKU birden fazla eklenirse miktarlar tek kalemde birleşir. Kurulan `Order` durumu `PENDING` başlar.

## Sipariş geçişi

Durum makinesi (State) Adım 3'te Ziya'ya ait. `Order.request_transition` şimdilik `_ContractTransitionGuard` üzerinden Adım 0'da kilitlenen kuralları uygular:

- İleri yol tek adımdır: `PENDING` → `PICKING` → `PACKED` → `SHIPPED`.
- `SHIPPED` ve `CANCELLED` durumundan çıkılmaz. Sevk edilmiş sipariş iptal edilmez.
- `PENDING`, `PICKING` ve `PACKED` iptal edilebilir. İptalde bağlı rezervasyon kimliği silinir.
- `PACKED` için `bind_reservation` zorunludur. Rezervasyon kaydının kendisi Adım 2'de Nergis'tedir; burada yalnız kimlik tutulur.

Geçersiz istek `InvalidOrderTransitionError` fırlatır ve durum değişmez.

## Raf ve depo

`Shelf.place` ek ağırlık ve ek hacmi birlikte kontrol eder. Biri aşılırsa yerleştirme yapılmaz. Her mal kabulü ayrı giriş olarak durur. `stocks()` aynı SKU'yu tek satıra indirir ve en eski giriş tarihini yazar. `take` önce en eski girişi düşer; hangi rafın seçileceği Adım 3'teki toplama stratejisindedir.

`Warehouse` ürün kataloğunu ve rafları tutar. `place(sku, miktar, raf, tarih)` katalogdaki ürünü adlandırılmış rafa koyar. `quantity_of` fiziksel toplamdır; rezerve payı düşmez. `placements_of` sıra sözü vermez.

## Örnek depo `WH-ANKARA`

| Raf | Koridor / göz | Kapasite | Mal |
| --- | --- | --- | --- |
| A-01 | A / 1 | 50 kg, 0,2 m³ | 40 × SU, 1 Aralık 2026 09:00 UTC |
| A-02 | A / 2 | 20 kg, 0,1 m³ | 10 × SU (aynı gün 14:00), 6 × VAZO (2 Aralık) |
| B-01 | B / 1 | 10 kg, 0,05 m³ | 30 × ASI (3 Aralık) |

| SKU | Ürün | Sınıf | Birim |
| --- | --- | --- | --- |
| SKU-SU | Pet şişe su | `StandardProduct` | 0,5 kg, 0,001 m³ |
| SKU-VAZO | Cam vazo | `FragileProduct` | 1,2 kg, 0,008 m³ |
| SKU-ASI | Soğuk zincir aşı | `ColdChainProduct` | 0,05 kg, 0,0002 m³ |

SU iki rafta durur ve A-01'deki parti daha eskidir. FIFO ile en yakın raf aynı veriyi farklı sıraya dizebilsin diye böyle kuruldu.

`build_demo_order` `ORD-1001` üretir: Çankaya'ya 2 su ve 1 vazo.

## Bu adımda yazılmayanlar

| Konu | Sahibi |
| --- | --- |
| Rezervasyon, kritik stok, `InventoryManager` | Nergis, Adım 2 |
| `OrderState`, `FifoStrategy`, `NearestShelfStrategy` | Ziya, Adım 3 |
| `FulfillmentFacade`, kargo stratejisi, simülasyon ekranı | Dilara, Adım 4 |

İş sınıflarında `print` yoktur.

## Test

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

`tests/test_domain.py` kapasite, profil kopyası, geçiş kuralları ve örnek depoyu kontrol eder.
