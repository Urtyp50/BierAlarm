"""Read beer offers from a PDF leaflet (BILLA, BILLA PLUS, INTERSPAR) without AI.

Each offer is a tile with a big price ('1380' or '13,80' = € 13,80, '14,-' = € 14):
- BILLA: price at the bottom left, name and package above it on the right,
  conditions ('6+6', 'BEI 12 DOSEN JE', '1 DOSE € 1.39') around it.
- INTERSPAR: name on the left, regular price ('28,-') and offer price ('14,-')
  in the same row to the right.
The text comes with page positions, so every beer name is given to the price
that sits below it or right of it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
import io
import re

from ..models import Deal, Promo, brand_in, looks_like_beer, page_url, parse_volume
from . import promos as text_promos

VERSION = "layout-7"  # bump when the reader changes, so cached leaflets are read again
PRICE_MIN_SIZE = 25.0  # font size of the big tile prices
TEXT_MAX_SIZE = 12.5
MAX_ABOVE = 190  # how far (pt) the name may sit above its price

_PRICE = re.compile(r"^(?:\d{2,4}|\d{1,3},(?:-|\d{2}))$")  # '1380', '13,80', '14,-'
PAIR_DX, PAIR_DY = 100, 25  # regular and offer price side by side (INTERSPAR)
_REGULAR = re.compile(r"(?:1\s*(?:DOSE|FL\.?|FLASCHE|STK\.?|PKG\.?|KISTE|TRÄGER)\s*€?|statt)\s*(\d+[.,]\d{2})", re.I)
MAX_NAME_CHARS = 60  # longer lines are descriptions or fine print, not product names
_DEAL_WORDS = re.compile(r"^(?:BEI|AB|JE|AKTION|STATT|NUR|MIT|VON)\b|%-AKTION", re.I)
_BADGE = re.compile(r"^[A-ZÄÖÜ ]{3,}$")  # 'KURZE ZEIT', 'NUR' ...
_PERCENT = re.compile(r"^-\s?\d{1,2}\s?%$")
_MULTI = re.compile(r"^\d{1,2}\s?\+\s?\d{1,2}$")
_FOOTNOTE = re.compile(r"(\d)\)$")
_FOOTNOTE_TEXT = re.compile(r"^(\d)\)\s*(.+)$")
# 'AM FR. 4.12. & SA. 5.12. WIRD'S NOCH ...': offers on this page only on these days
_DAYS = re.compile(r"(\d{1,2})\.\s?(\d{1,2})\.?,?\s*(?:&|UND)\s*(?:[A-ZÄÖÜa-zäöü]{2,10}\.?,?\s*)?(\d{1,2})\.\s?(\d{1,2})\.", re.I)
PROMO_MIN_SIZE = 90.0  # the giant '25' of '25 % auf Bier'
PROMO_WORD_SIZE = 40.0  # the large 'BIER' next to it
_PROMO_WORD = re.compile(r"^BIER$", re.I)
# 'bis zu -50 % auf ALLE [logo]-Biere°': the brand is a picture, only '-Biere' is text
_BRAND_BOX = re.compile(r"^(?P<brand>.*?)[-–−]\s*Biere?\W*$", re.I)
BRAND_BOX_SIZE = 18.0  # '-Biere°' is large (≈30 pt)
BRAND_NUMBER_SIZE = 40.0  # the '50' above it (≈80 pt)
BRAND_MAX_DIST = 450  # how far (pt) the brand's own offers may be from the box
UNKNOWN_BRAND = "alle Biere einer Marke"
_DATES = re.compile(
    r"(\d{1,2})\.\s?(\d{1,2})\.?\s*BIS\s*(?:[A-ZÄÖÜa-zäöü]{2,10}\.?,?\s*)?(\d{1,2})\.\s?(\d{1,2})\.", re.I
)


@dataclass
class _Frag:
    x: float
    y: float
    size: float
    text: str


def _fragments(page) -> list[_Frag]:
    frags: list[_Frag] = []

    def visit(text, cm, tm, font, size):  # noqa: ANN001 - pypdf callback
        text = (text or "").replace(" ", " ").replace("\xa0", " ").strip()
        if not text:
            return
        x = cm[4] + tm[4] * cm[0]
        y = cm[5] + tm[5] * cm[3]
        scale = abs(tm[3] or tm[0] or 1) * abs(cm[3] or cm[0] or 1)
        frags.append(_Frag(x, y, (size or 0) * scale, text))

    page.extract_text(visitor_text=visit)
    return frags


def _validity(texts: list[str], year: int) -> tuple[str | None, str | None]:
    found = Counter(m.groups() for t in texts for m in _DATES.finditer(t))
    if not found:
        return None, None
    d1, m1, d2, m2 = (int(v) for v in found.most_common(1)[0][0])
    try:
        start = date(year, m1, d1)
        end = date(year + 1 if m2 < m1 else year, m2, d2)
    except ValueError:
        return None, None
    return start.isoformat(), end.isoformat()


def _texts(frags: list[_Frag]) -> list[str]:
    """Each line plus each line joined with the next ('von Do, 19.11. bis' + 'Mi, 25.11.')."""
    return [f.text for f in frags] + [f"{a.text} {b.text}" for a, b in zip(frags, frags[1:])]


def parse(pdf_bytes: bytes, store: str, url: str, year: int, max_pages: int | None = None) -> list[Deal]:
    return parse_all(pdf_bytes, store, url, year, max_pages)[0]


def parse_all(
    pdf_bytes: bytes, store: str, url: str, year: int, max_pages: int | None = None
) -> tuple[list[Deal], list[Promo]]:
    """Beer offers and discounts on all beer ('bis zu 25 % auf Bier') of one leaflet."""
    from pypdf import PdfReader  # noqa: PLC0415 - heavy import, only when needed

    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = [_fragments(p) for p in list(reader.pages)[:max_pages]]
    # the cover says 'GÜLTIG VON DO., 3. 12. BIS MI., 9. 12.'; other pages may name longer ranges (Christmas)
    valid_from, valid_to = (_validity(_texts(pages[0]), year) if pages else (None, None))
    if not valid_from:
        valid_from, valid_to = _validity([t for frags in pages for t in _texts(frags)], year)
    deals: dict[str, Deal] = {}
    promos: dict[str, Promo] = {}
    for number, frags in enumerate(pages, start=1):
        link = page_url(url, number)  # tapping an offer opens the leaflet on this page
        page_from, page_to = _days(frags, year) or _validity(_texts(frags), year)
        for deal in _page_deals(frags, store, link):
            weekdays = deal.extra.get("days") == "weekdays"  # 'DO, MO – MI' price: the whole leaflet week
            deal.valid_from = valid_from if weekdays else page_from or valid_from
            deal.valid_to = valid_to if weekdays else page_to or valid_to
            deals[deal.id] = deal
        for promo in _page_promos(frags, store, link) + _brand_promos(frags, store, link):
            promo.valid_from = page_from or valid_from
            promo.valid_to = page_to or valid_to
            promos.setdefault(promo.id, promo)
        # '25 % auf alle Biere' written as text (days from the text nearby, else the page)
        for promo in text_promos.find(page_text(frags), store, link, year, page_from or valid_from, page_to or valid_to):
            promos.setdefault(promo.id, promo)
    return list(deals.values()), drop_teasers(list(promos.values()))


def drop_teasers(promos: list[Promo]) -> list[Promo]:
    """A brand discount without its brand (cover teaser) when a page names the brand."""
    named = {(p.store, p.percent, p.valid_from, p.valid_to) for p in promos
             if p.category.endswith("-Biere") and p.category != UNKNOWN_BRAND}
    return [p for p in promos
            if p.category != UNKNOWN_BRAND or (p.store, p.percent, p.valid_from, p.valid_to) not in named]


def page_text(frags: list[_Frag]) -> str:
    """The page's text top to bottom, left to right (for phrases across several fragments)."""
    lines = sorted(frags, key=lambda f: (-round(f.y / 4), f.x))
    return " ".join(f.text for f in lines)


def _days(frags: list[_Frag], year: int) -> tuple[str, str] | None:
    """Page header 'AM FR. 4.12. & SA. 5.12. WIRD'S NOCH ...' (only these days)."""
    for f in frags:
        if "WIRD" not in f.text.upper() and not f.text.upper().lstrip("IG").startswith("AM "):
            continue
        if m := _DAYS.search(f.text):
            d1, m1, d2, m2 = (int(v) for v in m.groups())
            try:
                start = date(year, m1, d1)
                end = date(year + 1 if m2 < m1 else year, m2, d2)
            except ValueError:
                return None
            return start.isoformat(), end.isoformat()
    return None


def _page_promos(frags: list[_Frag], store: str, url: str) -> list[Promo]:
    """A giant number ('25') next to a large 'BIER': a discount on all beer.

    'BIS ZU', '%' and 'AUF' are drawn as graphics in the leaflets, so only the number and
    the word are text. The footnote next to it ('2)') holds the conditions.
    """
    notes = {m.group(1): m.group(2) for f in frags if (m := _FOOTNOTE_TEXT.match(f.text))}
    words = [f for f in frags if f.size >= PROMO_WORD_SIZE and _PROMO_WORD.match(f.text)]
    promos = []
    for big in frags:
        if big.size < PROMO_MIN_SIZE or not re.fullmatch(r"\d{1,2}", big.text):
            continue
        percent = int(big.text)
        if not 5 <= percent <= 70:
            continue
        word = min(
            (w for w in words if abs(w.y - big.y) <= big.size * 1.2 and abs(w.x - big.x) <= 350),
            key=lambda w: abs(w.y - big.y) + abs(w.x - big.x),
            default=None,
        )
        if word is None:
            continue  # e.g. '25 % auf Wein, Schaumwein & Spirituosen'
        marks = [
            f for f in frags
            if re.fullmatch(r"\d\)", f.text) and abs(f.y - big.y) <= big.size * 1.2 and abs(f.x - big.x) <= 350
        ]
        mark = min(marks, key=lambda f: abs(f.y - big.y) + abs(f.x - big.x), default=None)
        note = notes.get(mark.text[0]) if mark else None
        if note and len(note) > 300:  # a footnote, not a page of text
            note = note[:299].rstrip() + "…"
        promos.append(Promo(store=store, percent=percent, category="Bier", note=note, url=url))
    return promos


def _brand_promos(frags: list[_Frag], store: str, url: str) -> list[Promo]:
    """'bis zu -50 % auf ALLE Zipfer-Biere': a discount on every beer of one brand.

    INTERSPAR prints the brand as a logo, so only the number, 'auf ALLE' and '-Biere°' are
    text. The brand then comes from the beer offers next to the box (that page shows the
    brand's beers). A box without any brand around (a teaser on the cover) gets
    UNKNOWN_BRAND; parse_all drops it when a page with the brand has the same discount.
    """
    note = next((f.text.lstrip("°").strip() for f in frags if re.match(r"^°[^°]", f.text)), None)
    if note and len(note) > 300:
        note = note[:299].rstrip() + "…"
    promos = []
    for box in frags:
        m = _BRAND_BOX.match(box.text)
        if box.size < BRAND_BOX_SIZE or not m:
            continue
        big = min(
            (
                f for f in frags
                if f.size >= BRAND_NUMBER_SIZE and re.fullmatch(r"\d{1,2}", f.text)
                and 0 < f.y - box.y <= 160 and abs(f.x - box.x) <= 160
            ),
            key=lambda f: (f.y - box.y) + abs(f.x - box.x),
            default=None,
        )
        if big is None or not 5 <= int(big.text) <= 70:
            continue
        brand = brand_in(m.group("brand"))
        if brand is None:
            named = [
                (abs(f.x - box.x) + abs(f.y - box.y), b)
                for f in frags if f is not box and f.size <= PRICE_MIN_SIZE and (b := brand_in(f.text))
            ]
            dist, found = min(named, default=(None, None))
            brand = found if dist is not None and dist <= BRAND_MAX_DIST else None
        category = f"alle {brand}-Biere" if brand else UNKNOWN_BRAND
        promos.append(Promo(store=store, percent=int(big.text), category=category, note=note, url=url))
    return promos


def _page_deals(frags: list[_Frag], store: str, url: str) -> list[Deal]:
    """Start from each beer name, then find its price below and its conditions."""
    prices = [f for f in frags if f.size >= PRICE_MIN_SIZE and _PRICE.match(f.text)]
    if not prices:
        return []
    notes = {m.group(1): m.group(2) for f in frags if (m := _FOOTNOTE_TEXT.match(f.text))}
    small = [f for f in frags if 3 <= f.size <= TEXT_MAX_SIZE]
    names = [f for f in small if not _is_deal_text(f.text) and not _REGULAR.search(f.text)]
    deals: list[Deal] = []
    used: set[int] = set()
    for seed in names:
        if id(seed) in used or len(seed.text) > MAX_NAME_CHARS or not looks_like_beer(seed.text):
            continue
        block = _name_block(seed, names)
        used.update(id(f) for f in block)
        top, bottom = max(f.y for f in block), min(f.y for f in block)
        left = min(f.x for f in block)
        price = _closest_price(prices, left, bottom)
        if price is None:
            continue
        # INTERSPAR prints the regular price right next to the offer price
        twin = next(
            (p for p in prices if p is not price and abs(p.x - price.x) <= PAIR_DX and abs(p.y - price.y) <= PAIR_DY),
            None,
        )
        if twin and _value(twin) < _value(price):
            price, twin = twin, price
        package: list[_Frag] = []
        column = list(block)
        # BILLA: the package ends at the price below; INTERSPAR: it may run below the price row
        lowest = price.y - 3 if bottom - price.y > 40 else bottom - 45
        for f in sorted(names, key=lambda f: -f.y):  # top to bottom, each line must join the column
            if (
                f.size < seed.size - 0.3 and lowest <= f.y < bottom and bottom - f.y <= 45
                and any(abs(f.y - c.y) <= 20 and _aligned(f, c) for c in column)
            ):
                package.append(f)
                column.append(f)
        deal_texts = [
            f for f in small + [f for f in frags if f.size > TEXT_MAX_SIZE and f.size < PRICE_MIN_SIZE]
            if (_is_deal_text(f.text) or _REGULAR.search(f.text))
            and 0 < f.y - price.y <= 150 and -15 <= f.x - price.x <= 45
        ]
        # BILLA Friday/Saturday pages: 'DO, MO – MI' price on top, the bigger 'FR & SA' price below
        weekend = _weekend_price(frags, prices, price)
        deal = _build(price, block, package, deal_texts, notes, store, url)
        if deal and twin and _value(twin) > deal.price:
            deal.regular_price = _value(twin)
        if deal and weekend:
            deal.condition = " · ".join(x for x in ("Do, Mo – Mi", deal.condition) if x)
            deal.extra["days"] = "weekdays"
            weekend_texts = [
                f for f in small + [f for f in frags if f.size > TEXT_MAX_SIZE and f.size < PRICE_MIN_SIZE]
                if (_is_deal_text(f.text) or _REGULAR.search(f.text))
                and 0 < f.y - weekend.y <= 150 and -15 <= f.x - weekend.x <= 45
            ]
            fr_sa = _build(weekend, block, package, weekend_texts, notes, store, url)
            if fr_sa:
                fr_sa.condition = " · ".join(x for x in ("Fr & Sa", fr_sa.condition) if x)
                fr_sa.regular_price = fr_sa.regular_price or (deal.regular_price if deal.regular_price else None)
                fr_sa.extra["days"] = "fr_sa"
                deals.append(fr_sa)
        if deal:
            deals.append(deal)
    return deals


def _weekend_price(frags: list[_Frag], prices: list[_Frag], price: _Frag) -> _Frag | None:
    """The bigger 'FR & SA' price right below a 'DO, MO – MI' price, if the tile has one."""
    label = next(
        (f for f in frags if f.text.upper().replace(" ", "") == "FR&SA"
         and abs(f.x - price.x) <= 40 and 0 < price.y - f.y <= 60),
        None,
    )
    if label is None:
        return None
    below = [
        p for p in prices
        if p.size > price.size + 5 and abs(p.x - price.x) <= 40 and 0 < price.y - p.y <= 110 and p.y < label.y
    ]
    return max(below, key=lambda p: p.y, default=None)


def _name_block(seed: _Frag, names: list[_Frag]) -> list[_Frag]:
    """Lines of the same size right above / below each other ('Otta-', 'kringer', 'Helles')."""
    block = [seed]
    grown = True
    while grown:
        grown = False
        for f in names:
            if f in block or abs(f.size - seed.size) > 0.3:
                continue
            if any(abs(f.y - b.y) <= seed.size * 1.6 and _aligned(f, b) for b in block):
                block.append(f)
                grown = True
    return block


def _aligned(a: _Frag, b: _Frag) -> bool:
    """Same text column: left, right or centre aligned (width estimated from the text length)."""
    wa, wb = len(a.text) * a.size * 0.5, len(b.text) * b.size * 0.5
    return (
        abs(a.x - b.x) <= 8
        or abs((a.x + wa) - (b.x + wb)) <= 12
        or abs((a.x + wa / 2) - (b.x + wb / 2)) <= 8
    )


def _value(price: _Frag) -> float:
    text = price.text.replace(",-", ",00")
    return int(text) / 100 if "," not in text else float(text.replace(",", "."))


def _closest_price(prices: list[_Frag], x: float, y: float) -> _Frag | None:
    """Below the name (BILLA) or in the same row to the right (INTERSPAR)."""
    best = None
    for p in prices:
        dy, dx = y - p.y, p.x - x
        costs = []
        if -5 <= dy <= MAX_ABOVE and abs(dx) <= 130:
            costs.append(dy + 2 * abs(dx))
        if abs(dy) <= 40 and 0 < dx <= 260:
            costs.append(abs(dy) + 0.6 * dx)
        for cost in costs:
            if best is None or cost < best[0]:
                best = (cost, p)
    return best[1] if best else None


def _build(price, block, package, deal_texts, notes, store, url) -> Deal | None:  # noqa: ANN001
    footnote = None
    name_parts = []
    for f in sorted(block, key=lambda f: -f.y):
        text = f.text
        if m := _FOOTNOTE.search(text):
            footnote = notes.get(m.group(1))
            text = text[: m.start()].strip()
        name_parts.append(text)
    name = _join(name_parts)
    if not looks_like_beer(name):
        return None
    package_text = " ".join(f.text for f in sorted(package, key=lambda f: -f.y)) or None
    regular = None
    conditions = []
    for f in sorted(deal_texts, key=lambda f: -f.y):
        if m := _REGULAR.search(f.text):
            regular = float(m.group(1).replace(",", "."))
        else:
            conditions.append(f.text)
    value = _value(price)
    volume = parse_volume(package_text)
    if volume and volume < 2 and value > 5 and "kiste" in (package_text or "").lower():
        volume = parse_volume(re.sub(r"\(.*?\)", "", package_text))
    condition = " ".join(_order(conditions)) or None
    if footnote:
        condition = f"{condition} · {footnote}" if condition else footnote
    return Deal(
        store=store,
        name=name,
        price=round(value, 2),
        regular_price=regular if regular and regular > value else None,
        package=package_text,
        volume_l=volume,
        condition=condition,
        url=url,
        source="pdf",
    )


def _is_deal_text(text: str) -> bool:
    return bool(_DEAL_WORDS.match(text) or _MULTI.match(text) or _PERCENT.match(text) or _BADGE.match(text))


def _order(conditions: list[str]) -> list[str]:
    """'6+6' / '-39 %' first, then 'BEI 12 DOSEN JE'."""
    head = [c for c in conditions if _MULTI.match(c) or _PERCENT.match(c)]
    if any("%-aktion" in c.lower() for c in conditions):
        head.append("Aktion")
    rest = [
        c for c in conditions
        if c not in head and re.match(r"^(?:BEI|AB|JE)\b", c, re.I)
    ]
    out: list[str] = []
    for c in [c.replace(" ", "") if _MULTI.match(c) else c for c in head] + [c.capitalize() for c in rest]:
        if c.lower() not in (o.lower() for o in out):  # the same note can be printed twice
            out.append(c)
    return out


def _join(parts: list[str]) -> str:
    """'Otta-' + 'kringer' -> 'Ottakringer'; everything else with spaces."""
    out = ""
    for part in parts:
        if out.endswith("-") and part[:1].islower():
            out = out[:-1] + part
        else:
            out = f"{out} {part}".strip()
    return re.sub(r"\s+", " ", out)
