"""Discounts on all beer in plain text, for every store.

Leaflet pages (PDF text) and shop pages (PENNY, Lidl, MPREIS) are searched for phrases like
'25 % auf alle Biere', '-20 % auf Bier', 'bis zu 25 % Rabatt auf das gesamte Biersortiment'
or '… auf alle Getränke', and on every beer of one brand ('50 % auf alle Zipfer-Biere').
A discount on one product ('-25 % Gösser Märzen'), on wine only or
on 'alles außer Bier' is not one. The days come from the text right around the phrase.
"""

from __future__ import annotations

from datetime import date
import html as html_lib
import re

from ..models import BRANDS, Promo, brand_in

# what the discount is on -> the word shown in the banner
_CATEGORY = (
    (r"alkoholische\s+getr(?:ä|ae)nke", "alkoholische Getränke"),
    (r"getr(?:ä|ae)nke", "Getränke"),
    (r"bier(?:e|sortiment|sorten|marken)?|biere", "Bier"),
)
_PROMO = re.compile(
    r"(?P<upto>bis\s+zu\s+)?[-–−]?\s*(?P<pct>\d{1,2})\s*%\s*(?:rabatt\s+|ermäßigung\s+|nachlass\s+)?auf\s+"
    r"(?:(?:alle|alles|das\s+gesamte|die\s+gesamten|unser(?:e|en)?\s+(?:gesamtes\s+)?)\s*)?"
    r"(?:(?:österreichische[ns]?|heimische[ns]?|regionale[ns]?)\s+)?"
    r"(?P<cat>alkoholische\s+getr(?:ä|ae)nke|getr(?:ä|ae)nke|bier(?:e|sortiment|sorten|marken)?)\b",
    re.I,
)
# 'Bier –25 %' / 'Alle Biere -20%' (category first)
_PROMO_REV = re.compile(
    r"\b(?:alle\s+|das\s+gesamte\s+)?(?P<cat>biere?|biersortiment)\s*[:\-–−]\s*(?P<upto>bis\s+zu\s+)?[-–−]\s*(?P<pct>\d{1,2})\s*%",
    re.I,
)
# '50 % auf alle Zipfer-Biere' / 'bis zu 20 % auf das gesamte Gösser Bier' (one brand)
_BRAND_PROMO = re.compile(
    r"(?P<upto>bis\s+zu\s+)?[-–−]?\s*(?P<pct>\d{1,2})\s*%\s*(?:rabatt\s+|ermäßigung\s+|nachlass\s+)?auf\s+"
    r"(?:(?:alle|das\s+gesamte|die\s+gesamten)\s+)?"
    r"(?P<brand>" + "|".join(re.escape(b) for b in sorted(BRANDS, key=len, reverse=True)) + r")"
    r"(?:\s*[-–]\s*|\s+)(?:biere?|biersortiment|sortiment)\b",
    re.I,
)
_RANGE = re.compile(r"(\d{1,2})\.\s?(\d{1,2})\.?\s*(?:\d{2,4})?\s*(?:bis|–|-|&|und)\s*(?:[a-zäöü]{2,10}\.?,?\s*)?(\d{1,2})\.\s?(\d{1,2})\.", re.I)
_UNTIL = re.compile(r"(?:bis|gültig\s+bis)\s*(?:[a-zäöü]{2,10}\.?,?\s*)?(\d{1,2})\.\s?(\d{1,2})\.", re.I)
_TAG = re.compile(r"<[^>]+>")
_NEAR = 160  # characters around the phrase that may hold its days


def html_text(page: str) -> str:
    """Visible text of a shop page (and the texts in its embedded data)."""
    text = _TAG.sub(" ", page)
    text = html_lib.unescape(text).replace("\\u0025", "%").replace("\\u002F", "/")
    return re.sub(r"\s+", " ", text)


def _category(word: str) -> str:
    for pattern, name in _CATEGORY:
        if re.fullmatch(pattern, word, re.I):
            return name
    return "Bier"


def _days(around: str, year: int) -> tuple[str | None, str | None]:
    def day(d: str, m: str, y: int) -> str | None:
        try:
            return date(y, int(m), int(d)).isoformat()
        except ValueError:
            return None

    if m := _RANGE.search(around):
        d1, m1, d2, m2 = m.groups()
        start = day(d1, m1, year)
        end = day(d2, m2, year + 1 if int(m2) < int(m1) else year)
        if start and end and start <= end:
            return start, end
    if m := _UNTIL.search(around):
        return None, day(m.group(1), m.group(2), year)
    return None, None


def find(text: str, store: str, url: str | None, year: int,
         valid_from: str | None = None, valid_to: str | None = None) -> list[Promo]:
    """Discounts on all beer (or all drinks) in a text; days from the text nearby, else the given ones."""
    found: dict[str, Promo] = {}
    for m in _BRAND_PROMO.finditer(text):
        pct = int(m.group("pct"))
        if not 5 <= pct <= 70 or re.search(r"außer|ausser|nicht\s+auf", text[max(0, m.start() - 40): m.start()], re.I):
            continue
        start, end = _days(text[max(0, m.start() - _NEAR): m.end() + _NEAR], year)
        promo = Promo(
            store=store, percent=pct, category=f"alle {brand_in(m.group('brand'))}-Biere",
            valid_from=start or valid_from, valid_to=end or valid_to, url=url, source="text",
        )
        found.setdefault(promo.id, promo)
    for pattern in (_PROMO, _PROMO_REV):
        for m in pattern.finditer(text):
            pct = int(m.group("pct"))
            if not 5 <= pct <= 70:
                continue
            before = text[max(0, m.start() - 40): m.start()].lower()
            if re.search(r"außer|ausser|nicht\s+auf|ausgenommen\s*$", before):
                continue
            around = text[max(0, m.start() - _NEAR): m.end() + _NEAR]
            start, end = _days(around, year)
            promo = Promo(
                store=store, percent=pct, category=_category(m.group("cat")),
                up_to=True,  # "bis zu" never overstates a discount
                valid_from=start or valid_from, valid_to=end or valid_to, url=url,
                source="text",
            )
            found.setdefault(promo.id, promo)
    return list(found.values())
