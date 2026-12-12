"""Magis disindaki kaynaklar: Codomo (eski Holland2Stay), Plaza ve Vestide.

bot.py bu dosyadaki other_listings() fonksiyonunu cagirir. Her kaynak
{url: item} dondurur; item["message"] Telegram'a gidecek hazir metindir.

- Codomo: codomo.eu/homes/nl/en?city=<sehir>&concept=students, yani sitede
  Netherlands + City + Concepts "Codomo Students" filtresinin aynisi
  (sunucuda render edilen HTML, sayfa basi 25 ilan).
- Plaza: plaza.newnewnew.space'in herkese acik ilan listesi (JSON).
  CITY sehrindeki tum konutlar alinir (davetle acilan "extra aanbod" haric).
- Vestide: rooms.vestide.nl/en/find-room/ (sunucuda render edilen HTML).
  Vestide sadece Eindhoven'da; tum ilanlar alinir.

CITY bos ("") verilirse sehir filtresi uygulanmaz.
"""

import json
import math
import re
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser

try:  # Cloudflare'e normal tarayici gibi gorunmek icin (workflow kurar)
    from curl_cffi import requests as creq
except ImportError:  # yoksa standart kutuphaneyle dener
    creq = None

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def http(url, data=None, headers=None):
    """GET (data=None) ya da POST. (metin, son_url) dondurur."""
    headers = dict(headers or {})
    headers.setdefault("Accept-Language", "en-US,en;q=0.9")
    if creq is not None:
        kw = dict(headers=headers, impersonate="chrome", timeout=30)
        r = creq.post(url, data=data, **kw) if data is not None else creq.get(url, **kw)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return r.text, str(r.url)
    headers.setdefault("User-Agent", UA)
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace"), r.geturl()


def euro(value):
    """1522 -> '€1.522', 867.75 -> '€867,75'"""
    if value is None:
        return "?"
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return "€" + (s[:-3] if s.endswith(",00") else s)


def to_number(s):
    """'1,522' / '1.522' / '867.75' -> float"""
    s = (s or "").strip().rstrip(".,")
    m = re.match(r"^(.*?)[.,](\d{1,2})$", s)
    if m:
        return float(re.sub(r"\D", "", m.group(1)) + "." + m.group(2))
    digits = re.sub(r"\D", "", s)
    return float(digits) if digits else None


# ── Codomo ──────────────────────────────────────────────────────────────

CODOMO = "https://codomo.eu"
CODOMO_LIST = CODOMO + "/homes/nl/en"
CODOMO_CONCEPT = "students"  # sitede "Concepts: Codomo Students"
UNIT_HREF = re.compile(
    r"^/homes/[a-z]{2}/[a-z]{2}/([a-z0-9-]+)/([a-z0-9-]+)/([a-z0-9-]+)/?$")
SKIP_TEXT = {"script", "style", "svg", "template", "noscript"}
MARK = "\x00P:"  # Suspense yer tutucusu isareti


class CodomoParser(HTMLParser):
    """<article> kartlarini toplar. Next.js icerigi parca parca gonderiyor:
    kartlar (ya da kartin bir kismi) sayfa sonundaki <div hidden id="S:N">
    bloklarinda, yerleri <template id="P:N"> ile isaretli. Kartlari bu
    bloklarin icinde de ariyor, eksik parcalari sonradan birlestiriyoruz."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []       # {"href", "title", "tokens"}
        self.segments = {}    # "N" -> tokens
        self.pages = {1}
        self._card = None
        self._card_depth = 0
        self._in_h3 = 0
        self._seg = None
        self._seg_depth = 0
        self._skip = 0

    def _sink(self):
        # Kart aciksa metin karta gider (kart gizli bir parcanin icinde olsa bile)
        if self._card is not None:
            return self._card["tokens"]
        if self._seg is not None:
            return self.segments[self._seg]
        return None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            m = re.search(r"[?&]page=(\d+)", a.get("href") or "")
            if m:
                self.pages.add(int(m.group(1)))
        if self._seg is None and tag == "div" and (a.get("id") or "").startswith("S:") \
                and "hidden" in a:
            self._seg = a["id"][2:]
            self._seg_depth = 1
            self.segments[self._seg] = []
            return
        if self._seg is not None and tag == "div":
            self._seg_depth += 1
        if tag == "article":
            # Aralik 2026'dan beri kartlarin hepsi <div hidden id="S:N"> icinde geliyor
            if self._card is None:
                self._card = {"href": "", "title": "", "tokens": []}
                self._card_depth = 1
                return
            self._card_depth += 1
        if tag == "template" and (a.get("id") or "").startswith("P:"):
            sink = self._sink()
            if sink is not None:
                sink.append(MARK + a["id"][2:])
        if tag in SKIP_TEXT:
            self._skip += 1
        if self._card is not None:
            if tag == "h3":
                self._in_h3 += 1
            if tag == "a" and not self._card["href"]:
                href = (a.get("href") or "").split("?")[0]
                if UNIT_HREF.match(href):
                    self._card["href"] = href

    def handle_endtag(self, tag):
        if tag in SKIP_TEXT and self._skip:
            self._skip -= 1
        if self._seg is not None and tag == "div":
            self._seg_depth -= 1
            if self._seg_depth == 0:
                self._seg = None
            return
        if self._card is not None:
            if tag == "h3" and self._in_h3:
                self._in_h3 -= 1
            if tag == "article":
                self._card_depth -= 1
                if self._card_depth == 0:
                    if self._card["href"]:
                        self.cards.append(self._card)
                    self._card = None

    def handle_data(self, data):
        if self._skip:
            return
        t = " ".join(data.split())
        if not t:
            return
        sink = self._sink()
        if sink is not None:
            sink.append(t)
        if self._card is not None and self._in_h3:
            self._card["title"] = (self._card["title"] + " " + t).strip()

    def expand(self, tokens, depth=0):
        out = []
        for t in tokens:
            if t.startswith(MARK):
                if depth < 8:
                    out.extend(self.expand(self.segments.get(t[len(MARK):], []), depth + 1))
            else:
                out.append(t)
        return out


def parse_codomo_page(page):
    p = CodomoParser()
    p.feed(page)
    plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    m = re.search(r"\b(\d+) residences?\b", plain)
    total = int(m.group(1)) if m else None
    cards = []
    for c in p.cards:
        city, building, slug = UNIT_HREF.match(c["href"]).groups()
        text = " ".join(p.expand(c["tokens"]))
        cards.append({"href": c["href"], "city": city, "building": building,
                      "slug": slug, "title": c["title"], "text": text})
    return cards, total, max(p.pages)


def codomo_card_message(card):
    text = card["text"]
    lines = [f"🏠 Codomo Students: {card['title'] or card['city']}"]
    if "student only" in text.lower():
        lines.append("Etiket: Student only")
    rent = re.search(r"€\s?([\d.,]+)\s*/\s*month", text)
    service = re.search(r"Excl\.?\s*€\s?([\d.,]+)", text)
    if rent:
        r = to_number(rent.group(1))
        s = to_number(service.group(1)) if service else None
        extra = f" + {euro(s)} servis = {euro(r + s)}" if s else ""
        lines.append(f"Kira: {euro(r)}{extra} /ay")
    size = re.search(r"([\d.,]+)\s*m\s*(?:²|2)(?!\d)", text)
    kind = re.search(r"\b(Studio|\d+ bedrooms?)\b", text)
    parts = [f"{size.group(1)} m²" if size else "", kind.group(1) if kind else ""]
    if any(parts):
        lines.append("Boyut: " + " · ".join(x for x in parts if x))
    date = re.search(r"\b([A-Z][a-z]{2,8} \d{1,2}, \d{4})\b", text)
    if date:
        lines.append(f"Giriş: {date.group(1)}")
    if "Book directly" in text:
        lines.append("Durum: Book directly (ilk gelen alır)")
    elif "Show interest" in text:
        n = re.search(r"(\d+) (?:people have|person has) shown interest", text)
        lines.append("Durum: Show interest (kura)" + (f", {n.group(1)} kişi ilgilendi" if n else ""))
    lines.append(CODOMO + card["href"])
    return "\n".join(lines)


def codomo_listings(city):
    """Sitedeki filtrenin aynisi: Netherlands + sehir + concept "Codomo Students".
    Filtre sunucuda uygulaniyor, genelde tek sayfa yetiyor."""
    city_slug = city.lower().replace(" ", "-") if city else ""
    round_key = str(int(time.time()))
    seen, last_page, total, page_no = {}, 1, None, 1
    while page_no <= min(last_page, 20):
        params = {"concept": CODOMO_CONCEPT, "sort": "newest", "r": round_key}
        if city_slug:
            params["city"] = city_slug
        if page_no > 1:
            params["page"] = page_no
            time.sleep(1)
        page, final_url = http(f"{CODOMO_LIST}?{urllib.parse.urlencode(params)}",
                               headers={"Accept": "text/html,application/xhtml+xml"})
        if urllib.parse.urlsplit(final_url).hostname != "codomo.eu":
            raise RuntimeError(f"site bakımda olabilir (yönlendirildi: {final_url})")
        cards, page_total, max_page = parse_codomo_page(page)
        if page_no == 1:
            if not cards and page_total != 0:
                title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
                title = " ".join(title.group(1).split())[:80] if title else "?"
                raise RuntimeError(f"ilan kartı yok; sayfa başlığı: {title}; "
                                   f"uzunluk: {len(page)}; curl_cffi: {'var' if creq else 'yok'}")
            total = page_total
            last_page = max(max_page, math.ceil((total or 0) / 25) or 1)
        new = [c for c in cards if c["slug"] not in seen]
        for c in new:
            seen[c["slug"]] = c
        if page_no > 1 and not new:
            break
        page_no += 1

    found = {}
    for c in seen.values():
        if city_slug and c["city"] != city_slug:
            continue  # guvenlik: filtre bir gun bozulursa baska sehir gelmesin
        found[CODOMO + c["href"]] = {"available": None, "message": codomo_card_message(c)}
    note = (f"Codomo: {len(found)} uygun ilan (filtrede "
            f"{total if total is not None else len(seen)} ilan)")
    return found, note


# ── Plaza ───────────────────────────────────────────────────────────────

PLAZA = "https://plaza.newnewnew.space"
PLAZA_LIST = PLAZA + "/portal/object/frontend/getallobjects/format/json"
PLAZA_DETAIL = PLAZA + "/en/availables-places/living-place/details/"
PLAZA_MODELS = {
    "reactiedatum": "Hızlı başvuran (bekleme listesi yok, hızlı ol)",
    "loting": "Kura",
    "inschrijfduur": "Kayıt süresine göre sıra",
}


def plaza_message(o, city_name):
    street = (o.get("street") or "").strip()
    nr = " ".join(str(x).strip() for x in (o.get("houseNumber"), o.get("houseNumberAddition")) if x)
    lines = [f"🏠 Plaza'da {city_name} ilanı", f"{street} {nr}".strip()]
    try:
        lines.append(f"Kira: {euro(float(o.get('totalRent')))} /ay (toplam)")
    except (TypeError, ValueError):
        pass
    kind = (o.get("dwellingType") or {}).get("localizedName") or ""
    area = o.get("areaDwelling")
    parts = [f"{area} m²" if area else "", kind]
    if any(parts):
        lines.append("Boyut: " + " · ".join(x for x in parts if x))
    if o.get("availableFromDate"):
        lines.append(f"Giriş: {o['availableFromDate']}")
    model = o.get("model") or {}
    if model.get("advertentieSluitenNaEersteReactie"):
        lines.append("Model: İlk başvuran direkt alır")
    else:
        code = (model.get("modelCategorie") or {}).get("code") or ""
        if code:
            lines.append("Model: " + PLAZA_MODELS.get(code, code))
    lines.append(PLAZA_DETAIL + (o.get("urlKey") or "").strip())
    return "\n".join(lines)


def plaza_listings(city):
    raw, _ = http(PLAZA_LIST, data=b"{}", headers={
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    })
    rows = json.loads(raw).get("result")
    if not isinstance(rows, list):
        raise RuntimeError("beklenmeyen cevap (result listesi yok)")
    found = {}
    for o in rows:
        if not isinstance(o, dict) or not o.get("urlKey"):
            continue
        if (o.get("dwellingType") or {}).get("categorie") != "woning":
            continue  # park yeri / depo
        if o.get("isExtraAanbod") or o.get("isGepubliceerd") is False:
            continue  # sadece davetlilere acik ya da yayinda degil
        city_name = ((o.get("city") or {}).get("name") or "").strip()
        if city and city_name.lower() != city.lower():
            continue
        url = PLAZA_DETAIL + o["urlKey"].strip()
        found[url] = {"available": None, "message": plaza_message(o, city_name)}
    return found, f"Plaza: {len(found)} uygun ilan (sitede toplam {len(rows)} kayıt)"


# ── Vestide ─────────────────────────────────────────────────────────────

VESTIDE = "https://rooms.vestide.nl"
VESTIDE_LIST = VESTIDE + "/en/find-room/"
VESTIDE_FIELDS = {"house-thumb-title": "title", "house-thumb-meta-price": "price",
                  "house-thumb-meta-surface": "surface", "house-thumb-content": "content"}


class VestideParser(HTMLParser):
    """<article class="house-thumb"> kartlarini toplar. Ilan linki
    /en/find-room/detail-accommodation/?detailId=N seklinde."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self._card = None
        self._stack = []   # (tag, alan) - kart icindeki acik elemanlar
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag in ("script", "style", "svg"):
            self._skip += 1
        if self._card is None:
            if tag == "article" and "house-thumb" in cls.split():
                self._card = {"href": "", "title": "", "price": "", "surface": "",
                              "address": "", "text": []}
                self._stack = [("article", None)]
            return
        if tag in ("br", "img", "input", "hr", "meta", "link", "source"):
            return
        field = next((v for k, v in VESTIDE_FIELDS.items() if k in cls.split()), None)
        if tag == "p" and any(f == "content" for _, f in self._stack) and not self._card["address"]:
            field = "address"
        self._stack.append((tag, field))
        if tag == "a" and "detailId=" in (a.get("href") or "") and not self._card["href"]:
            self._card["href"] = a["href"]

    def handle_endtag(self, tag):
        if tag in ("script", "style", "svg") and self._skip:
            self._skip -= 1
        if self._card is None:
            return
        while self._stack:
            t, _ = self._stack.pop()
            if t == tag:
                break
        if not self._stack:
            if self._card["href"]:
                self.cards.append(self._card)
            self._card = None

    def handle_data(self, data):
        if self._card is None or self._skip:
            return
        t = " ".join(data.split())
        if not t:
            return
        self._card["text"].append(t)
        for _, field in self._stack:
            if field in ("title", "price", "surface", "address"):
                self._card[field] = (self._card[field] + " " + t).strip()


def vestide_listings(city):
    if city and city.lower() != "eindhoven":
        return {}, "Vestide: atlandı (sadece Eindhoven'da ilanı var)"
    page, _ = http(VESTIDE_LIST, headers={"Accept": "text/html,application/xhtml+xml"})
    if "vestide" not in page.lower():
        raise RuntimeError("beklenmeyen sayfa")
    p = VestideParser()
    p.feed(page)
    found = {}
    for c in p.cards:
        m = re.search(r"detailId=(\d+)", c["href"])
        # Sadece ilan numarasiyla kur: linkte degisen ek parametre olursa
        # ayni ilan her turda "yeni" sanilmasin
        url = (f"{VESTIDE}/en/find-room/detail-accommodation/?detailId={m.group(1)}"
               if m else urllib.parse.urljoin(VESTIDE_LIST, c["href"]))
        title = c["title"] or (c["text"][0] if c["text"] else "İlan")
        lines = ["🏠 Vestide'de yeni ilan", title]
        if c["address"] and c["address"] != title:
            lines.append(c["address"])
        if c["price"]:
            lines.append("Kira: " + re.sub(r"^[^€\d]*:\s*", "", c["price"]))
        if c["surface"]:
            surface = re.sub(r"^[^\d]*:\s*", "", c["surface"])
            lines.append("Boyut: " + re.sub(r"m\s*2\b", "m²", surface))
        lines.append("Not: en uzun kayıt süresi kazanır, ilan 3 gün açık kalır")
        lines.append(url)
        found[url] = {"available": None, "message": "\n".join(lines)}
    return found, f"Vestide: {len(found)} ilan"


# ── Hepsi ───────────────────────────────────────────────────────────────

SOURCES = [
    ("Codomo", CODOMO, codomo_listings),
    ("Plaza", PLAZA, plaza_listings),
    ("Vestide", VESTIDE, vestide_listings),
]


def other_listings(city):
    """(ilanlar, hata_veren_kaynak_onekleri, rapor_satirlari) dondurur.
    Bir kaynak hata verirse digerleri yine calisir."""
    found, failed, notes = {}, [], []
    for name, prefix, fn in SOURCES:
        try:
            items, note = fn(city)
            found.update(items)
            notes.append(note)
        except Exception as e:  # noqa: BLE001 - tek kaynak tum botu durdurmasin
            failed.append(prefix)
            notes.append(f"{name}: HATA {type(e).__name__}: {e}"[:300])
    return found, failed, notes