# otonomDepo — inceleme raporu

Tarih: 16 Aralık 2026  
Kaynak: `https://github.com/mehmettalidogan/otonomDepo`  
İncelenen uç: `main` @ `6d305f4` (yerel dal `7842c0d` iken 6 commit gerideydi; fast-forward ile güncellendi)

Birleşen işler:

| PR | Dal | Yazar | Teslim |
| --- | --- | --- | --- |
| #1 | `feat/inventory-manager` | nergis albayrak | Adım 2 — `InventoryManager`, `AutoRestockObserver` |
| #2 | `feat/order-states` | ziya10 | Adım 3 — durum sınıfları, `FifoStrategy`, `NearestShelfStrategy` |
| #3 | `feat/fulfillment-facade` | Dilara Hatunoğlu | Adım 4 — kargo, `FulfillmentFacade`, simülasyon |

`python -m unittest discover -s tests -v` sonucu: **89 test, hepsi geçti** (yaklaşık 0,01 sn). Geçen testler mutlu yolu ve kilitli durum kurallarını doğrular. Aşağıdaki iki entegrasyon hatası bu testlerin dışında kalır.

---

## Kısa sonuç

Çekirdek tasarım dersin istediği kalıpları gerçekten kullanıyor: ürün taşıma profili çok biçimli, sipariş geçişi durum nesnelerinde, kargo seçimi stratejide, kritik stok gözlemcide, uçtan uca akış cephede. Sözleşme (`contracts/`) ile gövdenin ayrılması doğru bir sınır.

Sistem, en yakın raf stratejisi seçildiğinde toplayıcıya gösterdiği rafla stoktan düştüğü rafı aynı tutmuyor. Kritik stok tedariki rafa sığmazsa sipariş iptal edilince düşülen mal depoya geri gelmiyor. `README.md` hâlâ yalnızca Adım 0 ve Adım 1'in durduğunu söylüyor.

---

## Ne çalışıyor

- Rezervasyon ya tamamen tutuluyor ya hiç tutulmuyor. Yetersiz kalemde `OutOfStockException` fırlıyor, kısmi kilit kalmıyor.
- `PENDING → PICKING → PACKED → SHIPPED` tek adım. `SHIPPED` ve `CANCELLED` terminal. Rezervasyonsuz sipariş `PACKED` olmuyor.
- Kargo firması ürün sınıfına `isinstance` ile bakmıyor; `OrderLine.handling` okunuyor. Kırılgan kalem standart kargoya çıkmıyor.
- `PACKED` iptalinde iade, geçişten önce kapasite kontrolünden geçiyor. Sığmazsa sipariş `PACKED` kalıyor ve raf değişmiyor. Bu yol belgede anlatıldığı gibi.
- İş sınıfları `print` basmıyor. Simülasyon olay kaydını gösteriyor.
- Adım 3 belgesi, toplama planı ile fiziksel düşümün ayrı olduğunu dürüstçe yazmış.

---

## Bulgular

### 1. Yüksek — Toplama planı ile stok düşümü farklı rafları kullanıyor

`PickingPlanner` seçili stratejiye göre `PickTask` üretir ve raflara dokunmaz. `InventoryManager.commit_reservation` bu listeyi almaz; her SKU'yu her zaman en eski girişten düşer (`src/otonom_depo/inventory/manager.py`, `_deduct_from_warehouse`).

Doğrulama: eski parti uzak rafta (`B-09`, 8 adet), yeni parti yakın rafta (`A-01`, 8 adet), `NearestShelfStrategy`, sipariş 5 adet.

- Plan: `A-01`'den 5
- Düşüm sonrası: `A-01` hâlâ 8, `B-09` 3

Operatör “en yakın raftan topla” görür, kayıt FIFO raftan iner. `FifoStrategy` ile plan ve düşüm aynı anahtarı kullandığı için bu hata görünmez. Örnek depo `WH-ANKARA`'da SU'nun eski partisi zaten en yakın rafta olduğu için otomatik demo da farkı gizler. Adım 3 bunu açık sınır olarak yazmış ve kararı Adım 4'e bırakmış. Adım 4 planı üretip düşümü yine `commit_reservation(reservation_id)` ile yapıyor; karar kapanmamış.

Kapanış: `commit_reservation` (veya yeni bir metot) `PickTask` listesini alsın ve `Warehouse.take(sku, miktar, shelf_id)` ile o raflardan düşsün. Plan ile düşüm aynı miktarı aynı raftan tüketmeli. Strateji testine “planda yazan raf, düşümden sonra azaldı” iddiası eklenmeli.

### 2. Yüksek — Tedarik rafa sığmazsa mal düşer, sipariş iptalinde geri gelmez

`commit_reservation` önce fiziksel stoğu düşer, rezervasyonu siler, sonra gözlemciyi çağırır. `AutoRestockObserver.on_stock_critical` tedarik emrini listeye yazdıktan sonra `receive_stock` çağırır. Yerleştirme `ShelfCapacityError` verirse emir listede kalır, mal rafa girmez, istisna cepheye çıkar.

Cephe `mark_reservation_committed()` satırına hiç gelmez. Sipariş `PICKING` kalır, `reservation_id` durur, envanterde o kimlik artık yoktur. `cancel` bu durumda `PACKED` iade koluna girmez; önce durumu `CANCELLED` yapar, sonra `release_reservation` çağırır. Kimlik silindiği için `UnknownReservationError` fırlatır. Sipariş iptal görünür, düşülen adet depoya dönmez.

Doğrulama: 10 kg kapasiteli tek raf, 10 adet 1 kg ürün, eşik 5, sipariş 6, otomatik tedarik 10 adet.

- `fulfill` → `ShelfCapacityError`
- Fiziksel stok 10'dan 4'e iner, rezervasyon kaydı kalmaz
- Olay günlüğü yine `restock_ordered` yazar (emir, başarısız yerleşimden önce listeye ekleniyor)
- `cancel` → `UnknownReservationError`, durum `CANCELLED`, stok 4'te kalır

Adım 4 hata tablosu gözlemci hatasında “kısmi düşüm olmaz, sipariş `PICKING` kalır” diyor. Düşüm commit sırasında geri alınmıyor. İptal çağrısı da durumu, stok serbest kalmadan önce terminale çekiyor.

Kapanış: kesin düşüm, gözlemci ve durum geçişi tek bir başarı yolunda birleşmeli. Gözlemci patlarsa düşüm geri alınmalı ya da sipariş “stok düştü, tedarik tamamlanamadı” diye işaretlenip iptal iade koluna girmeli. `SupplyOrder` yalnızca `receive_stock` başarıyla dönünce listeye eklenmeli. `RESTOCK_ORDERED` başarısız yerleşimde basılmamalı.

### 3. Orta — Mal kabul tek rafa sığmayan miktarı bölmüyor

`receive_stock` ve `receive_stock_batch` bir SKU'nun tamamını tek rafa koymaya çalışır. İki raf 6 kg alırken 10 kg'lık giriş ikisine birden sığsa da `ShelfCapacityError` olur ve hiç mal girmez. Otomatik tedarik miktarı (`default_order_quantity=10`) demo raflarına bazen sığar, daraltılmış depoda bulgu 2'yi tetikler. İade (`receive_stock_batch`) de aynı kısıtı taşır: `PACKED` iptalinde mallar tek rafta toplanamazsa iptal, belgeyle uyumlu şekilde reddedilir; depo toplamda boş olsa bile.

### 4. Orta — Etkileşimli simülasyon bu hatada kapanır

`run_interactive` yeni siparişte yalnızca `ValueError`, `OutOfStockException` ve `ShippingRejectedError` yakalar (`src/otonom_depo/simulation/runner.py`). Bulgu 2'deki `ShelfCapacityError` ve `UnknownReservationError` bu listenin dışında. Menüden verilen sipariş aynı duruma düşerse döngü iz bırakmadan sonlanır. İptal kolu `Exception` yakaladığı için aynı açık orada yok.

Ayrıca menüdeki “Demo çalıştır” `run_auto_demo` ile **yeni** bir depo kurar. Ekranda görülen stok, kullanıcının o oturumda biriktirdiği depo değildir.

### 5. Orta — Giriş belgeleri güncel değil

`README.md` hâlâ “Depoda Adım 0 sözleşmesi ve Adım 1 çekirdek nesneleri var” diyor. `pyproject.toml` açıklaması “ortak sözleşme (Adım 0)”. Sınıf diyagramı kargo sağlayıcılarını, `PickingPlanner`'ı, `AutoRestockObserver`'ı ve simülasyonu göstermiyor. Adım 4 `IInventoryService`'e `receive_stock_batch`, `set_reorder_threshold` ve `detach` eklemiş; diyagramdaki arayüz bu metotları taşımıyor. Adım notları (`Adım2.md`, `Adım3.md`, `Adım4.md`) asıl davranışın güncel kaynağı. Depoyu ilk açan kişi README'ye bakarsa üç birleşmiş adımı yok sayar.

### 6. Düşük — Sözleşme ve kapsül sınırları

- `InventoryManager`, raf listesi için `Warehouse._shelves` özel alanını okur. `Warehouse` raf gezme metodu vermediği için stok katmanı çekirdeğin içine bağlı. Raf koleksiyonunun adı değişirse mal kabul kırılır.
- `available_quantity`, fiziksel stok rezerveden küçükse 0 gösterir. Tutarsızlık gizlenir.
- Eşik `0` iken koşul `available < 0` olduğu için kritik olay hiç çıkmaz.
- `reserve`, aynı `order_id` için ikinci bir kilit açabilir. Cephe `reservation_id` doluysa ikinci kez açmaz; servis doğrudan çağrılırsa açar.
- Sürekli entegrasyon yok. Testler yerelde çalışıyor, `main`'e her itişte kendiliğinden koşmuyor.
- Takip kodu `uuid` ile üretiliyor. Simülasyon çıktısı aynı senaryoda birebir tekrar etmez. Testler kodun kendisini kilitlemediği için bu bir kırılma değil.

---

## Adım adım

**Adım 0 ve 1 (sözleşme, Mehmet Ali).** Ürün hiyerarşisi, raf kapasitesi, builder ve fabrika sade ve testli. `handling_profile()` kargo dalını ürün sınıfından koparıyor. Bu sınır sonraki adımların işini kolaylaştırmış. Geçici geçiş bekçisinin Adım 3'te durum sınıflarına bırakılması da temiz bir devir.

**Adım 2 (Nergis).** Rezervasyonun atomik kontrolü, eşik bildiriminin yalnızca kesin düşümde yapılması ve gözlemci arayüzü yerinde. Eksik olan, düşümün toplama planına kapalı olması ve gözlemci istisnasının düşümü geri almaması. `receive_stock` “sığan ilk raf” diyor; bölerek yerleştirme yok. Belge bunu vaat de etmiyor. Belgenin vaat ettiği şey, gözlemci hatasında kısmi düşüm olmaması; bunu Adım 4'ün tablosu söylüyor, gövde Adım 2'de.

**Adım 3 (Ziya).** Durum sınıfları kilitli kuralları `if` zinciri olmadan uyguluyor. `can_transition` yan etkisiz. İki strateji aynı veriyi farklı sıraya diziyor ve test bunu ayrı bir depoda kanıtlıyor. Sınır belgesi (plan düşümü bağlamaz, demo depo iki stratejiyi ayırmaz, iptal kilidi cephe çözer) sonraki adım için doğru uyarı. Uyarı Adım 4'te koda dönüşmemiş.

**Adım 4 (Dilara).** Cephe, strateji değiştirme, kargo tarifesi, `PACKED` iptalinde önce kapasite sonra geçiş ve olay şeması beklenen kapsamı karşılıyor. Mutlu yol testi yoğun (32 yeni test). Kopukluk, planın düşüme bağlanmaması ve commit sonrası hatanın telafisiz kalması. Etkileşimli menünün dar `except` listesi bu ikinci hatayı kullanıcıya olay olarak değil, çöken süreç olarak gösterir.

---

## Uzman yorumu

Bu depo, isimlendirme egzersizi değil, çalışan bir nesne modeli. Katmanlar doğru yönde kesilmiş: sözleşme, depo çekirdeği, stok, durum, toplama, kargo, cephe, simülasyon. Bir öğrencinin “Observer ekledik” deyip `print` basmasından belirgin şekilde ileride. Hata türleri anlamlı, kimlikler doğrulanıyor, geçersiz geçiş durumu bozmuyor, testler kuralları tek tek kilitliyor. Adım 3'ün kendi açığını yazması da olgun bir mühendislik refleksi.

Asıl risk tasarımın ortasında duran yarım işlem. Toplama stratejisi bir öneri listesi, stok motoru ise her zaman FIFO. İkisi aynı simülasyonda “gerçek” gibi yan yana durunca strateji değiştirmek ekrandaki görevi değiştirir, depodaki malı değiştirmez. Dersin strateji kalıbından beklediği davranış budur: strateji yalnızca sıralamayı değil, hangi raftan çıkılacağını da belirler. Plan ile `take(shelf_id)` aynı listeyi paylaşmadığı sürece `NearestShelfStrategy` bir rapor üretir, depo başka bir rapor uygular.

İkinci risk işlem sınırıdır. Rezervasyon kurmada “ya hep ya hiç” doğru uygulanmış. Kesin düşümden sonra çalışan tedarik ve durum geçişi aynı sözü vermiyor. Gözlemci, düşüm commit edildikten sonra çağrılıyor ve başarısız olunca ne stok ne sipariş eski yerine dönüyor. İptal de önce durumu terminale alıp sonra kilidi çözmeye çalışıyor; kilit yoksa istisna, mal yerinde değil. Dağıtık sistemlerde buna telafi (compensation) denir. Burada tek süreç ve tek bellek var; telafi için ayrı altyapı gerekmez. `commit` gözlemciden önce bir yer değiştirme listesi tutup hata olursa `place` ile geri koyabilir, ya da gözlemciyi düşüm başarıyla bittikten ve sipariş `PACKED` olduktan sonra, hatayı yutarak olay kaydına yazacak şekilde çağırabilir. İkinci seçenek simülasyon için daha az kırılgandır: tedarik deposunun asıl işi siparişi rehin bırakmak değildir.

Test paketi bu iki birleşim noktasını ölçmüyor. 89 yeşil test, kuralların tek tek doğru olduğunu gösterir. Stratejinin düşürdüğü rafı ve tedarikin patladığı anda stok toplamının korunduğunu göstermez. Bir sonraki test iki satırlık iddia olmalı: en yakın raf planındaki `shelf_id`, düşümden sonra azalan raftır; `receive_stock` kapasite hatası verince fiziksel toplam, çağrıdan önceki toplama eşittir ve sipariş ya `PICKING`'de rezerveli kalır ya da iptal malı iade eder.

Belgeler kodun gerisinde. Üç pull request `main`'e girmiş, paket açıklaması ve README hâlâ Adım 0/1 diyor. Ekip içi `AdımN.md` dosyaları iyi; depoyu dışarıdan okuyan için kapı metni yanlış. Diyagram da Adım 0'da donmuş. Ya “diyagram sözleşmedir, gövde belgededir” diye README'de bir cümle durmalı ya da diyagram Adım 4 sınıflarını içermelidir. İkisi birden sessiz kalırsa sözleşme ile kodun ayrıştığı düşünülür.

Kapsam olarak bu bir simülasyon. Veritabanı, eşzamanlı sipariş ve kalıcı denetim izi yok; ders hedefi için bu eksiklik değil. Eşzamanlılık eklenirse rezervasyon kontrolü ile yazma arasında kilit gerekir. Bugün tek iş parçacığında bile yukarıdaki iki hata, stok rakamının sipariş durumuyla uyuşmamasına yetiyor.

Öncelik sırası: önce bulgu 2 (stok kaybı), sonra bulgu 1 (plan = düşüm), sonra etkileşimli döngünün aynı hataları yakalaması, en sonda README ve diyagram. İlk iki madde kapanmadan yeni özellik eklemek, yeşil testi artırmaya devam eder ve simülasyonun anlattığı hikâye ile deponun tuttuğu mal ayrık kalır.

---

## Doğrulama notu

Kanıtlar bu çalışma kopyasında üretildi. Test koşusu `PYTHONPATH=src` ile `unittest` keşfi. Bulgu 1 ve 2, demo depodan ayrı küçük bir `Warehouse` üzerinde `FulfillmentFacade.fulfill` / `cancel` çağrılarak tekrarlandı. Düzeltme uygulanmadı; depo `6d305f4` üzerine yalnızca bu rapor eklendi.
