#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Adana haber toplayıcı.

kaynaklar.json'daki yerel siteleri tarar (RSS / Atom / Google haber sitemap'ini
kendisi bulur), bulamadıklarını ve ulusal medyayı Google Haberler RSS'inden
çeker, tekrar eden haberleri birleştirir ve son 24 saati news.json'a yazar.
Kapatıldıkça adres değiştiren kaynakların (soL Haber) yeni adresini de bulur.

    python3 scripts/topla.py --kaynaklar kaynaklar.json --durum state.json --cikti site

Yalnızca Python standart kütüphanesini kullanır (3.10+).
"""
import argparse
import gzip
import hashlib
import html
import json
import random
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

TR = timezone(timedelta(hours=3))
PENCERE_SAAT = 24          # sayfada gösterilecek süre
SAKLA_SAAT = 72            # durum dosyasında tutulacak süre
GOOGLE_ARALIK_DK = 55      # aynı Google sorgusunu en sık bu kadar dakikada bir sor
KESIF_ARALIK_SAAT = 12     # besleme bulunamayan ya da bayatlayan siteyi bu kadar saatte bir yeniden dene
SAYFA_KESIF_SAAT = 24      # ana sayfadan okunan sitede günde bir gerçek besleme ara
HTML_EN_AZ = 5             # ana sayfa yedeği için en az bu kadar haber bağlantısı gerekir
KESIF_SURUMU = 2           # keşif mantığı değişince artır: eski "bulunamadı" kararları beklemeden yeniden denenir
ZAMAN_ASIMI = 15
MAKS_BAYT = 6_000_000
UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")
SSL_BAGLAM = ssl.create_default_context()

YAYGIN_YOLLAR = [
    "/rss", "/rss.xml", "/feed", "/feed/", "/rss/anasayfa", "/rss/sondakika",
    "/rss/son-dakika", "/rss/tum-haberler", "/rss/haberler", "/rss/gundem",
    "/export/rss", "/index.rss", "/sitemap-news.xml", "/news-sitemap.xml",
    "/sitemap/news.xml", "/sitemaps/news.xml", "/sitemap_news.xml",
    "/googlenews.xml", "/sitemap/googlenews.xml", "/news_sitemap.xml",
    "/rss.php", "/feed.xml", "/atom.xml", "/rss/manset", "/rss/sondakika.xml",
]
MAKS_KESIF_ISTEK = 24
LISTE_EN_COK = 10          # tarihli haber listesinden en çok bu kadar sayfa geriye git
PAYLASIM_GUN = 14          # adres takibinde bundan eski paylaşımlara bakma
ADRES_DONUS_SAAT = 12      # bırakılmış eski adrese, yenisi en az bu kadar süredir açılmıyorsa dön


# ----------------------------------------------------------------- HTTP

class Hata(Exception):
    pass


def getir(url, zaman_asimi=ZAMAN_ASIMI):
    """(son_url, content_type, bayt) döndürür; hata durumunda Hata fırlatır."""
    istek = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
                  "text/xml;q=0.9, text/html;q=0.8, */*;q=0.5",
        "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.5",
        "Accept-Encoding": "gzip, deflate",
    })
    try:
        with urllib.request.urlopen(istek, timeout=zaman_asimi, context=SSL_BAGLAM) as y:
            veri = y.read(MAKS_BAYT + 1)
            if len(veri) > MAKS_BAYT:
                raise Hata("yanıt çok büyük")
            kod = (y.headers.get("Content-Encoding") or "").lower()
            if "gzip" in kod:
                veri = gzip.decompress(veri)
            elif "deflate" in kod:
                try:
                    veri = zlib.decompress(veri)
                except zlib.error:
                    veri = zlib.decompress(veri, -zlib.MAX_WBITS)
            return y.geturl(), y.headers.get("Content-Type", ""), veri
    except urllib.error.HTTPError as e:
        raise Hata(f"HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise Hata(f"bağlantı: {str(e.reason)[:60]}") from None
    except (TimeoutError, OSError) as e:
        raise Hata(f"zaman aşımı/ağ: {str(e)[:60]}") from None
    except (EOFError, zlib.error) as e:
        raise Hata(f"sıkıştırma: {str(e)[:60]}") from None


def coz(veri, ctype=""):
    """Baytları metne çevirir; Türkçe sitelerdeki karışık kodlamalara dayanıklı."""
    if veri.startswith(b"\xef\xbb\xbf"):
        return veri[3:].decode("utf-8", "replace")
    if veri[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return veri.decode("utf-16", "replace")
    try:
        return veri.decode("utf-8")
    except UnicodeDecodeError:
        pass
    bas = veri[:3000].decode("ascii", "ignore")
    m = (re.search(r'encoding=["\']([\w.-]+)["\']', bas[:400], re.I)
         or re.search(r"charset=[\"']?([\w.-]+)", ctype or "", re.I)
         or re.search(r"<meta[^>]+charset=[\"']?([\w.-]+)", bas, re.I))
    kodlama = m.group(1).lower() if m else "utf-8"
    if kodlama in ("iso-8859-9", "latin5", "windows-1254", "cp1254", "iso-8859-1", "latin1"):
        kodlama = "cp1254"
    if kodlama in ("utf-8", "utf8"):
        return veri.decode("utf-8", "replace")
    try:
        return veri.decode(kodlama, "replace")
    except LookupError:
        return veri.decode("utf-8", "replace")


# ----------------------------------------------------------------- tarih

TR_AY = {"ocak": "Jan", "oca": "Jan", "şubat": "Feb", "şub": "Feb", "mart": "Mar",
         "nisan": "Apr", "nis": "Apr", "mayıs": "May", "haziran": "Jun", "haz": "Jun",
         "temmuz": "Jul", "tem": "Jul", "ağustos": "Aug", "ağu": "Aug", "eylül": "Sep",
         "eyl": "Sep", "ekim": "Oct", "eki": "Oct", "kasım": "Nov", "kas": "Nov",
         "aralık": "Dec", "ara": "Dec"}
TR_GUN = r"\b(pazartesi|cumartesi|çarşamba|perşembe|salı|cuma|pazar|pzt|sal|çar|per|cum|cmt|paz)\b"


def tr_kucuk(s):
    return s.replace("I", "ı").replace("İ", "i").lower()


def _iso(s):
    s = s.strip().replace(" ", "T", 1) if re.match(r"\d{4}-\d\d-\d\d \d", s) else s.strip()
    s = re.sub(r"[zZ]$", "+00:00", s)
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s)
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    return datetime.fromisoformat(s)


def tarih_coz(s):
    """Metinden tz'li datetime; anlaşılamazsa None. Saat dilimi yoksa Türkiye saati."""
    if not s:
        return None
    s = html.unescape(s).strip()
    dt = None
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = _iso(s)
        except ValueError:
            dt = None
    if dt is None:
        k = tr_kucuk(s)
        k = re.sub(TR_GUN + r",?\s*", "", k)
        for tr, en in sorted(TR_AY.items(), key=lambda x: -len(x[0])):
            k = re.sub(r"\b" + tr + r"\b", en, k)
        try:
            dt = parsedate_to_datetime(k)
        except (TypeError, ValueError, IndexError):
            m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?:\D+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", k)
            m2 = re.search(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?\s+(\d{4})(?:\D+(\d{1,2}):(\d{2}))?", k, re.I)
            try:
                if m:
                    g, a, y, sa, dk, sn = m.groups()
                    dt = datetime(int(y), int(a), int(g), int(sa or 0), int(dk or 0), int(sn or 0))
                elif m2:
                    g, a, y, sa, dk = m2.groups()
                    dt = datetime.strptime(f"{g} {a} {y} {sa or 0}:{dk or 0}", "%d %b %Y %H:%M")
            except ValueError:
                dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TR)
    return dt.astimezone(timezone.utc)


def tarih_duzelt(dt, simdi):
    """Gelecekte görünen tarihler genelde yanlış saat dilimi etiketidir (TR saati +00:00 yazılmış)."""
    if dt is None:
        return None
    if dt > simdi + timedelta(minutes=10):
        dt = dt - timedelta(hours=3)
        if dt > simdi + timedelta(minutes=10):
            return None
    if dt.year < 2000:
        return None
    return dt


# ----------------------------------------------------------------- XML

XML_VARLIK = {"amp", "lt", "gt", "quot", "apos"}


def xml_temizle(s):
    s = s.lstrip("﻿")
    s = re.sub(r"^\s*<\?xml[^>]*\?>", "", s)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)

    def varlik(m):
        ad = m.group(1)
        if ad in XML_VARLIK:
            return m.group(0)
        c = html.unescape("&%s;" % ad)
        if c.startswith("&"):
            return "&amp;%s;" % ad
        return "".join("&#%d;" % ord(ch) for ch in c)

    s = re.sub(r"&([A-Za-z][A-Za-z0-9]{1,31});", varlik, s)
    s = re.sub(r"&(?!(?:[A-Za-z][A-Za-z0-9]{1,31}|#\d{1,7}|#[xX][0-9A-Fa-f]{1,6});)", "&amp;", s)
    return s


def _ad(etiket):
    return etiket.rsplit("}", 1)[-1].lower() if isinstance(etiket, str) else ""


def _metin(el, *adlar):
    for c in el:
        if _ad(c.tag) in adlar:
            t = "".join(c.itertext()).strip()
            if t:
                return t
    return ""


def _atom_link(el):
    yedek = ""
    for c in el:
        if _ad(c.tag) == "link" and c.get("href"):
            rel = (c.get("rel") or "alternate").lower()
            if rel == "alternate":
                return c.get("href")
            yedek = yedek or c.get("href")
    return yedek


def _xml_ayristir(kok):
    ad = _ad(kok.tag)
    if ad == "sitemapindex":
        alt = [(_metin(sm, "loc"), _metin(sm, "lastmod")) for sm in kok if _ad(sm.tag) == "sitemap"]
        return "endeks", [(loc, lm) for loc, lm in alt if loc]
    ogeler = []
    if ad in ("rss", "rdf"):
        for it in kok.iter():
            if _ad(it.tag) != "item":
                continue
            link = _metin(it, "link") or _atom_link(it)
            if not link:
                guid = _metin(it, "guid")
                if guid.startswith("http"):
                    link = guid
            kaynak_ad, kaynak_url = "", ""
            for c in it:
                if _ad(c.tag) == "source":
                    kaynak_ad = "".join(c.itertext()).strip()
                    kaynak_url = c.get("url") or ""
            ogeler.append({
                "baslik": _metin(it, "title"),
                "link": link,
                "tarih": _metin(it, "pubdate", "date", "published", "updated", "issued", "created", "modified"),
                "ozet": _metin(it, "description", "summary", "encoded", "content"),
                "gkaynak": kaynak_ad, "gsite": kaynak_url,
            })
        return "besleme", ogeler
    if ad == "feed":
        for en in kok:
            if _ad(en.tag) != "entry":
                continue
            ogeler.append({
                "baslik": _metin(en, "title"),
                "link": _atom_link(en) or _metin(en, "id"),
                "tarih": _metin(en, "published", "updated", "issued", "created"),
                "ozet": _metin(en, "summary", "content"),
            })
        return "besleme", ogeler
    if ad == "urlset":
        for u in kok:
            if _ad(u.tag) != "url":
                continue
            baslik, tarih = "", ""
            for d in u.iter():
                n = _ad(d.tag)
                if n == "title" and not baslik:
                    baslik = "".join(d.itertext()).strip()
                elif n == "publication_date" and not tarih:
                    tarih = (d.text or "").strip()
            if not baslik:
                continue  # sıradan sitemap: başlık yok, işe yaramaz
            ogeler.append({"baslik": baslik, "link": _metin(u, "loc"),
                           "tarih": tarih or _metin(u, "lastmod"), "ozet": ""})
        return "sitemap", ogeler
    return "bilinmiyor", []


def _rx(blok, *adlar):
    for ad in adlar:
        m = re.search(r"<(?:[\w-]+:)?%s\b[^>]*>(.*?)</(?:[\w-]+:)?%s\s*>" % (ad, ad), blok, re.S | re.I)
        if m:
            t = m.group(1).strip()
            t = re.sub(r"^<!\[CDATA\[(.*?)\]\]>$", r"\1", t, flags=re.S).strip()
            if t:
                return t
    return ""


def _regex_ayristir(s):
    """XML bozuksa son çare: item/entry/url bloklarını düzenli ifadeyle sök."""
    ogeler = []
    for etiket, blok in re.findall(r"<((?:[\w-]+:)?(?:item|entry))\b[^>]*>(.*?)</\1\s*>", s, re.S | re.I):
        link = _rx(blok, "link")
        if not link:
            m = re.search(r"<link\b[^>]*href=[\"']([^\"']+)", blok, re.I)
            link = m.group(1) if m else ""
        if not link:
            g = _rx(blok, "guid")
            link = g if g.startswith("http") else ""
        m = re.search(r"<source\b[^>]*url=[\"']([^\"']+)[\"'][^>]*>(.*?)</source>", blok, re.S | re.I)
        ogeler.append({"baslik": _rx(blok, "title"), "link": link,
                       "tarih": _rx(blok, "pubDate", "date", "published", "updated"),
                       "ozet": _rx(blok, "description", "summary", "encoded", "content"),
                       "gkaynak": html.unescape(m.group(2)).strip() if m else "",
                       "gsite": m.group(1) if m else ""})
    if ogeler:
        return "besleme", ogeler
    for blok in re.findall(r"<url\b[^>]*>(.*?)</url\s*>", s, re.S | re.I):
        baslik = _rx(blok, "title")
        if baslik:
            ogeler.append({"baslik": baslik, "link": _rx(blok, "loc"),
                           "tarih": _rx(blok, "publication_date", "lastmod"), "ozet": ""})
    return ("sitemap" if ogeler else "bilinmiyor"), ogeler


def ayristir(metin):
    """('besleme'|'sitemap'|'endeks'|'bilinmiyor', liste)"""
    govde = re.sub(r"^\s*<\?xml[^>]*\?>", "", metin.lstrip("﻿"))
    bas = govde[:2000].lower()
    if not re.search(r"<(?:[\w-]+:)?(rss|feed|rdf|urlset|sitemapindex)\b", bas):
        return "bilinmiyor", []
    for deneme in (govde, xml_temizle(govde)):
        try:
            return _xml_ayristir(ET.fromstring(deneme))
        except ET.ParseError:
            continue
    return _regex_ayristir(govde)


# ----------------------------------------------------------------- metin

def temiz_metin(s, uzunluk=None):
    if not s:
        return ""
    s = re.sub(r"<!\[CDATA\[|\]\]>", "", s)
    for _ in range(2):  # bazı beslemeler HTML'i iki kez kaçışlıyor (&lt;p&gt;)
        s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.S | re.I)
        s = re.sub(r"<[^>]+>", " ", s)
        s = html.unescape(s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if uzunluk and len(s) > uzunluk:
        s = s[:uzunluk].rsplit(" ", 1)[0].rstrip(",.;:-–") + "…"
    return s


IMZA_RX = re.compile(r"^(?:Haber Merkezi|Dış Haberler)\s+(?=\S)")   # özetin başına yapışan imza


def link_normal(link, taban=""):
    link = html.unescape((link or "").strip())
    if not link:
        return ""
    if taban:
        link = urllib.parse.urljoin(taban, link)
    p = urllib.parse.urlsplit(link)
    if p.scheme not in ("http", "https"):
        return ""
    sorgu = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith(("utm_", "fbclid", "gclid"))]
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path, urllib.parse.urlencode(sorgu), ""))


def kimlik(link):
    p = urllib.parse.urlsplit(link)
    anahtar = p.netloc.lower().removeprefix("www.") + p.path.rstrip("/") + ("?" + p.query if p.query else "")
    return hashlib.sha1(anahtar.encode("utf-8")).hexdigest()[:14]


# ----------------------------------------------------------------- etiketler

ETIKETLER = {
    "kesinti": r"kesinti|elektrik|toroslar|\baski\b|su verileme|arıza|meteoroloji|turuncu kod|sarı kod|sağanak|fırtına|deprem|sel felaket|taşkın|dolu yağ|uyarı",
    "asayis": r"kaza|yaralı|yaraland|öldü|hayatını kaybet|cinayet|silahlı|bıçak|gözaltı|tutuklan|operasyon|yangın|hırsız|uyuşturucu|kavga|saldırı|ceset|cansız beden|boğul|polis|jandarma|firari",
    "belediye": r"belediye|büyükşehir|meclis|başkan vekili|ihale|asfalt|zabıta|muhtar",
    "ekonomi": r"adaso|ticaret odası|ticaret borsası|ihracat|sanayi|\bosb\b|yatırım|fiyat|\bzam\b|zamlandı|esnaf|tarım|hasat|çiftçi|pamuk|narenciye|kira",
    "spor": r"demirspor|adanaspor|\bmaç|\blig\b|\bligi|\bgol|transfer|teknik direktör|şampiyon|futbol|basketbol|voleybol",
    "egitim": r"üniversite|okul|öğrenci|öğretmen|\blgs\b|\byks\b|kampüs|eğitim",
    "kultur": r"festival|konser|tiyatro|sergi|sinema|altın koza|karnaval|kitap|müze|söyleşi",
}
ETIKET_RX = {k: re.compile(v) for k, v in ETIKETLER.items()}
ADANA_RX = re.compile(
    r"adana|seyhan|yüreğir|çukurova|sarıçam|ceyhan|kozan|imamoğlu|karataş|yumurtalık|pozantı|"
    r"karaisalı|aladağ|\bfeke|saimbeyli|tufanbeyli|demirspor|adanaspor|toroslar|\baski\b|incirlik|misis|balcalı")


def etiketle(metin):
    k = tr_kucuk(metin)
    return [ad for ad, rx in ETIKET_RX.items() if rx.search(k)]


# ----------------------------------------------------------------- keşif

def _alan(url):
    return urllib.parse.urlsplit(url).netloc.lower().split("@")[-1].split(":")[0].removeprefix("www.")


def _ayni_site(url, taban):
    a, b = _alan(url), _alan(taban)
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


# Yolun içinde ayrı bir parça olarak rss/feed/atom geçiyorsa besleme adayıdır:
# /rss, /feed/, /rss.xml, /rss/gundem, /rss-genel-0.xml, /index.php?rss=1 ...
BESLEME_YOL_RX = re.compile(r"(^|[/\-_.=])(rss|feed|atom)([/\-_.?=&]|$)", re.I)


def _html_beslemeleri(html_metin, taban):
    adaylar = []
    for etiket in re.findall(r"<link\b[^>]*>", html_metin, re.I):
        if re.search(r"application/(rss|atom)\+xml", etiket, re.I):
            m = re.search(r"href=[\"']([^\"']+)", etiket, re.I)
            if m and "comment" not in m.group(1).lower() and "yorum" not in m.group(1).lower():
                adaylar.append(urllib.parse.urljoin(taban, html.unescape(m.group(1).strip())))
    for href in re.findall(r"<a\b[^>]*href=[\"']([^\"'#]+)", html_metin, re.I):
        h = html.unescape(href).strip()
        hl = h.lower()
        if hl.startswith(("javascript", "mailto", "tel:")):
            continue
        tam = urllib.parse.urljoin(taban, h)
        p = urllib.parse.urlsplit(tam.lower())
        yol = p.path + ("?" + p.query if p.query else "")
        if BESLEME_YOL_RX.search(yol) and not re.search(r"comment|yorum", yol) and _ayni_site(tam, taban):
            adaylar.append(tam)
    return list(dict.fromkeys(adaylar))


def _html_mi(metin):
    """Sunucunun döndürdüğü şey bir HTML sayfası mı (besleme listesi olabilir)?"""
    return bool(re.search(r"<(html|head|body|a|div|table|meta)\b", metin[:20000], re.I))


def _alt_sitemap_sec(alt):
    """Sitemap endeksinden okunacak alt sitemap'leri seçer, en yenisi önce.
    alt: [(adres, lastmod)]. Haber adlıları tercih eder; tarih yoksa listenin iki ucunu dener
    (bazı siteler eskiden yeniye, bazıları yeniden eskiye sıralar)."""
    haber = [a for a in alt if re.search(r"news|haber|google|gundem|son-?dakika", a[0], re.I)]
    havuz = haber or alt
    if havuz and all(lm for _, lm in havuz):
        sirali = sorted(havuz, key=lambda a: (tarih_coz(a[1]) or datetime.min.replace(tzinfo=timezone.utc)),
                        reverse=True)
        return [loc for loc, _ in sirali[:3]]
    locs = [loc for loc, _ in havuz]
    return list(dict.fromkeys(locs[:2] + locs[-2:]))


def besleme_dene(url, simdi):
    """Bir aday adresi indirip ayrıştırır: (tur, ogeler, son_url, html_metni_veya_None)."""
    son_url, ctype, veri = getir(url)
    metin = coz(veri, ctype)
    tur, ogeler = ayristir(metin)
    if tur == "endeks":
        toplam = []
        for a in _alt_sitemap_sec(ogeler):
            try:
                _, ct2, v2 = getir(a)
                t2, o2 = ayristir(coz(v2, ct2))
                if t2 in ("sitemap", "besleme"):
                    toplam += o2
            except Hata:
                continue
        return ("sitemap" if toplam else "bilinmiyor"), toplam, son_url, None
    if tur == "bilinmiyor":
        return tur, [], son_url, (metin if _html_mi(metin) else None)
    return tur, ogeler, son_url, None


# ----------------------------------------------------------------- ana sayfa yedeği

SAYFA_DISLA_RX = re.compile(
    # kategori, etiket, yazar, sayfalama, arama gibi liste sayfaları
    r"/(category|categories|kategori|etiket|tag|tags|konu|yazar|yazarlar|author|authors|page|sayfa|"
    r"arama|search|iletisim|kunye|hakkimizda|hakkinda|reklam|uyelik|giris|kayit|login|register|"
    r"rss|feed|wp-admin|wp-content|wp-json|amp)(/|$|\.)"
    # gizlilik politikası, KVKK metni gibi sabit sayfalar
    r"|/(gizlilik|kvkk|cerez|cookie|kullanim-kosul|aydinlatma|iletisim|kunye|reklam|abonelik)[\w-]*/?$",
    re.I)
DOSYA_RX = re.compile(r"\.(jpe?g|png|gif|webp|svg|pdf|mp4|mp3|zip|css|js)$", re.I)


def _haber_yolu_mu(yol):
    """Adres bir haber sayfasına mı benziyor (menü, kategori, sabit sayfa değil)?"""
    parcalar = [s for s in yol.split("/") if s]
    if not parcalar or SAYFA_DISLA_RX.search(yol) or DOSYA_RX.search(yol):
        return False
    son = parcalar[-1]
    if re.search(r"\d{3,}", yol):                 # /haber/12345, -23363.html, /h/12345
        return True
    if re.search(r"/20\d\d/\d{1,2}/", yol):        # tarihli WordPress adresi
        return True
    return son.count("-") >= 3                     # uzun kısa ad: /kozanda-yolcu-otobusu-devrildi/


def html_haberleri(metin, taban, en_cok=80):
    """Beslemesi olmayan sitenin ana sayfasından haber bağlantılarını çıkarır.
    Tarih bilinmez; haber ilk görüldüğü saatle listelenir."""
    goruldu, ogeler = set(), []
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a\s*>", metin, re.S | re.I):
        nit, ic = m.group(1), m.group(2)
        hm = re.search(r"href\s*=\s*[\"']([^\"'#]+)", nit, re.I)
        if not hm:
            continue
        url = link_normal(hm.group(1), taban)
        if not url or not _ayni_site(url, taban):
            continue
        if not _haber_yolu_mu(urllib.parse.unquote(urllib.parse.urlsplit(url).path)):
            continue
        baslik = temiz_metin(ic)
        if len(baslik) < 20:  # resimli bağlantı: başlık title/alt niteliğinde olabilir
            t = re.search(r"\b(?:title|alt)\s*=\s*[\"']([^\"']{20,})[\"']", nit + " " + ic, re.I)
            baslik = temiz_metin(t.group(1)) if t else baslik
        baslik = re.sub(r"^\d{1,2}[:.]\d{2}\s*[-–|:]?\s*", "", baslik).strip()
        if len(baslik) < 20 or len(baslik.split()) < 4:
            continue
        anahtar = kimlik(url)
        if anahtar in goruldu:
            continue
        goruldu.add(anahtar)
        ogeler.append({"baslik": baslik[:300], "link": url, "tarih": "", "ozet": ""})
        if len(ogeler) >= en_cok:
            break
    return ogeler


def _taze_sayisi(ogeler, simdi):
    n = 0
    for o in ogeler:
        dt = tarih_duzelt(tarih_coz(o.get("tarih")), simdi)
        if dt and simdi - dt <= timedelta(hours=PENCERE_SAAT):
            n += 1
    return n


def ana_sayfa(site):
    """(yönlendirmelerden sonraki adres, html) ya da Hata."""
    son_hata = None
    for kok in (f"https://{site}/", f"https://www.{site.removeprefix('www.')}/", f"http://{site}/"):
        try:
            son_url, ctype, veri = getir(kok)
            return son_url, coz(veri, ctype)
        except Hata as e:
            son_hata = e
    raise Hata(f"site açılmadı ({son_hata})")


def kesfet(site, simdi):
    """Sitenin en iyi beslemesini bulur: (url, tur, ogeler) ya da Hata."""
    taban_url, ana_html = ana_sayfa(site)
    p = urllib.parse.urlsplit(taban_url)
    koken = f"{p.scheme}://{p.netloc}"
    adaylar = _html_beslemeleri(ana_html, taban_url)
    try:
        _, ct, rb = getir(koken + "/robots.txt", zaman_asimi=8)
        for sm in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", coz(rb, ct)):
            if re.search(r"news|haber", sm, re.I):
                adaylar.append(sm)
    except Hata:
        pass
    adaylar += [koken + y for y in YAYGIN_YOLLAR]

    goruldu, en_iyi, istek = set(), None, 0
    while adaylar and istek < MAKS_KESIF_ISTEK:
        aday = adaylar.pop(0)
        if aday in goruldu or not aday.startswith("http"):
            continue
        goruldu.add(aday)
        istek += 1
        try:
            tur, ogeler, son_url, html_metni = besleme_dene(aday, simdi)
        except Hata:
            continue
        if html_metni:  # /rss gibi bir sayfa besleme listesi olabilir
            adaylar = _html_beslemeleri(html_metni, son_url)[:6] + adaylar
            continue
        if tur not in ("besleme", "sitemap") or not ogeler:
            continue
        puan = (_taze_sayisi(ogeler, simdi), len(ogeler))
        if en_iyi is None or puan > en_iyi[0]:
            en_iyi = (puan, aday, tur, ogeler)
        if puan[0] >= 5:
            break
    if en_iyi is not None:
        return en_iyi[1], en_iyi[2], en_iyi[3]
    # Besleme yok: haberleri ana sayfadaki bağlantılardan oku
    sayfa = html_haberleri(ana_html, taban_url)
    if len(sayfa) >= HTML_EN_AZ:
        return taban_url, "html", sayfa
    raise Hata(f"besleme bulunamadı, ana sayfada da haber bağlantısı yok ({len(sayfa)})")


# ----------------------------------------------------------------- kaynaklar

def gnews_url(sorgu):
    q = urllib.parse.quote_plus(f"{sorgu} when:1d")
    return f"https://news.google.com/rss/search?q={q}&hl=tr&gl=TR&ceid=TR:tr"


def kaynaklari_oku(yol):
    k = json.loads(Path(yol).read_text(encoding="utf-8"))
    liste = []
    for s in k.get("siteler", []):
        if not s.get("kapali"):
            site = re.sub(r"^https?://", "", s["site"].strip()).strip("/")   # adres çubuğundan yapıştırılmış olabilir
            liste.append({"sid": "s:" + s.get("kimlik", site), "ad": s["ad"], "tur": s.get("tur", "yerel"),
                          "tip": "site", "site": site, "rss": s.get("rss"),
                          "liste": s.get("liste"), "takip": s.get("takip")})
    for s in k.get("ulusal", []):
        if not s.get("kapali"):
            liste.append({"sid": "u:" + s["site"], "ad": s["ad"], "tur": "ulusal", "tip": "google",
                          "sorgu": f"site:{s['site']} Adana", "adana": True})
    for a in k.get("aramalar", []):
        if not a.get("kapali"):
            liste.append({"sid": "a:" + a["sorgu"], "ad": a["ad"], "tur": a.get("tur", "genel"),
                          "tip": "google", "sorgu": a["sorgu"], "adana": True})
    for r in k.get("rss", []):
        if not r.get("kapali"):
            liste.append({"sid": "r:" + r["url"], "ad": r["ad"], "tur": r.get("tur", "yerel"),
                          "tip": "rss", "rss": r["url"]})
    return liste


def _kayitliyi_oku(url, tur, simdi):
    """Daha önce bulunmuş kaynağı okur: (tur, ogeler) ya da Hata."""
    if tur == "html":
        son_url, ctype, veri = getir(url)
        ogeler = html_haberleri(coz(veri, ctype), son_url)
        if len(ogeler) < HTML_EN_AZ:
            raise Hata("ana sayfada haber bağlantısı bulunamadı")
        return "html", ogeler
    t, ogeler, _, _ = besleme_dene(url, simdi)
    if t in ("besleme", "sitemap") and ogeler:
        return t, ogeler
    raise Hata("besleme boş ya da okunamadı")


def site_calistir(k, fd, simdi):
    """Doğrudan site/RSS kaynağı. fd: bu kaynağın durum kaydı (yerinde güncellenir)."""
    if k.get("takip"):
        return takipli_calistir(k, fd, simdi)
    simdi_s = simdi.timestamp()
    zorunlu = k.get("rss")
    ogeler = None
    if fd.get("ks") != KESIF_SURUMU:
        fd["ks"] = KESIF_SURUMU
        fd["kesif_at"] = 0
    kayitli = fd.get("url") if fd.get("tur") in ("besleme", "sitemap", "html") and fd.get("hata_say", 0) < 3 else None
    url = zorunlu or kayitli
    if url:
        try:
            tur, ogeler = _kayitliyi_oku(url, "besleme" if zorunlu else fd["tur"], simdi)
            fd.update(url=url, tur=tur, hata_say=0, hata="", kesif_hata="", son_ok=simdi_s, yontem=tur)
        except Hata as e:
            fd["hata_say"] = fd.get("hata_say", 0) + 1
            fd["hata"] = str(e)
            ogeler = None
            if zorunlu or fd["hata_say"] < 3:
                return None
    if k["tip"] != "site" or zorunlu:
        return ogeler

    if ogeler is not None:
        # Okundu. Ama 24 saattir hiç taze haber gelmiyorsa (yanlış ya da ölü besleme seçilmiş olabilir)
        # ya da haberler ana sayfadan okunuyorsa, arada bir daha iyi bir besleme ara.
        taze = _taze_sayisi(ogeler, simdi)
        if taze:
            fd["son_taze"] = simdi_s
        if fd["tur"] == "html":
            aralik = SAYFA_KESIF_SAAT
        elif not taze and simdi_s - fd.get("son_taze", 0) > PENCERE_SAAT * 3600:
            aralik = KESIF_ARALIK_SAAT
        else:
            return ogeler
        if simdi_s - fd.get("kesif_at", 0) < aralik * 3600:
            return ogeler
        fd["kesif_at"] = simdi_s
        try:
            url2, tur2, og2 = kesfet(k["site"], simdi)
        except Hata:
            return ogeler
        taze2 = _taze_sayisi(og2, simdi)
        if url2 != url and tur2 != "html" and (fd["tur"] == "html" or taze2 > taze):
            fd.update(url=url2, tur=tur2, yontem=tur2)
            if taze2:
                fd["son_taze"] = simdi_s
            return og2
        return ogeler

    if simdi_s - fd.get("kesif_at", 0) < KESIF_ARALIK_SAAT * 3600 and not fd.get("url"):
        return None  # yakın zamanda denendi, bulunamadı: Google yedeği devrede
    fd["kesif_at"] = simdi_s
    try:
        url, tur, ogeler = kesfet(k["site"], simdi)
        fd.update(url=url, tur=tur, hata_say=0, hata="", kesif_hata="", son_ok=simdi_s, yontem=tur)
        if _taze_sayisi(ogeler, simdi):
            fd["son_taze"] = simdi_s
        return ogeler
    except Hata as e:
        # Google yedeği bu hatayı silmesin: neden doğrudan okunamadığı kaynak listesinde görünsün
        fd.update(url=None, tur=None, hata=str(e), kesif_hata=str(e), yontem="google")
        return None


# ----------------------------------------------------------------- adres takibi
#
# Erişime kapatılınca yeni adrese taşınabilen kaynaklar için (kaynaklar.json'da "takip" olanlar, ör. soL Haber).
# Bu script yurt dışındaki bir GitHub sunucusunda çalışır, Türkiye'deki engeli göremez. Yeni adresi şuradan öğrenir:
#   - site eski adresinden yenisine yönlendiriyorsa oradan,
#   - resmi Telegram kanalı ve Bluesky hesabının son paylaşımlarındaki haber bağlantılarından.
# Bulunan adres ancak aynı yayın olduğu doğrulanınca kullanılır: boşa düşen adları başkaları kapabiliyor.
# Adres değişince eski haberlerin bağlantıları da yeni adrese çevrilir, okundu işaretleri korunur.

SOSYAL = ("t.me", "telegram.org", "telegram.me", "bsky.app", "x.com", "twitter.com", "facebook.com", "fb.com",
          "instagram.com", "threads.net", "threads.com", "youtube.com", "youtu.be", "whatsapp.com", "wa.me",
          "tiktok.com", "linkedin.com", "google.com", "spotify.com")
ROBOT_RX = re.compile(r"HTTP (401|403|429|503)")   # site ayakta ama bizi robot sanıp geri çeviriyor
LISTE_DISLA_RX = re.compile(r"/(category|categories|kategori|etiket|tag|tags|konu|author|authors|page|sayfa|"
                            r"arama|search|kullanici|uyelik|giris|kayit|login|rss|feed)(/|$)", re.I)


def _haber_baglantisi_mi(url):
    """Tarihli listedeki ya da paylaşımdaki bağlantı bir habere mi gidiyor?"""
    alan, yol = _alan(url), urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    if not alan or any(alan == s or alan.endswith("." + s) for s in SOSYAL):
        return False
    parcalar = [p for p in yol.split("/") if p]
    if len(parcalar) < 2 or DOSYA_RX.search(yol) or LISTE_DISLA_RX.search(yol):
        return False
    return bool(re.search(r"\d{4,}$", parcalar[-1])) or parcalar[-1].count("-") >= 2


def _telegram_baglantilari(kanal):
    """Kanalın herkese açık önizlemesinden [(zaman, bağlantı)]."""
    _, ctype, veri = getir(f"https://t.me/s/{kanal}")
    cikti = []
    for ileti in coz(veri, ctype).split("tgme_widget_message_wrap")[1:]:
        z = re.search(r"<time[^>]*\bdatetime=[\"']([^\"']+)", ileti)
        zaman = tarih_coz(z.group(1)) if z else None
        if zaman:
            cikti += [(zaman, html.unescape(u)) for u in re.findall(r"href=[\"'](https?://[^\"']+)", ileti)]
    return cikti


def _uriler(d):
    if isinstance(d, dict):
        for a, v in d.items():
            if a == "uri" and isinstance(v, str) and v.startswith("http"):
                yield v
            else:
                yield from _uriler(v)
    elif isinstance(d, list):
        for v in d:
            yield from _uriler(v)


def _bluesky_baglantilari(hesap):
    """Hesabın kendi gönderilerinden [(zaman, bağlantı)] (Bluesky'ın giriş istemeyen API'si)."""
    yol = "/xrpc/app.bsky.feed.getAuthorFeed?limit=30&filter=posts_no_replies&actor=" + urllib.parse.quote(hesap)
    try:
        _, ctype, veri = getir("https://public.api.bsky.app" + yol)
    except Hata:
        _, ctype, veri = getir("https://api.bsky.app" + yol)
    try:
        akis = json.loads(coz(veri, ctype)).get("feed") or []
    except (ValueError, AttributeError):
        raise Hata("yanıt okunamadı") from None
    cikti = []
    for g in akis:
        kayit = (g.get("post") or {}).get("record") or {}
        zaman = tarih_coz(kayit.get("createdAt"))
        if zaman and not g.get("reason"):   # reason: başkasının gönderisini yeniden paylaşmış
            cikti += [(zaman, u) for u in _uriler(kayit)]
    return cikti


KANALLAR = {"telegram": ("Telegram", _telegram_baglantilari), "bluesky": ("Bluesky", _bluesky_baglantilari)}


def paylasimlari_oku(takip, fd, simdi):
    """Resmi hesaplardaki haber bağlantıları, en yenisi önce: [(zaman, alan adı, kanal adı)]."""
    cikti, sorun, okunan = [], [], 0
    for anahtar, (ad, oku) in KANALLAR.items():
        if not takip.get(anahtar):
            continue
        try:
            bulunan = [(z, _alan(u), ad) for z, u in oku(takip[anahtar].strip("/ ").split("/")[-1].lstrip("@"))
                       if simdi - z < timedelta(days=PAYLASIM_GUN) and _haber_baglantisi_mi(u)]
            okunan += bool(bulunan)
            cikti += bulunan
            if not bulunan:
                sorun.append(f"{ad}: yeni paylaşım yok")
        except Hata as e:
            sorun.append(f"{ad}: {e}")
    fd["takip_hata"] = "" if okunan else "; ".join(sorun)   # en az bir kanal okunuyorsa sorun yok
    return sorted(cikti, key=lambda x: x[0], reverse=True)


def yayin_izi(son_url, sayfa, k):
    """Ana sayfa bu yayına ne kadar benziyor: (adı tutuyor mu, haber bağlantısı sayısı, bizde de olan haber sayısı)."""
    adlar = re.findall(r"<title[^>]*>(.*?)</title>", sayfa, re.S | re.I)[:1]
    for etiket in re.findall(r"<meta\b[^>]*>", sayfa, re.I):
        if "og:site_name" in etiket.lower():
            adlar += re.findall(r"content=[\"']([^\"']+)", etiket, re.I)
    ad_tutuyor = tr_kucuk(k["takip"].get("isim") or k["ad"]) in tr_kucuk(temiz_metin(" ".join(adlar)))
    baglar = {link_normal(h, son_url) for h in re.findall(r"href\s*=\s*[\"']([^\"'#]+)", sayfa, re.I)}
    yollar = {urllib.parse.urlsplit(b).path.rstrip("/") for b in baglar if b and _alan(b) == _alan(son_url)
              and _haber_baglantisi_mi(b)}
    return ad_tutuyor, len(yollar), len(yollar & k["bilinen"])


def ayni_yayin(alan, k, kanit):
    """alan gerçekten bu yayının adresi mi? Yönlendirmelerden sonraki kök adresi döndürür, değilse Hata.
    kanit: resmi hesapların bu adresi kaç kez paylaştığı."""
    try:
        son_url, sayfa = ana_sayfa(alan)
    except Hata as e:
        if ROBOT_RX.search(str(e)) and kanit >= 3:
            return f"https://{alan}"     # içine bakamıyoruz ama resmi hesap ısrarla bu adresi veriyor
        raise
    ad_tutuyor, haber, ortak = yayin_izi(son_url, sayfa, k)
    if ortak >= 3 or (ad_tutuyor and haber >= HTML_EN_AZ and (ortak or kanit >= 2 or len(k["bilinen"]) < 10)):
        p = urllib.parse.urlsplit(son_url)
        return f"{p.scheme}://{p.netloc.lower()}"
    raise Hata(f"{_alan(son_url)} başka bir site")


def _adrese_gec(fd, kok, simdi_s, nasil):
    onceki = fd.get("kok")
    if onceki:
        eski = [a for a in fd.get("eski", []) if a not in (_alan(kok), _alan(onceki))] + [_alan(onceki)]
        fd.update(eski=[a for a in eski if a != _alan(kok)][-10:], onceki=_alan(onceki), adres_t=int(simdi_s),
                  adres_nasil=nasil)
        print(f"  adres değişti: {_alan(onceki)} -> {_alan(kok)} ({nasil})", file=sys.stderr)
    fd.update(kok=kok, url=None, tur=None, hata_say=0, kesif_at=0, yabanci=False)
    fd.pop("kapali_t", None)


def adres_guncelle(k, fd, simdi):
    """Kaynağın şu anki adresini fd["kok"]'a, bıraktığı alan adlarını fd["eski"]'ye yazar."""
    simdi_s = simdi.timestamp()
    if fd.get("ayar") != k["site"]:      # ilk tur ya da kaynaklar.json'daki adres elle değiştirilmiş
        if _alan(fd.get("kok") or "") != _alan("//" + k["site"]):
            _adrese_gec(fd, f"https://{k['site']}", simdi_s, "elle değiştirildi")
        fd["ayar"] = k["site"]
    simdiki, birakilan = _alan(fd["kok"]), set(fd.get("eski", []))
    adaylar, acik, yabanci = [], True, False   # adaylar: [(alan adı, nasıl bulundu)]
    try:
        son_url, sayfa = ana_sayfa(simdiki)
        if _alan(son_url) != simdiki:
            adaylar.append((_alan(son_url), "site yönlendirdi"))
        ad_tutuyor, _, ortak = yayin_izi(son_url, sayfa, k)
        if k["bilinen"] and not ad_tutuyor and not ortak:
            acik, yabanci = False, True  # alan adı artık başkasının elinde
        elif not adaylar:
            for etiket in re.findall(r"<link\b[^>]*>", sayfa, re.I):
                m = re.search(r"href=[\"'](https?://[^\"']+)", etiket, re.I)
                if m and re.search(r"rel=[\"']?canonical", etiket, re.I) and _alan(m.group(1)) != simdiki:
                    adaylar.append((_alan(m.group(1)), "site bildirdi"))
    except Hata as e:
        acik = bool(ROBOT_RX.search(str(e)))
    fd["yabanci"] = yabanci
    if acik:
        fd.pop("kapali_t", None)
    else:
        fd.setdefault("kapali_t", int(simdi_s))
    uzun_kapali = not acik and simdi_s - fd["kapali_t"] >= ADRES_DONUS_SAAT * 3600

    # Resmi hesaplar: son adres değişikliğinden sonraki paylaşımlar hangi adrese bağlanıyor?
    paylasim = [x for x in paylasimlari_oku(k["takip"], fd, simdi) if x[0].timestamp() > fd.get("adres_t", 0)]
    kanit = {}
    for _, alan, _ in paylasim:
        kanit[alan] = kanit.get(alan, 0) + 1
    for _, alan, kanal in paylasim:
        if alan == simdiki:
            break                        # en yeni paylaşımlar zaten bu adresi kullanıyor
        adaylar.append((alan, f"{kanal}'dan bulundu"))
    if not acik:
        adaylar += [(a, "eski adresten bulundu") for a in [*reversed(fd.get("eski", [])), *k["takip"].get("eski", [])]]

    denenen = set()
    for alan, nasil in adaylar:
        if alan in denenen or len(denenen) >= 5:
            continue
        denenen.add(alan)
        try:
            kok = ayni_yayin(alan, k, kanit.get(alan, 0))
        except Hata as e:
            print(f"  {k['ad']}: {alan} kullanılmadı ({e})", file=sys.stderr)
            continue
        yeni = _alan(kok)
        if yeni == simdiki:
            break
        # Bırakılmış adres bizim sunucudan açılsa da Türkiye'de kapalı olabilir. Ona ancak site kendisi
        # yönlendirirse, resmi hesaplar yeniden onu paylaşmaya başlarsa ya da şimdiki uzun süredir kapalıysa dön.
        if yeni in birakilan and nasil != "site yönlendirdi" and kanit.get(alan, 0) < 3 and not uzun_kapali:
            continue
        _adrese_gec(fd, kok, simdi_s, nasil)
        break


def adres_cevir(link, k):
    """Takipli kaynağın eski adresli bağlantısını şu anki adresine çevirir."""
    if k.get("kok") and _alan(link) in k["eski_adlar"]:
        p, y = urllib.parse.urlsplit(link), urllib.parse.urlsplit(k["kok"])
        return urllib.parse.urlunsplit((y.scheme, y.netloc, p.path, p.query, ""))
    return link


def oge_kimligi(link, k):
    """Haberin kalıcı kimliği. Takipli kaynakta alan adından bağımsızdır: adres değişince haber "yeni" sayılmaz."""
    if k.get("kok") and _alan(link) in k["eski_adlar"] | {_alan(k["kok"])}:
        p = urllib.parse.urlsplit(link)
        return kimlik(urllib.parse.urlunsplit(("https", k["sid"].replace(":", "-"), p.path, p.query, "")))
    return kimlik(link)


LISTE_TARIH_RX = re.compile(
    r"\b\d{1,2}\s+(?:Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık)\s+20\d\d\s*,?\s*\d{1,2}:\d\d"
    r"|\b\d{1,2}[./]\d{1,2}[./]20\d\d\s*,?\s*\d{1,2}:\d\d", re.I)


def tarihli_liste(metin, taban):
    """"Tüm haberler" gibi bir sayfadan, yanında tarihi yazan haberler. Tarihi bulunamayan bağlantı atlanır."""
    ogeler, goruldu = [], set()
    metin = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", metin, flags=re.S | re.I)
    baglar = [m for m in re.finditer(r"<a\b([^>]*)>(.*?)</a\s*>", metin, re.S | re.I)]
    for i, m in enumerate(baglar):
        hm = re.search(r"href\s*=\s*[\"']([^\"'#]+)", m.group(1), re.I)
        url = link_normal(hm.group(1), taban) if hm else ""
        if not url or not _ayni_site(url, taban) or not _haber_baglantisi_mi(url) or url in goruldu:
            continue
        # Bağlantının içindeki metin parçaları. soL'da her şey bağlantının içinde: "Başlık", "İmza - 23 Aralık 2026, 10:28"
        parcalar = [p for p in (temiz_metin(x) for x in re.split(r"<[^>]+>", m.group(2))) if re.search(r"\w", p)]
        n = next((j for j, p in enumerate(parcalar) if LISTE_TARIH_RX.search(p)), None)
        if n is not None:
            tarih = LISTE_TARIH_RX.search(parcalar[n]).group(0)
            imza = parcalar[n].split(tarih)[0].strip(" -–|,")
            baslik = parcalar[:n]
            if not baslik:               # hepsi tek parça
                baslik = [imza]
            elif not imza and len(baslik) > 1 and len(baslik[-1]) < 40:
                baslik.pop()             # imza ayrı bir parça
        else:                            # tarih bağlantının hemen arkasında olabilir
            son = baglar[i + 1].start() if i + 1 < len(baglar) else m.end() + 600
            t = LISTE_TARIH_RX.search(temiz_metin(metin[m.end():min(son, m.end() + 600)]))
            tarih, baslik = (t.group(0) if t else ""), parcalar
        baslik = re.sub(r"\s+(Haber Merkezi|Dış Haberler)$", "", " ".join(baslik))
        if not tarih or not baslik:
            continue
        goruldu.add(url)
        ogeler.append({"baslik": baslik, "link": url, "tarih": tarih, "ozet": ""})
    return ogeler


def liste_oku(kok, kalip, sinir, simdi):
    """Tarihli haber listesini (ör. /tum-haberler?page={n}) sinir zamanına kadar geriye doğru okur."""
    toplam, goruldu = [], set()
    for n in range(1, LISTE_EN_COK + 1):
        adres = kok + (kalip.split("?")[0] if n == 1 else kalip.replace("{n}", str(n)))
        try:
            son_url, ctype, veri = getir(adres)
        except Hata:
            break
        sayfa = [o for o in tarihli_liste(coz(veri, ctype), son_url) if o["link"] not in goruldu]
        goruldu.update(o["link"] for o in sayfa)
        toplam += sayfa
        zamanlar = [t.timestamp() for t in (tarih_coz(o["tarih"]) for o in sayfa) if t]
        if not zamanlar or min(zamanlar) <= sinir:
            break
    return toplam


def takipli_calistir(k, fd, simdi):
    """Adresi değişebilen kaynak: önce şu anki adresi bul, sonra oradan RSS'i ve gerekiyorsa haber listesini oku."""
    simdi_s = simdi.timestamp()
    try:
        adres_guncelle(k, fd, simdi)
    except Exception as e:   # adres takibi bozulsa da bilinen adresten okumaya devam et
        fd["takip_hata"] = f"beklenmedik: {e!s:.60}"
        print(f"  {k['ad']}: adres takibi çalışmadı ({e!s:.80})", file=sys.stderr)
    kok = fd.setdefault("kok", f"https://{k['site']}")
    k["kok"] = kok
    k["eski_adlar"] = {_alan("//" + a) for a in [k["site"], *fd.get("eski", []), *k["takip"].get("eski", [])]} - {_alan(kok)}
    if fd.get("yabanci"):
        fd["hata"] = fd["kesif_hata"] = f"{_alan(kok)} artık başka bir site, yeni adresi aranıyor"
        return None
    ogeler, rss_hata = [], ""
    if k.get("rss"):
        try:
            rss = urllib.parse.urljoin(kok + "/", k["rss"])
            tur, ogeler = _kayitliyi_oku(rss, "besleme", simdi)
            fd.update(url=rss, tur=tur, yontem=tur)
        except Hata as e:
            rss_hata = f"RSS: {e}"
    if k.get("liste"):
        # RSS yalnızca son 10 haberi veriyor. İlk turda ya da GitHub turları geciktiğinde arada kalan
        # haberleri, tarihli listeden son bilinen habere kadar tamamla.
        sinir = max(fd.get("son_haber") or 0, simdi_s - PENCERE_SAAT * 3600)
        zamanlar = [t.timestamp() for t in (tarih_duzelt(tarih_coz(o["tarih"]), simdi) for o in ogeler) if t]
        if not zamanlar or min(zamanlar) > sinir:
            var = {urllib.parse.urlsplit(link_normal(o["link"], kok)).path for o in ogeler}
            eklenen = [o for o in liste_oku(kok, k["liste"], sinir, simdi)
                       if urllib.parse.urlsplit(o["link"]).path not in var]
            if eklenen and not ogeler:
                fd.update(url=kok + k["liste"].split("?")[0], tur="liste", yontem="liste")
            ogeler = ogeler + eklenen
    if ogeler:
        fd.update(hata_say=0, hata="", kesif_hata="", son_ok=simdi_s)
        return ogeler
    # RSS de liste de okunamadı: diğer siteler gibi besleme ara; o da olmazsa Google yedeği devreye girer
    ogeler = site_calistir(dict(k, site=_alan(kok), rss=None, takip=None), fd, simdi)
    if not ogeler:
        fd["kesif_hata"] = (f"{_alan(kok)} açılmıyor, yeni adresi aranıyor" if fd.get("kapali_t")
                            else fd.get("kesif_hata") or rss_hata)
    return ogeler


def google_calistir(sorgu):
    _, ctype, veri = getir(gnews_url(sorgu))
    tur, ogeler = ayristir(coz(veri, ctype))
    if tur != "besleme":
        raise Hata("Google yanıtı okunamadı")
    return ogeler


# ----------------------------------------------------------------- birleştirme

DURAK = set("""ve ile de da bir bu şu o için gibi daha en çok son dakika adana adanada adana'da
haber haberi haberleri video foto galeri ne mi mı mu mü ki ya veya olan oldu etti yeni""".split())
YER = {w[:6] for w in """seyhan yüreğir çukurova sarıçam ceyhan kozan imamoğlu karataş yumurtalık
pozantı karaisalı aladağ feke saimbeyli tufanbeyli mersin hatay osmaniye tarsus""".split()}


def belirtecler(baslik):
    k = tr_kucuk(baslik)
    k = re.sub(r"[^\w ]+", " ", k)
    return {w[:6] for w in k.split() if len(w) > 1 and w not in DURAK}


def baslik_anahtar(baslik):
    return re.sub(r"[^\w]+", "", tr_kucuk(baslik))


def kumele(ogeler):
    """Aynı haberin farklı sitelerdeki kopyalarını birleştirir (birlik-bul)."""
    n = len(ogeler)
    ebeveyn = list(range(n))

    def bul(i):
        while ebeveyn[i] != i:
            ebeveyn[i] = ebeveyn[ebeveyn[i]]
            i = ebeveyn[i]
        return i

    def birles(i, j):
        ri, rj = bul(i), bul(j)
        if ri != rj:
            ebeveyn[rj] = ri

    tam = {}
    for i, o in enumerate(ogeler):
        a = baslik_anahtar(o["t"])
        if len(a) >= 12:
            if a in tam:
                birles(tam[a], i)
            else:
                tam[a] = i

    kumeler_b = [belirtecler(o["t"]) for o in ogeler]
    dizin = {}
    for i, b in enumerate(kumeler_b):
        for w in b:
            dizin.setdefault(w, []).append(i)
    for i, b in enumerate(kumeler_b):
        if len(b) < 3:
            continue
        sayac = {}
        for w in b:
            liste = dizin[w]
            if len(liste) > 400:   # çok yaygın kelime, ayırt edici değil
                continue
            for j in liste:
                if j > i:
                    sayac[j] = sayac.get(j, 0) + 1
        for j, ortak in sayac.items():
            if ortak < 2:
                continue
            bj = kumeler_b[j]
            if len(bj) < 3:
                continue
            yi, yj = b & YER, bj & YER
            if yi and yj and not (yi & yj):
                continue  # farklı ilçelerdeki benzer olaylar (ör. iki ayrı kaza)
            if ortak / len(b | bj) >= 0.6:
                birles(i, j)
    gruplar = {}
    for i in range(n):
        gruplar.setdefault(bul(i), []).append(ogeler[i])
    return list(gruplar.values())


# ----------------------------------------------------------------- ana akış

def calistir(kaynak_yolu, durum_yolu, cikti_dizini, simdi=None, google_bekle=True):
    simdi = simdi or datetime.now(timezone.utc)
    simdi_s = simdi.timestamp()
    kaynaklar = kaynaklari_oku(kaynak_yolu)
    try:
        durum = json.loads(Path(durum_yolu).read_text(encoding="utf-8"))
        if not isinstance(durum, dict):
            durum = {}
    except (OSError, ValueError):
        durum = {}
    durum_og = durum.setdefault("ogeler", {})
    durum_k = durum.setdefault("kaynaklar", {})
    for k in kaynaklar:
        durum_k.setdefault(k["sid"], {})

    gelen = {}  # sid -> ham öğe listesi

    # 1) Doğrudan siteler, paralel
    dogrudan = [k for k in kaynaklar if k["tip"] in ("site", "rss")]
    for k in dogrudan:
        if k.get("takip"):   # adres değişirse yeni sitenin aynı yayın olduğunu bu haberlerden anlarız
            k["bilinen"] = {urllib.parse.urlsplit(v["u"]).path.rstrip("/") for v in durum_og.values()
                            if v["k"] == k["sid"] and "news.google.com" not in v["u"]}
    with ThreadPoolExecutor(max_workers=12) as havuz:
        isler = {k["sid"]: havuz.submit(site_calistir, k, durum_k[k["sid"]], simdi) for k in dogrudan}
        for sid, is_ in isler.items():
            try:
                sonuc = is_.result()
            except Exception as e:  # beklenmedik hata tek kaynağı düşürmesin
                durum_k[sid]["hata"] = f"beklenmedik: {e!s:.60}"
                sonuc = None
            if sonuc:
                gelen[sid] = sonuc

    # 2) Google Haberler: ulusal + aramalar + beslemesi bulunamayan siteler
    google_isleri = []
    for k in kaynaklar:
        if k["tip"] == "google":
            google_isleri.append((k, k["sorgu"]))
        elif k["tip"] == "site" and k["sid"] not in gelen:
            google_isleri.append((k, f"site:{_alan(k['kok']) if k.get('kok') else k['site']}"))
    google_durdu, istek_yapildi = False, False
    for k, sorgu in google_isleri:
        fd = durum_k[k["sid"]]
        if google_durdu:
            fd["hata"] = "Google bu tur atlandı (hız sınırı)"
            continue
        if simdi_s - fd.get("g_son", 0) < GOOGLE_ARALIK_DK * 60:
            continue  # yakın zamanda soruldu; önceki sonuçlar durumda duruyor
        if google_bekle and istek_yapildi:
            time.sleep(random.uniform(1.0, 2.2))
        istek_yapildi = True
        try:
            ogeler = google_calistir(sorgu)
            fd.update(g_son=simdi_s, son_ok=simdi_s, hata="", yontem="google",
                      g_sorgu=sorgu)
            if k["tip"] == "google":
                fd["url"] = gnews_url(sorgu)
            gelen[k["sid"]] = ogeler
        except Exception as e:  # tek sorgunun hatası turu bozmasın
            fd["hata"] = f"Google: {e!s:.70}"
            if "429" in str(e) or "503" in str(e):
                google_durdu = True

    # 3) Durum dosyasına işle
    for k in kaynaklar:
        sid = k["sid"]
        ham = gelen.get(sid)
        if not ham:
            continue
        fd = durum_k[sid]
        # Ana sayfadan ilk kez okunan sitenin mevcut haberleri tarihsizdir; hepsi "yeni" görünüp
        # listeyi doldurmasın diye o tur eski sayılır (Google'dan daha önce veri gelmiş olsa bile).
        sayfadan = fd.get("yontem") == "html"
        ilk_kez = not fd.get("once_ok") or (sayfadan and not fd.get("html_ok"))
        fd["once_ok"] = True
        if sayfadan:
            fd["html_ok"] = True
        tarihler = [tarih_duzelt(tarih_coz(o.get("tarih")), simdi) for o in ham]
        en_yeni = max((d for d in tarihler if d), default=None)
        if en_yeni:
            fd["son_haber"] = int(en_yeni.timestamp())
        taban = fd.get("url") or k.get("kok") or (f"https://{k['site']}/" if k.get("site") else "")
        for o in ham:
            try:
                oge_isle(o, k, taban, ilk_kez, durum_og, simdi, simdi_s)
            except Exception as e:  # bozuk tek bir öğe kaynağın geri kalanını düşürmesin
                print(f"  atlandı ({k['ad']}): {e!s:.80}", file=sys.stderr)

    # Adresi değişen kaynağın önceki haberleri de artık açılan adrese gitsin
    takipli = {k["sid"]: k for k in kaynaklar if k.get("kok")}
    for v in durum_og.values():
        if v["k"] in takipli:
            v["u"] = adres_cevir(v["u"], takipli[v["k"]])

    # 4) Eskileri at
    sinir = simdi_s - SAKLA_SAAT * 3600
    # Tarihsiz öğeler (ana sayfa bağlantıları) sayfada durdukça silinmez; yoksa 3 gün sonra
    # aynı bağlantı yeniden "yeni haber" gibi görünürdü.
    for oid in [i for i, v in durum_og.items() if max(v.get("z") or v.get("g", 0), v.get("s", 0)) < sinir]:
        del durum_og[oid]
    gecerli = {k["sid"] for k in kaynaklar}
    durum["kaynaklar"] = durum_k = {sid: v for sid, v in durum_k.items() if sid in gecerli}

    return _cikti_yaz(kaynaklar, durum, durum_og, durum_k, cikti_dizini, simdi_s)


def oge_isle(o, k, taban, ilk_kez, durum_og, simdi, simdi_s):
    """Tek bir ham öğeyi temizleyip durum sözlüğüne ekler ya da günceller."""
    baslik = temiz_metin(o.get("baslik"))
    link = link_normal(o.get("link"), taban)
    if not baslik or not link or len(baslik) < 8:
        return
    gk = temiz_metin(o.get("gkaynak", ""))
    if gk and baslik.endswith(" - " + gk):
        baslik = baslik[: -len(gk) - 3].strip()
    oid = oge_kimligi(link, k)
    link = adres_cevir(link, k)
    dt = tarih_duzelt(tarih_coz(o.get("tarih")), simdi)
    kayit = durum_og.get(oid)
    if kayit is None:
        # tarihsiz öğeler ilk turda "eski" sayılır ki ilk açılışta yığılmasın
        gorulme = simdi_s - (PENCERE_SAAT + 1) * 3600 if (ilk_kez and dt is None) else simdi_s
        ozet = "" if k["tip"] == "google" else temiz_metin(IMZA_RX.sub("", temiz_metin(o.get("ozet"))), 220)
        if ozet and tr_kucuk(ozet).startswith(tr_kucuk(baslik)[:40]):
            ozet = ""
        durum_og[oid] = {
            "t": baslik[:300], "u": link, "k": k["sid"], "z": dt.timestamp() if dt else None,
            "g": int(gorulme), "d": ozet, "gk": gk[:60],
        }
        if dt is None:
            durum_og[oid]["s"] = int(simdi_s)
    else:
        if kayit.get("z") is None and dt:
            kayit["z"] = dt.timestamp()
        if kayit.get("z") is None:
            kayit["s"] = int(simdi_s)  # son görülme: tarihsiz öğe hâlâ yayında
        kayit["t"] = baslik[:300]


def _cikti_yaz(kaynaklar, durum, durum_og, durum_k, cikti_dizini, simdi_s):
    # 5) Pencere + kümeleme
    kaynak_bilgi = {k["sid"]: k for k in kaynaklar}
    pencere = simdi_s - PENCERE_SAAT * 3600
    secili = []
    for oid, v in durum_og.items():
        k = kaynak_bilgi.get(v["k"])
        if not k:
            continue
        z = v.get("z") or v.get("g")
        if z is None or z < pencere:
            continue
        metin = v["t"] + " " + v.get("d", "")
        kaynak_adi = k["ad"]
        if k["tip"] == "google" and v.get("gk"):
            kaynak_adi = v["gk"] if k["tur"] != "ulusal" else k["ad"]
        secili.append({
            "i": oid, "t": v["t"], "u": v["u"], "s": kaynak_adi, "k": v["k"], "z": int(z),
            "d": v.get("d", ""), "y": k["tur"], "dogrudan": "news.google.com" not in v["u"],
            "a": bool(k.get("adana") or k["tur"] in ("ilce",) or ADANA_RX.search(tr_kucuk(metin))),
            "g": etiketle(metin),
        })
    secili.sort(key=lambda x: x["z"])
    kumeler = kumele(secili)
    cikis = []
    for grup in kumeler:
        grup.sort(key=lambda x: (not x["dogrudan"], x["z"]))
        bas = grup[0]
        ilk_z = min(x["z"] for x in grup)
        etiket = sorted({e for x in grup for e in x["g"]})
        if any(x["y"] == "kesinti" for x in grup) and "kesinti" not in etiket:
            etiket.append("kesinti")
        if any(x["y"] == "spor" for x in grup) and "spor" not in etiket:
            etiket.append("spor")
        diger, gorulen = [], {bas["s"]}
        for x in sorted(grup[1:], key=lambda x: x["z"]):
            if x["s"] in gorulen:
                continue
            gorulen.add(x["s"])
            diger.append([x["s"], x["u"], x["z"]])
        cikis.append({
            "i": bas["i"], "t": bas["t"], "u": bas["u"], "s": bas["s"], "k": bas["k"],
            "z": ilk_z, "d": next((x["d"] for x in grup if x["d"]), ""), "y": bas["y"],
            "a": 1 if any(x["a"] for x in grup) else 0, "g": etiket,
            "m": diger[:12], "x": [x["i"] for x in grup][:30],
            "kk": sorted({x["k"] for x in grup}),
        })
    cikis.sort(key=lambda x: -x["z"])

    # 6) Kaynak raporu
    sayim = {}
    for v in secili:
        sayim[v["k"]] = sayim.get(v["k"], 0) + 1
    rapor = []
    for k in kaynaklar:
        fd = durum_k[k["sid"]]
        hata = fd.get("hata", "")
        if not hata and k["tip"] == "site" and fd.get("yontem") == "google" and fd.get("kesif_hata"):
            hata = "siteden okunamadı: " + fd["kesif_hata"]
        rapor.append({
            "k": k["sid"], "s": k["ad"], "y": k["tur"],
            "m": fd.get("yontem") or ("google" if k["tip"] == "google" else "?"),
            "ok": int(fd["son_ok"]) if fd.get("son_ok") else None,
            "e": hata[:110], "n": sayim.get(k["sid"], 0),
            "f": fd.get("url") or "",
            "sh": fd.get("son_haber"),  # kaynaktaki en yeni haberin zamanı (tarihliyse)
        })
        if k.get("kok"):   # adresi takip edilen kaynak: şu anki adres, varsa önceki adres ve nasıl bulunduğu
            rapor[-1]["adr"] = {"a": _alan(k["kok"]), "e": fd.get("onceki", ""), "t": fd.get("adres_t"),
                                "n": fd.get("adres_nasil", ""), "h": fd.get("takip_hata", "")[:110]}

    cikti = Path(cikti_dizini)
    cikti.mkdir(parents=True, exist_ok=True)
    haber = {"guncel": int(simdi_s), "pencere": PENCERE_SAAT, "adet": len(cikis),
             "ham": len(secili), "haberler": cikis, "kaynaklar": rapor}
    (cikti / "news.json").write_text(json.dumps(haber, ensure_ascii=False, separators=(",", ":")),
                                     encoding="utf-8")
    durum["guncel"] = int(simdi_s)
    (cikti / "state.json").write_text(json.dumps(durum, ensure_ascii=False, separators=(",", ":")),
                                      encoding="utf-8")
    opml_yaz(cikti / "feeds.opml", kaynaklar, durum_k)
    return haber


def opml_yaz(yol, kaynaklar, durum_k):
    def e(s):
        return html.escape(s or "", quote=True)
    satirlar = []
    for k in kaynaklar:
        fd = durum_k.get(k["sid"], {})
        url = fd.get("url") if fd.get("tur") in ("besleme", "sitemap") else None
        if k["tip"] == "google":
            url = gnews_url(k["sorgu"])
        elif not url and k.get("site"):
            url = gnews_url(f"site:{k['site']}")
        if url:
            satirlar.append(f'    <outline type="rss" text="{e(k["ad"])}" title="{e(k["ad"])}" xmlUrl="{e(url)}"/>')
    yol.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<opml version="2.0">\n'
                   '  <head><title>Adana haber kaynakları</title></head>\n  <body>\n'
                   + "\n".join(satirlar) + "\n  </body>\n</opml>\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Adana haber toplayıcı")
    ap.add_argument("--kaynaklar", default="kaynaklar.json")
    ap.add_argument("--durum", default="state.json")
    ap.add_argument("--cikti", default="site")
    a = ap.parse_args()
    t0 = time.time()
    haber = calistir(a.kaynaklar, a.durum, a.cikti)
    ok = sum(1 for r in haber["kaynaklar"] if r["n"])
    print(f"{haber['adet']} haber ({haber['ham']} ham), {ok}/{len(haber['kaynaklar'])} kaynaktan, "
          f"{time.time() - t0:.0f} sn")
    for r in sorted(haber["kaynaklar"], key=lambda r: (-r["n"], r["s"])):
        print(f"  {r['n']:4d}  {r['m']:8s} {r['s'][:28]:28s} {r['e']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
