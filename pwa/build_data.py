"""Data files for the BierAlarm web app (PWA): one JSON file per region.

Runs in GitHub Actions with the same readers as the integration and the apps
(android/fetcher.py). Browsers cannot read the supermarket pages and PDFs themselves
(other sites do not allow it), so the web app only loads these files.

    python android/sync_core.py
    python pwa/build_data.py <out-dir> [<cache-dir>]
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "android"))

from fetcher import ALL_STORES, Fetcher, store_name  # noqa: E402
from bieralarm.const import BEERS, BILLA_REGIONS  # noqa: E402
from bieralarm.models import extra_beers  # noqa: E402

logging.getLogger("pypdf").setLevel(logging.ERROR)

# Lidl prints three regional leaflets
LIDL_REGION = {
    "Wien": "1", "Niederösterreich": "1", "Burgenland": "1",
    "Oberösterreich": "2", "Salzburg": "2", "Tirol": "2", "Vorarlberg": "2",
    "Steiermark": "3", "Kärnten": "3",
}


def slug(region: str) -> str:
    return region.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace(" ", "-")


def version() -> str:
    """One version number for the integration, the apps and the web app (from manifest.json)."""
    with open(os.path.join(HERE, "..", "custom_components", "bieralarm", "manifest.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def build(out_dir: str, cache_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    # One cache for all regions: a leaflet that is the same everywhere (HOFER, PENNY) is read once.
    fetcher = Fetcher(cache_dir)
    summary = {}
    for region in BILLA_REGIONS:
        fetcher.settings.update(
            stores=list(ALL_STORES), region=region, lidl_region=LIDL_REGION[region],
            radius_km=0, home=None, use_location=False, favorites="", max_crate_price=0,
        )
        # A store that fails keeps its last deals: those of this region, not of the region read before.
        last = fetcher.cache.setdefault("by_region", {}).get(region) or {}
        fetcher.cache["deals"], fetcher.cache["promos"] = last.get("deals", []), last.get("promos", [])
        deals, errors, _new = fetcher.refresh()
        fetcher.cache["by_region"][region] = {"deals": fetcher.cache["deals"], "promos": fetcher.cache["promos"]}
        fetcher._save(fetcher.cache_path, fetcher.cache)
        images = {beer: fetcher.beer_image(beer) for beer in BEERS if fetcher.beer_image(beer)}
        data = {
            "region": region,
            "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
            "stores": {s: store_name(s) for s in ALL_STORES},
            "errors": {("BILLA" if k == "billa" else store_name(k)): v for k, v in errors.items()},
            "deals": [{**d.as_dict(), "store_id": d.store, "store": store_name(d.store)} for d in deals],
            "promos": [{**p.as_dict(), "store_id": p.store, "store": store_name(p.store)} for p in fetcher.promos()],
            "beers": BEERS,
            "extra_beers": extra_beers(deals, BEERS),  # other beers on offer: they can be hidden too
            "images": images,
        }
        with open(os.path.join(out_dir, f"{slug(region)}.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        summary[region] = {"deals": len(deals), "promos": len(data["promos"]), "errors": list(data["errors"])}
        print(f"{region}: {len(deals)} Aktionen, {len(data['promos'])} Rabatte, Fehler: {list(data['errors']) or '-'}")
    with open(os.path.join(out_dir, "regions.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version(), "regions": [{"name": r, "file": f"{slug(r)}.json"} for r in BILLA_REGIONS]},
                  f, ensure_ascii=False)
    return summary


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "site", "data")
    cache = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, ".cache")
    build(out, cache)
