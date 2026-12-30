# Adana Haber · son 24 saat

Telefonda tek listede, yarım saatte bir kendiliğinden güncellenen Adana haber akışı:

- 32 yerel ve ilçe sitesi (RSS ya da haber sitemap'i otomatik bulunur),
- soL Haber: Adana'yla ilgili olsun olmasın bütün haberleri "Yerel siteler" altında,
- 18 ulusal kaynağın Adana haberleri (DHA, AA, İHA, Hürriyet, Sabah, Sözcü…),
- 10 konu araması: elektrik ve su kesintileri, Büyükşehir, Valilik, ilçe belediyeleri, ilçeler, Adana Demirspor/Adanaspor, Çukurova Üniversitesi.

Aynı haberin farklı sitelerdeki kopyaları tek satırda birleşir ("+3 kaynak").

## Nasıl çalışıyor

Telefondaki bir web sayfası başka sitelerden veri çekemez (tarayıcı güvenliği). Bu yüzden toplama işini GitHub'ın ücretsiz sunucusu yapar: `scripts/topla.py` yarım saatte bir çalışır, sonuç GitHub Pages'te yayınlanan sayfaya yazılır, sen de o sayfayı telefondan açarsın. Public depolarda bu tamamen ücretsizdir.

## Kurulum (bilgisayardan, ~10 dakika)

1. github.com'da oturum aç → sağ üstte **+** → **New repository**. Ad: `adana-haber`, **Public** seç, **Create repository**.
2. Açılan sayfada **uploading an existing file** bağlantısına tıkla. Zip'i bilgisayarında aç ve içindeki **her şeyi** (`.github` klasörü dahil) sayfaya sürükle → **Commit changes**.
   - `.github` klasörü yüklenmediyse: **Add file → Create new file**, ad kutusuna `.github/workflows/haber.yml` yaz, zip'teki aynı dosyanın içeriğini yapıştır → **Commit changes**.
3. **Settings → Pages** → "Build and deployment" altında **Source: GitHub Actions** seç.
4. **Actions** sekmesi → (sorarsa yeşil "I understand my workflows…" düğmesi) → soldan **Haberleri topla** → **Run workflow** → **Run workflow**. İlk tur 2–5 dakika sürer.
5. Yeşil tik gelince sayfan hazır: `https://KULLANICI-ADIN.github.io/adana-haber/`
   - Android (Chrome): ⋮ menü → **Ana ekrana ekle** (ya da **Uygulamayı yükle**).
   - iPhone (Safari): Paylaş → **Ana Ekrana Ekle**.

Bundan sonra kendiliğinden yarım saatte bir güncellenir; bir şey yapman gerekmez.

## Kullanım

- Turuncu nokta = okunmadı. Başlığa dokununca haber açılır ve okundu sayılır (soluklaşır, listede kalır).
- Haberin sağındaki **✓**: okundu say ve listeden kaldır; o haber bir daha çıkmaz (yanlışlıkla bastıysan alttan **Geri al**). Bu bilgi o cihazın tarayıcısında tutulur, telefonla bilgisayar arasında paylaşılmaz.
- Üstteki çipler: **Okunmamış**, **Yalnız Adana** (Adana dışı haberleri gizler; "Yerel siteler" seçiliyken soL Haber'in bütün haberleri yine gelir), konular (Kesinti, Asayiş, Belediye, Ekonomi, Spor, Eğitim, Kültür).
- Durum satırındaki seçimle tek kaynağa ya da kaynak türüne (yerel, ilçe, ulusal) daralt.
- **+3 kaynak**: aynı haberi veren diğer siteler.
- Çift tik simgesi: görünenlerin hepsini okundu say ve listeden kaldır (alttan **Geri al**).
- Sayfanın en altında **Kaynak durumu**: hangi siteden kaç haber geldiği, hangisinin RSS, sitemap, ana sayfa ya da Google üzerinden geldiği, hangisinin şu an alınamadığı ve nedeni.

## Kaynak ekle / çıkar

GitHub'da `kaynaklar.json` dosyasını aç → kalem simgesi → düzenle → **Commit changes**. Bir sonraki turda geçerli olur.

- Yeni site: `"siteler"` listesine `{"ad": "Site Adı", "site": "ornek.com", "tur": "yerel"}` ekle (`tur`: `yerel`, `ilce` ya da `spor`).
- Sitenin RSS adresini biliyorsan aynı satıra `"rss": "https://..."` ekle.
- Bir kaynağı kapatmak için satıra `"kapali": true` ekle.
- Yeni konu takibi: `"aramalar"` listesine `{"ad": "Metro", "sorgu": "Adana metro"}` gibi bir satır ekle (Google Haberler araması).
- Herhangi bir RSS (ör. bir YouTube kanalının beslemesi): `"rss"` listesine `{"ad": "...", "url": "https://..."}`.

## Adresi değişen site: soL Haber

soL Haber'in hesapları sık sık erişime kapatılıyor; site de kapatılıp yeni bir adrese taşınırsa bir şey yapman gerekmez. Toplayıcı her turda:

1. Sitenin kendisi yeni bir adrese yönlendiriyor mu bakar.
2. Resmi Telegram kanalı (`t.me/solhaber`) ve Bluesky hesabındaki son haber bağlantılarının hangi adrese gittiğine bakar.
3. Yeni adres gerçekten soL'unsa (adı ve haberleri tutuyorsa) oraya geçer. Listedeki eski haberlerin bağlantıları da yeni adrese döner, okuduğun haberler yeniden çıkmaz.

Hangi adresin kullanıldığı, değiştiyse ne zaman ve nasıl bulunduğu **Kaynak durumu**'nda soL Haber'in altında yazar.

Bulamazsa elle ekle: `kaynaklar.json`'daki soL Haber satırında `"site": "haber.sol.org.tr"` yerine yeni adresi yaz → **Commit changes**. Telegram ya da Bluesky hesabı değişirse aynı satırdaki `"telegram"` ve `"bluesky"` adlarını güncelle.

Aynı takibi başka bir siteye de kurabilirsin: satırına `"takip": {"isim": "Sitenin başlığında geçen ad", "telegram": "kanaladi"}` ekle.

## Sınırlar

- **Instagram, X ve Facebook hesapları yok.** Bu platformlar giriş yapmadan içerik okutmuyor, ücretsiz ve kalıcı bir yolu yok. O hesapları kendi uygulamalarında bildirim açarak takip et. (@adana.haberleri'nin sitesi adanahaberleri.net zaten listede.)
- RSS'i bulunamayan sitelerin haberleri ana sayfadaki bağlantılardan okunur (kaynak durumunda "ana sayfa"). Bu haberlerin saati, yayın saati değil toplayıcının onları ilk gördüğü saattir.
- Site hiç açılmıyorsa (bazı yerel siteler yurt dışı sunuculara kapalı ya da çok yavaş) haberler Google Haberler üzerinden gelir; o zaman yalnızca Google'ın taradığı haberler görünür. Kaynak durumunda sarı noktayla ve "siteden okunamadı: …" notuyla işaretlidir.
- Bugün haber gelmeyen kaynakta "sitedeki son haber X gün önce" yazıyorsa sorun bizde değil: site o süredir haber girmemiş.
- GitHub zamanlanmış işleri yoğunlukta birkaç dakika, bazen daha fazla geciktirebilir.
- Sayfa herkese açık bir adreste durur (arama motorlarına kapalı); içinde yalnızca haber başlıkları, kısa özetler ve bağlantılar var.

## Sorun çıkarsa

- **"Son güncelleme X saat önce" uyarısı:** Actions sekmesinde son çalışmaya bak. Kırmızıysa tıklayıp hatalı adımı aç; **Run workflow** ile elle tekrar dene.
- **"Henüz haber listesi yok":** Settings → Pages'te Source'un **GitHub Actions** olduğundan emin ol, sonra workflow'u çalıştır.
- **Zamanlama durdu:** GitHub, public depolarda 60 gün hareketsiz kalan zamanlanmış işleri kapatır. Workflow bunu önlemek için ayda bir küçük bir commit atar. Yine de kapanırsa Actions sekmesinde **Enable workflow** de.
- **Bir site hep kırmızı:** siteyi tarayıcıda aç; sayfanın altında RSS bağlantısı varsa `kaynaklar.json`'da o siteye `"rss"` olarak ekle.

## RSS okuyucu tercih edersen

İlk turdan sonra `https://KULLANICI-ADIN.github.io/adana-haber/feeds.opml` adresinde bulunan tüm beslemelerin listesi var. Feeder, Inoreader, Feedly gibi bir uygulamaya "OPML içe aktar" ile yükleyebilirsin.

## Bilgisayarda denemek

```
python3 scripts/topla.py --kaynaklar kaynaklar.json --durum state.json --cikti site
cp -r web/. site/
python3 -m http.server -d site 8000
```

Sonra tarayıcıda `http://localhost:8000`. Script yalnızca Python 3.10+ standart kütüphanesini kullanır.
