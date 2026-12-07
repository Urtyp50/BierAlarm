"""Parser tests. Fixtures are saved copies of the real pages (KW 47/2026)."""

from pathlib import Path

import pytest

from bieralarm.models import (
    Deal,
    brand_in,
    looks_like_beer,
    matches_brand,
    page_url,
    parse_alcohol,
    parse_volume,
    typical_alcohol,
)
import json

from bieralarm.sources import billa, leaflet, lidl, mpreis, nearby, pdf_layout, penny
from bieralarm.sources.nuxt import unflatten

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"fixture {name} missing")
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "liters"),
    [
        ("Je 20x 0,5 l", 10.0),
        ("0,33 liter Flasche", 0.33),
        ("6 x 0,5l Dose", 3.0),
        ("500 ml", 0.5),
        ("1 Kiste = 20 Flaschen à 0,5 Liter", 10.0),
        ("Kiste 0,5 Liter", 0.5),
        ("Einweg", None),
        (None, None),
    ],
)
def test_parse_volume(text, liters):
    assert parse_volume(text) == liters


def test_beer_detection():
    assert looks_like_beer("Gösser Märzen 0,5 Liter")
    assert looks_like_beer("Helles", "Ottakringer")
    assert not looks_like_beer("Vöslauer Mineralwasser")
    assert not looks_like_beer("Almsenner Pinzgauer Bierkäse Halb Laib")
    assert not looks_like_beer("Saftiges Weizenmischbrot")


def test_deal_math_and_brand_match():
    deal = Deal(store="penny", name="Märzen", brand="Gösser", price=0.69, regular_price=1.38, volume_l=0.5)
    assert deal.price_per_liter == 1.38
    assert deal.price_per_crate == 13.8
    assert deal.discount_percent == 50
    can = Deal(store="penny", name="Helles", price=0.69, volume_l=0.33)
    assert can.price_per_crate == 20.91
    assert deal.title == "Gösser Märzen"
    assert matches_brand(deal, ["gösser"])
    assert not matches_brand(deal, ["Stiegl"])
    assert matches_brand(deal, ["Gosser Märzen"])
    urtyp = Deal(store="mpreis", name="Zipfer Urtyp Medium 0,5 Liter", brand="Zipfer")
    assert matches_brand(urtyp, ["Zipfer Urtyp"])
    assert not matches_brand(urtyp, ["Zipfer Märzen"])
    assert matches_brand(urtyp, ["zipfer"])


def test_unflatten_devalue():
    flat = [{"a": 1, "b": 2}, "x", ["Reactive", 3], {"c": 4}, [5, 1], 7]
    assert unflatten(flat) == {"a": "x", "b": {"c": [7, "x"]}}


def test_penny():
    deals = penny.parse(_fixture("penny_bier.html"))
    assert deals
    otta = next(d for d in deals if d.brand == "Ottakringer")
    assert otta.price == 0.69
    assert otta.regular_price == 1.09
    assert otta.volume_l == 0.33
    assert otta.valid_to == "2026-11-25"
    assert otta.price_per_liter == 2.09


def test_lidl_region():
    html = _fixture("lidl_bier.html")
    deals = lidl.parse(html, "1")
    assert deals
    kaiser = next(d for d in deals if d.brand == "KAISER")
    assert kaiser.price == 14.8
    assert kaiser.volume_l == 10.0
    assert kaiser.price_per_liter == 1.48
    assert "Lidl Plus" in (kaiser.condition or "")
    assert kaiser.valid_from == "2026-11-19"
    assert kaiser.valid_to == "2026-11-21"


def test_mpreis():
    deals = mpreis.parse(_fixture("mpreis_bier.html"))
    titles = [d.title for d in deals]
    assert not any("Frucade" in t for t in titles)  # lemonade listed under 'Bier'
    zipfer = next(d for d in deals if d.title == "Zipfer Märzen 20x 0,5 Liter")
    assert zipfer.price == 14.8
    assert zipfer.price_per_crate == 14.8
    egger = next(d for d in deals if d.brand == "Egger")
    assert egger.condition == "1+1 gratis"
    assert egger.price_per_crate == 11.5
    kaiser = next(d for d in deals if d.brand == "Kaiser")
    assert kaiser.package == "Kiste 20x 0,5 Liter"
    assert zipfer.url.endswith("/shop/p/zipfer-maerzen-20x-05-liter-800210")


def test_billa_finds_pdfs():
    found = billa.find_leaflets(_fixture("billa_flugblatt.html"), "Wien")
    assert found["billa"].endswith("BILLA_FB_KW_47_2026_Wien.pdf")
    assert found["billa_plus"].endswith("BILLA_PLUS_FB_KW_47_2026_Wien.pdf")


def test_ai_answer_parsing():
    answer = """```json
    {"deals": [{"brand": "Gösser", "name": "Märzen", "package": "0,5 Liter Dose",
      "price": "0,69", "regular_price": 1.39, "condition": "bei 12 Dosen je"},
      {"brand": "", "name": "", "price": 1}]}
    ```"""
    deals = leaflet.parse_ai_answer(answer, "billa", "https://example.invalid/x.pdf")
    assert len(deals) == 1
    assert deals[0].price == 0.69
    assert deals[0].price_per_liter == 1.38
    assert deals[0].source == "ai"


def test_ai_answer_is_untrusted():
    """A leaflet can steer the AI (prompt injection): only clean values may reach the dashboard."""
    answer = {
        "deals": [
            {
                "brand": "Zipfer",
                "name": "Urtyp",
                "price": 0.79,
                "valid_from": "<img src=x onerror=alert(1)>",
                "valid_to": "2026-11-25-<script>alert(1)</script>",
                "package": {"html": "<b>x</b>"},
                "condition": "x" * 5000,
            },
            {"name": "Märzen", "price": float("nan")},
            {"name": "Gösser", "price": True},
            {"name": "Stiegl", "price": 0.89, "valid_from": "2026-02-30", "valid_to": "2026-11-25"},
        ]
    }
    deals = leaflet.parse_ai_answer(answer, "custom", "https://example.invalid/x.pdf")
    assert [d.name for d in deals] == ["Urtyp", "Stiegl"]
    urtyp, stiegl = deals
    assert (urtyp.valid_from, urtyp.valid_to, urtyp.package) == (None, None, None)
    assert len(urtyp.condition) <= leaflet.MAX_FIELD
    assert (stiegl.valid_from, stiegl.valid_to) == (None, "2026-11-25")


WIEN = (48.2085, 16.3731)  # Stephansplatz, only used with the saved fixture


def test_nearby_radius():
    data = json.loads(_fixture("osm_wien.json"))
    data["elements"].append(
        {"type": "way", "id": 1, "center": {"lat": 48.2090, "lon": 16.3740},
         "tags": {"brand:wikidata": "Q873491", "name": "MPREIS Test"}}
    )
    found = nearby.parse(data, *WIEN, 2.0)
    assert set(found) == {"penny", "billa_plus", "mpreis"}  # Lidl is 3 km away, Spar not read
    assert found["penny"][0]["distance_km"] == 1.3
    assert found["penny"][0]["distance_km"] <= found["penny"][1]["distance_km"]
    assert set(nearby.parse(data, *WIEN, 5.0)) >= {"lidl"}


def test_nearby_query_rounds_location():
    query = nearby.build_query(48.208512, 16.373123, 7, ["penny", "lidl", "custom"])
    assert "Q284688|Q151954" in query
    assert "48.2085" not in query and "16.3731" not in query


def test_reverse_address():
    answer = {"address": {"road": "Stadtplatz", "house_number": "27", "postcode": "4400", "town": "Steyr"}}
    assert nearby.parse_address(answer) == "Stadtplatz 27, 4400 Steyr"
    assert nearby.parse_address({"display_name": "Irgendwo"}) == "Irgendwo"
    assert nearby.reverse_params(48.0381234, 14.4199876)["lat"] == "48.038"  # ~100 m, not the exact home


def test_alcohol():
    assert parse_alcohol("Sechserpack Dosen helles Bier mit 4,5 % Alkoholgehalt.") == 4.5
    assert parse_alcohol("Zipfer Bier 0,0% alkoholfrei") == 0.0
    assert parse_alcohol("Gösser Märzen 0,5 Liter") is None
    assert typical_alcohol(Deal(store="penny", name="Urtyp", brand="Zipfer")) == 5.4
    assert typical_alcohol(Deal(store="penny", name="Naturradler", brand="Gösser")) == 2.0
    assert typical_alcohol(Deal(store="penny", name="Märzen Radler", brand="Gösser")) is None
    assert typical_alcohol(Deal(store="penny", name="Bockbier", brand="Unbekannt")) is None
    lidl_hell = next(d for d in lidl.parse(_fixture("lidl_bier.html"), "1") if d.alcohol)
    assert lidl_hell.alcohol == 4.5
    info = lidl_hell.as_dict()
    assert info["alcohol"] == 4.5 and info["alcohol_typical"] is False
    zipfer = next(d for d in mpreis.parse(_fixture("mpreis_bier.html")) if d.title == "Zipfer Märzen 20x 0,5 Liter")
    assert zipfer.as_dict()["alcohol"] == 5.0 and zipfer.as_dict()["alcohol_typical"] is True


def test_billa_pdf_layout():
    path = FIXTURES / "billa_kw47_bier.pdf"
    if not path.exists():
        pytest.skip("fixture missing")
    deals = {(d.title, d.price): d for d in pdf_layout.parse(path.read_bytes(), "billa", "x", 2026)}
    assert len(deals) == 9
    assert deals[("Wieselburger Gold", 14.8)].volume_l == 10.0
    assert "nördlichen Burgenland" in deals[("Wieselburger Gold", 14.8)].condition
    otta = deals[("Ottakringer Helles", 0.69)]
    assert (otta.regular_price, otta.volume_l, otta.condition) == (1.39, 0.5, "6+6 Bei 12 dosen je")
    assert deals[("Stiegl Goldbräu", 0.86)].condition.startswith("8+4")
    # 'AM FR., 20.11. & SA., 21.11. WIRD'S NOCH BILLA' pages: those offers only on these two days
    weekend = {("Wieselburger Gold", 0.69), ("Schwechater Bier", 0.59)}
    for key, d in deals.items():
        expected = ("2026-11-20", "2026-11-21") if key in weekend else ("2026-11-19", "2026-11-25")
        assert (d.valid_from, d.valid_to) == expected, key
    plus = {d.title for d in pdf_layout.parse((FIXTURES / "billa_plus_kw47_bier.pdf").read_bytes(), "billa_plus", "x", 2026)}
    assert {"Pilsner Urquell", "Heineken Lager od. 0.0 %"} <= plus
    assert not any("Riese" in t or "brot" in t for t in plus)


def test_interspar_pdf_layout():
    path = FIXTURES / "interspar_kw47_bier.pdf"
    deals = {d.title: d for d in pdf_layout.parse(path.read_bytes(), "interspar", "x", 2026)}
    assert set(deals) == {"Zipfer Märzen", "Zipfer Urtyp", "Zipfer 0,0% Alkoholfrei", "Kozel Premium Lager"}
    urtyp = deals["Zipfer Urtyp"]
    assert (urtyp.price, urtyp.regular_price, urtyp.volume_l) == (14.3, 28.6, 10.0)
    assert (urtyp.valid_from, urtyp.valid_to) == ("2026-11-19", "2026-11-25")
    assert deals["Kozel Premium Lager"].condition == "Ab 4 dosen je"


def test_interspar_brand_discount_and_page_links():
    """'bis zu -50 % auf ALLE [Zipfer logo]-Biere': the brand comes from the offers next to the box."""
    path = FIXTURES / "interspar_kw47_bier.pdf"
    flipbook = "https://flugblatt.interspar.at/wien/wien_kw47/"
    deals, promos = pdf_layout.parse_all(path.read_bytes(), "interspar", flipbook, 2026)
    assert [(p.title, p.valid_from, p.valid_to) for p in promos] == [
        ("bis zu 50 % auf alle Zipfer-Biere", "2026-11-19", "2026-11-25")
    ]
    assert promos[0].url == f"{flipbook}?page=1"
    assert all(d.url.startswith(f"{flipbook}?page=") for d in deals)


def test_brand_discount_teaser_without_brand_is_dropped():
    from bieralarm.models import Promo

    def promo(category):
        return Promo(store="interspar", percent=50, category=category, valid_from="2026-12-03", valid_to="2026-12-09")

    kept = pdf_layout.drop_teasers([promo(pdf_layout.UNKNOWN_BRAND), promo("alle Zipfer-Biere")])
    assert [p.category for p in kept] == ["alle Zipfer-Biere"]
    alone = pdf_layout.drop_teasers([promo(pdf_layout.UNKNOWN_BRAND)])
    assert [p.title for p in alone] == ["bis zu 50 % auf alle Biere einer Marke"]


@pytest.mark.parametrize(
    ("url", "page", "expected"),
    [
        ("https://flugblatt.interspar.at/wien/wien_kw49/", 5, "https://flugblatt.interspar.at/wien/wien_kw49/?page=5"),
        ("https://katalog.hofer.at/flipbook_kw50_26_0/", 7, "https://katalog.hofer.at/flipbook_kw50_26_0/page/7"),
        ("https://assets.example.at/BILLA_FB_KW49_2026_Wien.pdf", 3, "https://assets.example.at/BILLA_FB_KW49_2026_Wien.pdf#page=3"),
        ("https://www.penny.at/aktionen", 2, "https://www.penny.at/aktionen"),
        ("https://flugblatt.interspar.at/wien/wien_kw49/", None, "https://flugblatt.interspar.at/wien/wien_kw49/"),
    ],
)
def test_page_url(url, page, expected):
    assert page_url(url, page) == expected


def test_brand_in():
    assert brand_in("Zipfer Märzen") == "Zipfer"
    assert brand_in("GÖSSER Naturradler") == "Gösser"
    assert brand_in("Kaisersemmel") is None


def test_interspar_urls():
    from datetime import date

    from custom_components.bieralarm.sources import interspar

    assert interspar.flipbook_urls("Oberösterreich", date(2026, 11, 20)) == [
        "https://flugblatt.interspar.at/oberoesterreich/oberoesterreich_kw47/",
        "https://flugblatt.interspar.at/oberoesterreich/oberoesterreich_kw46/",
    ]
    assert interspar.region_slug("Burgenland") == "wien"


def test_hofer_catalog():
    import json
    from datetime import date

    from custom_components.bieralarm.sources import hofer

    assert hofer.flipbook_urls(date(2026, 11, 21)) == [
        "https://katalog.hofer.at/flipbook_kw48_26_0/",
        "https://katalog.hofer.at/flipbook_kw47_26_0/",
    ]
    pages = hofer.beer_pages(json.loads((FIXTURES / "hofer_spreads.json").read_text(encoding="utf-8")))
    assert pages == [0, 1, 2]
    deals = {(d.title, d.price): d for d in hofer.parse((FIXTURES / "hofer_kw48_bier.pdf").read_bytes(), "x", 2026, pages)}
    crate = deals[("Gösser Märzen", 13.8)]
    assert (crate.regular_price, crate.volume_l, crate.valid_to) == (29.8, 10.0, "2026-11-21")
    naturgold = deals[("Gösser Naturgold Alkoholfrei", 0.74)]
    assert (naturgold.volume_l, naturgold.regular_price, naturgold.condition) == (0.5, 1.49, "6+6 Bei 12 flaschen je")
    assert deals[("Egger Märzen", 0.79)].regular_price == 1.19
    assert deals[("Gösser Märzen/Naturradler", 0.64)].valid_from == "2026-11-23"
    assert len(deals) == 5
    html = '<a href="https://view.publitas.com/1/2/pdfs/abc.pdf?response-content-disposition=attachment">'
    assert hofer.find_pdf(html).endswith("abc.pdf?response-content-disposition=attachment")


def test_billa_beer_discount_and_weekend_prices():
    """KW 49: 'bis zu 25 % auf Bier' on Friday and Saturday, tiles with a 'DO, MO – MI' and a 'FR & SA' price."""
    from custom_components.bieralarm.models import group_promos, promo_days

    deals, promos = pdf_layout.parse_all((FIXTURES / "billa_kw49_bier_rabatt.pdf").read_bytes(), "billa", "x", 2026)
    assert len(promos) == 1
    promo = promos[0]
    assert (promo.title, promo.valid_from, promo.valid_to) == ("bis zu 25 % auf Bier", "2026-12-04", "2026-12-05")
    assert promo.note.startswith("Ausgenommen: Pfand")
    assert promo_days(promo.valid_from, promo.valid_to) == "Fr. 4.12. und Sa. 5.12."
    by = {(d.title, d.price): d for d in deals}
    # Stiegl crate: 13,80 on Friday/Saturday, 18,40 on the other days of the leaflet week
    assert by[("Stiegl Goldbräu od. Hell", 13.8)].valid_to == "2026-12-05"
    assert by[("Stiegl Goldbräu od. Hell", 13.8)].condition.startswith("Fr & Sa")
    weekdays = by[("Stiegl Goldbräu od. Hell", 18.4)]
    assert (weekdays.valid_from, weekdays.valid_to) == ("2026-12-03", "2026-12-09")
    assert weekdays.condition.startswith("Do, Mo – Mi")
    assert not any("Knorr" in d.title for d in deals)
    assert all(d.condition is None or d.condition.count("dosen je") <= 1 for d in deals)
    # BILLA and BILLA PLUS print the same discount: one group, the footnote shared
    from custom_components.bieralarm.models import Promo

    plus = Promo("billa_plus", 25, valid_from="2026-12-04", valid_to="2026-12-05")
    groups = group_promos([plus, promo])
    assert len(groups) == 1 and [p.store for p in groups[0]] == ["billa", "billa_plus"] and plus.note == promo.note


def test_wine_discount_is_not_beer():
    """'25 % auf Wein, Schaumwein & Spirituosen' (BILLA PLUS cover) is no beer discount."""
    from custom_components.bieralarm.sources.pdf_layout import _Frag, _page_promos

    frags = [_Frag(139, 509, 200.9, "25"), _Frag(118, 466, 29.7, "WEIN,"), _Frag(54, 436, 29.7, "SCHAUMWEIN")]
    assert _page_promos(frags, "billa_plus", "x") == []


def test_notification_text_has_no_markup():
    """Leaflet text in notifications: no Markdown links or images from a manipulated PDF."""
    from custom_components.bieralarm.coordinator import plain, promo_line
    from custom_components.bieralarm.models import Promo

    bad = "Ausgenommen Pfand ![x](https://evil.example/t.png) [hier](https://evil.example) <img src=x>"
    line = promo_line([Promo("billa", 25, valid_from="2026-12-04", valid_to="2026-12-05", note=bad)])
    assert "](" not in line and "<" not in line and "![" not in line
    assert len(plain("x" * 500)) == 200


def test_error_messages_hide_download_tokens():
    from custom_components.bieralarm.coordinator import _where

    url = "https://cdn.ipaper.io/iPaper/Papers/abc/Download.pdf?x=1&token=HS256-secret&expires=1"
    assert _where(url) == "cdn.ipaper.io/…/Download.pdf"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nur am Samstag: 25 % auf alle Biere!", ("bis zu 25 % auf Bier", None, None)),
        ("-20% auf Bier von Fr., 11.12. bis Sa., 12.12.", ("bis zu 20 % auf Bier", "2026-12-11", "2026-12-12")),
        ("Bis zu 30 % Rabatt auf das gesamte Biersortiment, gültig bis 9.12.", ("bis zu 30 % auf Bier", None, "2026-12-09")),
        ("15% auf alle Getränke 4.12. – 5.12.", ("bis zu 15 % auf Getränke", "2026-12-04", "2026-12-05")),
        ("<div class=\"teaser\">Alle Biere: -25 %</div>", ("bis zu 25 % auf Bier", None, None)),
        ("25&nbsp;% auf österreichisches Bier", ("bis zu 25 % auf Bier", None, None)),
        ("50% auf alle Zipfer-Biere", ("bis zu 50 % auf alle Zipfer-Biere", None, None)),
        ("Bis zu 20 % auf das gesamte Gösser Bier 3.12. – 9.12.", ("bis zu 20 % auf alle Gösser-Biere", "2026-12-03", "2026-12-09")),
    ],
)
def test_text_discounts_found(text, expected):
    from custom_components.bieralarm.sources import promos

    found = promos.find(promos.html_text(text), "penny", "x", 2026)
    assert [(p.title, p.valid_from, p.valid_to) for p in found] == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "-25 % Gösser Märzen 0,5 l",  # one product
        "25 % auf Wein, Schaumwein & Spirituosen",
        "20 % auf alles außer Bier",
        "Bier 0,5 l 1,29 € statt 1,49 €",
        "100 % österreichisches Bier",
        "-2 % auf Bier",  # too small to be a real discount on everything
    ],
)
def test_text_discounts_not_found(text):
    from custom_components.bieralarm.sources import promos

    assert promos.find(promos.html_text(text), "penny", "x", 2026) == []


def test_extra_leaflets_https_only():
    from bieralarm.models import extra_leaflet_urls

    good, bad = extra_leaflet_urls("https://a.at/x.pdf\nhttp://b.at/y.pdf, ftp://c , HTTPS://d.at/z.pdf")
    assert good == ["https://a.at/x.pdf", "HTTPS://d.at/z.pdf"]
    assert bad == ["http://b.at/y.pdf", "ftp://c"]
    assert extra_leaflet_urls("") == ([], [])


def test_pdf_page_limit():
    pdf = (FIXTURES / "billa_kw47_bier.pdf").read_bytes()
    assert pdf_layout.parse(pdf, "billa", "x", 2026)
    assert pdf_layout.parse(pdf, "billa", "x", 2026, max_pages=0) == []
