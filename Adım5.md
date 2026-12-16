# Adım 5 — Çıkış deposu

Sipariş karşılama, sektördeki çıkış uygulamasının çekirdeğine çekildi. Dalga toplama, raf kodu doğrulama ve paket sonrası sevkiyat ayrı durur. Tek çağrılık `fulfill` demo ve eski testler için duruyor; o yol da artık toplama planındaki raftan düşüyor.

## Ne değişti

- `InventoryManager.commit_reservation(..., picks=)` verilen raf listesinden düşer. Liste yoksa eski giriş sırası durur. Gözlemci hata verirse düşülen adet yerine konur, rezervasyon silinmez.
- `AutoRestockObserver` tedarik emrini ancak mal rafa girdikten sonra listeye yazar. Sığmayan tedarik emri günlükte başarılı görünmez.
- `receive_stock` tek rafa sığmayan miktarı, toplam sığıyorsa raflara böler. Hiçbir parça, plan tamamlanmadan konmaz.
- `FulfillmentFacade.stage` siparişi `PICKING` bırakır ve planı döndürür. `pack` doğrulanan görevlerle düşer. `ship` paketlenmiş siparişi taşır.
- Tarayıcıda `/cikis` bu akışın ekranıdır: toplamaya al, sıradaki raf kodunu doğrula, sevk et.

## Bilinçli sınır

Kullanıcı, el terminali, ERP ve kalıcı veritabanı bu adımda yok. Sunucu kapanınca oturum silinir. Dalga, açık oturumdaki toplanmamış görevlerdir; raf kodu sıradaki görevin raf kimliğidir.
