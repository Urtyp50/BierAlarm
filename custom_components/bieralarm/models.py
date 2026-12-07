"""Data model and helpers for beer deals (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date as _date
import hashlib
import re
import unicodedata
from urllib.parse import urlsplit

CRATE_LITERS = 10.0  # 20 Flaschen à 0,5 l

# Beer brands as printed; a discount 'auf alle Zipfer-Biere' names one of them.
BRANDS = (
    "Gösser", "Ottakringer", "Stiegl", "Zipfer", "Puntigamer", "Kaiser", "Schwechater", "Egger",
    "Murauer", "Hirter", "Trumer", "Edelweiss", "Budweiser", "Heineken", "Corona", "Freistädter",
    "Wieselburger", "Schladminger", "Mohren", "Fohrenburger", "Villacher", "Reininghaus", "Kozel",
    "Krombacher", "Paulaner", "Franziskaner", "Erdinger", "Weihenstephaner", "Augustiner", "Beck's",
    "Carlsberg", "Tuborg", "Pilsner Urquell", "Desperados", "Grieskirchner", "Kapsreiter", "Zwettler",
    "Schremser", "Gratzer",
)

BEER_WORDS = (
    "bier",
    "märzen",
    "maerzen",
    "pils",
    "lager",
    "helles",
    "zwickl",
    "weizen",
    "radler",
    "bockbier",
    "stout",
    "goldbräu",
    "gösser",
    "ottakringer",
    "stiegl",
    "zipfer",
    "puntigamer",
    "kaiser",
    "schwechater",
    "egger",
    "murauer",
    "hirter",
    "trumer",
    "edelweiss",
    "budweiser",
    "heineken",
    "corona",
    "freistädter",
    "wieselburger",
    "schladminger",
    "mohren",
    "fohrenburger",
    "villacher",
    "reininghaus",
)


@dataclass
class Deal:
    """One beer offer."""

    store: str
    name: str
    brand: str | None = None
    price: float | None = None
    regular_price: float | None = None
    package: str | None = None
    volume_l: float | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    condition: str | None = None
    image: str | None = None
    url: str | None = None
    source: str = "web"
    alcohol: float | None = None  # % vol, when the shop states it
    extra: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        """Stable id so the same offer is not announced twice."""
        key = "|".join(
            str(x)
            for x in (
                self.store,
                (self.brand or "").lower(),
                self.name.lower(),
                self.price,
                self.valid_from,
                self.valid_to,
            )
        )
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    @property
    def price_per_liter(self) -> float | None:
        if self.price is None or not self.volume_l:
            return None
        return round(self.price / self.volume_l, 2)

    @property
    def price_per_crate(self) -> float | None:
        """Comparison price for a 20er-Kiste à 0,5 l (10 liters)."""
        if self.price is None or not self.volume_l:
            return None
        return round(self.price / self.volume_l * CRATE_LITERS, 2)

    @property
    def discount_percent(self) -> int | None:
        if not self.price or not self.regular_price or self.regular_price <= self.price:
            return None
        return round((1 - self.price / self.regular_price) * 100)

    @property
    def title(self) -> str:
        if self.brand and self.brand.lower() not in self.name.lower():
            return f"{self.brand} {self.name}"
        return self.name

    def as_dict(self) -> dict:
        data = asdict(self)
        data.pop("extra", None)
        data.update(
            id=self.id,
            title=self.title,
            price_per_liter=self.price_per_liter,
            price_per_crate=self.price_per_crate,
            discount_percent=self.discount_percent,
        )
        typical = None if self.alcohol is not None else typical_alcohol(self)
        data["alcohol"] = self.alcohol if self.alcohol is not None else typical
        data["alcohol_typical"] = typical is not None
        return data


@dataclass
class Promo:
    """A discount on a whole group of products, e.g. 'bis zu 25 % auf Bier' for two days."""

    store: str
    percent: int
    category: str = "Bier"
    up_to: bool = True  # the leaflets say 'bis zu'; stating it never overstates the discount
    valid_from: str | None = None
    valid_to: str | None = None
    note: str | None = None  # footnote, e.g. 'Ausgenommen: Pfand. Nicht mit anderen Rabatten ...'
    url: str | None = None
    source: str = "pdf"

    @property
    def id(self) -> str:
        key = "|".join(str(x) for x in ("promo", self.store, self.category, self.percent, self.valid_from, self.valid_to))
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    @property
    def title(self) -> str:
        return f"{'bis zu ' if self.up_to else ''}{self.percent} % auf {self.category}"

    def as_dict(self) -> dict:
        data = asdict(self)
        data.update(id=self.id, title=self.title)
        return data


_WEEKDAYS = ("Mo.", "Di.", "Mi.", "Do.", "Fr.", "Sa.", "So.")


def promo_days(valid_from: str | None, valid_to: str | None) -> str:
    """'Fr. 4.12. und Sa. 5.12.' or 'Do. 3.12. bis Mi. 9.12.'."""
    def day(iso: str) -> str:
        d = _date.fromisoformat(iso)
        return f"{_WEEKDAYS[d.weekday()]} {d.day}.{d.month}."

    if not valid_from or not valid_to:
        return f"bis {day(valid_to)}" if valid_to else ""
    if valid_from == valid_to:
        return f"nur {day(valid_from)}"
    gap = (_date.fromisoformat(valid_to) - _date.fromisoformat(valid_from)).days
    return f"{day(valid_from)} {'und' if gap == 1 else 'bis'} {day(valid_to)}"


def group_promos(promos: list[Promo]) -> list[list[Promo]]:
    """BILLA and BILLA PLUS usually print the same discount: show it once for both.

    Within a group the store with the footnote (conditions) comes first, then by store name.
    """
    groups: dict[tuple, list[Promo]] = {}
    for promo in sorted(promos, key=lambda p: p.store):
        groups.setdefault((promo.title, promo.valid_from, promo.valid_to), []).append(promo)
    for group in groups.values():
        note = next((p.note for p in group if p.note), None)
        for promo in group:
            promo.note = promo.note or note
    return list(groups.values())


_NUM = r"(\d+(?:[.,]\d+)?)"


def _f(value: str) -> float:
    return float(value.replace(",", "."))


def parse_volume(text: str | None) -> float | None:
    """Total liters from texts like 'Je 20x 0,5 l', '0,33 Liter', '6 x 0,5l', '500 ml'."""
    if not text:
        return None
    t = text.lower().replace("\xa0", " ")
    multi = re.search(_NUM + r"\s*[x×]\s*" + _NUM + r"\s*-?\s*(ml|cl|l(?:iter)?)\b", t)
    if multi:
        count, size, unit = _f(multi.group(1)), _f(multi.group(2)), multi.group(3)
        return round(count * _to_liter(size, unit), 3)
    single = re.search(_NUM + r"\s*-?\s*(ml|cl|l(?:iter)?)\b", t)
    if single:
        liters = _to_liter(_f(single.group(1)), single.group(2))
        crate = re.search(r"kiste\s*=\s*(\d+)", t)
        if crate and int(crate.group(1)) > 0:
            liters *= int(crate.group(1))
        return round(liters, 3)
    return None


def _to_liter(value: float, unit: str) -> float:
    if unit == "ml":
        return value / 1000
    if unit == "cl":
        return value / 100
    return value


def looks_like_beer(*texts: str | None) -> bool:
    blob = " ".join(t for t in texts if t).lower()
    if re.search(
        r"brot|mehl|backofen|waschmittel|chips|gebäck|semmel|käse|senf|essig|wurst|gulasch|ciabatta"
        r"|gebacken|lagernd|lagerung|kaiserschmarr|kaisersemmel|knorr|suppe|teller"
        # food cooked with beer and things named after a brewery town ('Schladminger Wollsocken')
        r"|fisch|fleisch|bierteig|salzkruste|aquakultur|filet|socke|strumpf|wolle|textil|pullover|shirt",
        blob,
    ):
        return False
    return any(re.search(rf"\b{re.escape(w)}", blob) for w in BEER_WORDS)


def _norm(text: str) -> str:
    """Lowercase without accents, so 'Gösser' == 'Gosser' and 'Weißbier' == 'Weissbier'."""
    text = unicodedata.normalize("NFKD", text.lower().replace("ß", "ss"))
    text = re.sub(r"(\d)\.(\d)", r"\1,\2", text)  # '0.0%' == '0,0%'
    return "".join(c for c in text if not unicodedata.combining(c))


def matches_brand(deal: Deal, brands: list[str]) -> bool:
    """True when every word of one favourite ('Zipfer Urtyp') appears in the deal."""
    hay = _norm(f"{deal.brand or ''} {deal.name}")
    return any(
        words and all(w in hay for w in words) for words in (_norm(b).split() for b in brands)
    )


_ALC = re.compile(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*%\s*(?:vol|alk)", re.I)


def parse_alcohol(*texts: str | None) -> float | None:
    """'4,5 % Alkoholgehalt', '5,2% vol.' -> 4.5 / 5.2; 'alkoholfrei' -> 0."""
    blob = " ".join(t for t in texts if t)
    found = _ALC.search(blob)
    if found:
        value = _f(found.group(1))
        return value if 0 <= value <= 15 else None
    if re.search(r"alkoholfrei|\b0[,.]0\s*%", blob, re.I):
        return 0.0
    return None


# Typical values from brewery or retailer listings, used when the shop gives none.
TYPICAL_ALCOHOL = {
    "Zipfer Märzen": 5.0,
    "Zipfer Urtyp": 5.4,
    "Gösser Märzen": 5.2,
    "Gösser Gold": 5.3,
    "Gösser Zwickl": 5.2,
    "Gösser Naturradler": 2.0,
    "Stiegl Goldbräu": 5.0,
    "Ottakringer Helles": 5.2,
    "Ottakringer Wiener Original": 5.3,
    "Ottakringer Zwickl": 5.2,
    "Puntigamer": 5.1,
    "Kaiser Märzen": 5.0,
    "Kaiser Fasstyp": 5.0,
    "Kaiser Doppelmalz": 4.7,
    "Schwechater Bier": 5.0,
    "Wieselburger Gold": 5.0,
    "Egger Märzen": 5.0,
    "Hirter Privat Pils": 5.2,
    "Trumer Pils": 4.9,
    "Heineken": 5.0,
}


def typical_alcohol(deal: Deal) -> float | None:
    """Most specific table entry whose words all appear in the deal (radler only for radler)."""
    hay = _norm(f"{deal.brand or ''} {deal.name}")
    if "alkoholfrei" in hay:
        return 0.0
    best: tuple[int, float] | None = None
    for beer, value in TYPICAL_ALCOHOL.items():
        words = _norm(beer).split()
        if ("radler" in hay) != any("radler" in w for w in words):
            continue
        if all(w in hay for w in words) and (best is None or len(words) > best[0]):
            best = (len(words), value)
    return best[1] if best else None


def extra_leaflet_urls(raw: str) -> tuple[list[str], list[str]]:
    """Split the 'own leaflets' option into (https links, rejected entries)."""
    items = [u.strip() for u in (raw or "").replace("\n", ",").split(",") if u.strip()]
    good = [u for u in items if u.lower().startswith("https://")]
    return good, [u for u in items if u not in good]


def brand_in(text: str | None) -> str | None:
    """The beer brand named in a text ('Zipfer Märzen' -> 'Zipfer'), if any."""
    hay = _norm(text or "")
    for brand in BRANDS:
        if re.search(rf"\b{re.escape(_norm(brand))}\b", hay):
            return brand
    return None


def page_url(url: str | None, page: int | None) -> str | None:
    """Link that opens a leaflet on the page where an offer was found.

    INTERSPAR's flipbook takes '?page=5', HOFER's '/page/5', a PDF '#page=5'.
    """
    if not url or not page or page < 1:
        return url
    base = url.split("#", 1)[0]
    parts = urlsplit(base)
    plain = base.split("?", 1)[0]
    if parts.hostname == "flugblatt.interspar.at":
        return f"{plain}?page={page}"
    if parts.hostname == "katalog.hofer.at":
        return f"{plain.rstrip('/')}/page/{page}"
    if parts.path.lower().endswith(".pdf"):
        return f"{base}#page={page}"
    return url


# where the package starts in a title: '6x 0,5 Liter', '0,33 Liter', 'Tray', 'Kiste', '(…)'
_PACKAGE = re.compile(
    r"\s(?:\d+\s*[x×]\s*\d|\d+(?:[.,]\d+)?\s*(?:l|liter|ml|cl)\b|tray|kiste|träger|dose|flasche|pkg|packung|\()",
    re.I,
)


def beer_name(title: str) -> str:
    """'Stiegl Radler Zitrone 6x 0,5 Liter' -> 'Stiegl Radler Zitrone' (at most 4 words)."""
    m = _PACKAGE.search(title)
    name = title[: m.start()] if m else title
    return " ".join(name.split()[:4]).strip(" ,.;:-–²³*")


def extra_beers(deals: list[Deal], known: list[str]) -> list[str]:
    """Beers on offer that no entry of the fixed list covers ('Gambrinus Bier', 'Desperados Tequilabeer').

    They get an entry too, so every beer in the list can be hidden or chosen for the alarm.
    """
    names: dict[str, str] = {}
    lower = {k.lower() for k in known}
    for deal in deals:
        if matches_brand(deal, known):
            continue
        name = beer_name(deal.title)
        if len(name) >= 3 and name.lower() not in lower:
            names.setdefault(_norm(name), name)
    return sorted(names.values(), key=str.lower)
