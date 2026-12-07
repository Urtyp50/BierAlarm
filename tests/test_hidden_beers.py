"""Hidden beers ('ausblenden') in the apps: out of the list and no alarm, favourite switched off."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android"))

from bieralarm.models import Deal  # noqa: E402
from fetcher import Fetcher  # noqa: E402


def _deal(name: str, crate: float) -> Deal:
    return Deal(store="billa", name=name, price=crate, volume_l=10.0)


def test_hidden_beer_is_left_out_and_never_alarms(tmp_path):
    fetcher = Fetcher(str(tmp_path))
    fetcher.settings["max_crate_price"] = 20
    fetcher.set_favorite("Gösser Naturradler", True)
    radler, urtyp = _deal("Gösser Naturradler Zitrone", 9.9), _deal("Zipfer Urtyp", 14.9)
    assert fetcher.is_match(radler)

    fetcher.set_excluded("Gösser Naturradler", True)
    assert fetcher.excluded == ["Gösser Naturradler"]
    assert fetcher.favorites == []  # a hidden beer is no favourite any more
    assert fetcher.visible([radler, urtyp]) == [urtyp]
    assert not fetcher.is_match(radler)  # not even the price alarm
    assert fetcher.is_match(urtyp)
    assert "Gösser Naturradler" in fetcher.beer_names

    fetcher.set_excluded("Gösser Naturradler", False)
    assert fetcher.visible([radler, urtyp]) == [radler, urtyp]


def test_typed_hidden_beer_keeps_its_entry(tmp_path):
    fetcher = Fetcher(str(tmp_path))
    fetcher.set_excluded("Gambrinus", True)
    assert fetcher.beer_names[-1] == "Gambrinus"
    assert fetcher.visible([_deal("Gambrinus Bier", 9.0)]) == []


def test_other_beers_on_offer_get_an_entry():
    from bieralarm.const import BEERS
    from bieralarm.models import beer_name, extra_beers

    assert beer_name("Stiegl Radler Zitrone naturtrüb 6x 0,5 Liter") == "Stiegl Radler Zitrone naturtrüb"
    assert beer_name("Stiegl 0,0% Tray 6x 0,5 Liter") == "Stiegl 0,0%"
    assert beer_name("Zwettler Stiftsbräu²") == "Zwettler Stiftsbräu"
    deals = [Deal(store="penny", name=n) for n in (
        "Gambrinus Bier", "Zipfer Urtyp", "Stiegl 0,0% Tray 6x 0,5 Liter", "Stiegl 0.0% 0,5 Liter",
    )]
    assert extra_beers(deals, BEERS) == ["Gambrinus Bier", "Stiegl 0,0%"]  # Zipfer Urtyp is in the list


def test_hiding_matches_both_decimal_marks(tmp_path):
    fetcher = Fetcher(str(tmp_path))
    fetcher.set_excluded("Stiegl 0,0%", True)
    assert fetcher.visible([_deal("Stiegl 0.0% 0,5 Liter", 9.0)]) == []


def test_fish_and_socks_are_no_beer():
    from bieralarm.models import looks_like_beer

    assert not looks_like_beer("Aus Aquakultur Österreich. Speisefisch, köstlich in Bierteig oder Salzkruste")
    assert not looks_like_beer("SOX by GIULIA Schladminger Erwachsenen-Wollsocken in Geschenkpackung")
    assert looks_like_beer("Schladminger Märzen")
