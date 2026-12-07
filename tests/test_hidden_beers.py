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
