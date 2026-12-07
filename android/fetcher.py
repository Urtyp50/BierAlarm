"""Fetch all stores without Home Assistant (plain urllib), for the Android app.

Uses the same readers as the integration (copied into the package 'bieralarm'
by sync_core.py). PDF leaflets are read once and kept in a JSON cache file.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, datetime
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

from bieralarm.const import (
    BEERS,
    STORE_BILLA,
    STORE_BILLA_PLUS,
    STORE_HOFER,
    STORE_INTERSPAR,
    STORE_LIDL,
    STORE_MPREIS,
    STORE_NAMES,
    STORE_PENNY,
    USER_AGENT,
)
from bieralarm.models import Deal, Promo, extra_beers, group_promos, matches_brand, promo_days
from bieralarm.sources import billa, hofer, interspar, lidl, mpreis, nearby, pdf_layout, penny
from bieralarm.sources import promos as text_promos

TIMEOUT = 30
try:  # Android's Python has no system CA store: use certifi's
    import certifi

    _SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    _SSL = ssl.create_default_context()
ALL_STORES = [STORE_PENNY, STORE_LIDL, STORE_MPREIS, STORE_BILLA, STORE_BILLA_PLUS, STORE_INTERSPAR, STORE_HOFER]

DEFAULT_SETTINGS = {
    "stores": [STORE_PENNY, STORE_LIDL, STORE_BILLA, STORE_BILLA_PLUS, STORE_INTERSPAR, STORE_HOFER],
    "lidl_region": "1",
    "region": "Wien",
    "favorites": "",
    "excluded": "",  # hidden beers: not in the list, no best price, no alarm
    "max_crate_price": 0,
    "radius_km": 0,
    "home": None,  # {"lat", "lon", "address", "source": "device" | "address"}
    "use_location": True,  # start point = current position of the phone
}
MOVE_KM = 0.3  # a new device position counts only after moving this far
NEARBY_MAX_AGE_DAYS = 7
GEOCODE_URL = "https://nominatim.openstreetmap.org/search"
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"


# HOFER's and INTERSPAR's Christmas catalogs reach 140-185 MB (Dec 2026); far bigger is no leaflet.
MAX_PDF_BYTES = 300_000_000
MAX_PAGE_BYTES = 15_000_000


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but never from https to plain http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        if req.full_url.startswith("https://") and not newurl.startswith("https://"):
            raise urllib.error.URLError(f"Weiterleitung auf unverschlüsselte Adresse abgelehnt: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnly, urllib.request.HTTPSHandler(context=_SSL))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None


def _request(
    url: str, data: bytes | None = None, referer: str | None = None, agent: str = USER_AGENT
) -> urllib.request.Request:
    headers = {
        "User-Agent": agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de-AT,de;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    return urllib.request.Request(url, data=data, headers=headers)


def get(
    url: str, *, binary: bool = False, agent: str = USER_AGENT, data: bytes | None = None, timeout: float | None = None
) -> str | bytes:
    """Download a page or file, with a size limit and no https -> http downgrade on redirects."""
    req = _request(url, data=data, agent=agent)
    limit = MAX_PDF_BYTES if binary else MAX_PAGE_BYTES
    with _OPENER.open(req, timeout=timeout or TIMEOUT * (16 if binary else 1)) as resp:
        if int(resp.headers.get("Content-Length") or 0) > limit:
            raise RuntimeError(f"Datei zu groß ({resp.headers.get('Content-Length')} Bytes)")
        body = resp.read(limit + 1)
        charset = resp.headers.get_content_charset() or "utf-8"
    if len(body) > limit:
        raise RuntimeError(f"Datei zu groß (über {limit // 1_000_000} MB)")
    return body if binary else body.decode(charset, errors="replace")


class Fetcher:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.cache_path = os.path.join(data_dir, "cache.json")
        self.settings_path = os.path.join(data_dir, "settings.json")
        self.cache = self._load(
            self.cache_path,
            {"leaflets": {}, "notified": [], "deals": [], "updated": None, "images": {}, "nearby": None, "errors": {}},
        )
        self.files_dir = os.path.join(data_dir, "files")
        os.makedirs(self.files_dir, exist_ok=True)
        self.settings = {**DEFAULT_SETTINGS, **self._load(self.settings_path, {})}

    # ------------------------------------------------------------------ storage
    @staticmethod
    def _load(path: str, default: dict) -> dict:
        try:
            with open(path, encoding="utf-8") as f:
                return {**default, **json.load(f)}
        except (OSError, ValueError):
            return dict(default)

    def _save(self, path: str, data: dict) -> None:
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)

    def distance(self, store: str) -> float | None:
        """Distance to the nearest branch of this store, if the radius is on."""
        branches = ((self.cache.get("nearby") or {}).get("stores") or {}).get(store) if self.home and self.radius_km else None
        return branches[0]["distance_km"] if branches else None

    def branches(self) -> list[dict]:
        if not (self.home and self.radius_km):
            return []
        found = (self.cache.get("nearby") or {}).get("stores") or {}
        return [{**b, "store": s} for s, items in found.items() for b in items if s in self.settings.get("stores", [])]

    def save_settings(self) -> None:
        self._save(self.settings_path, self.settings)

    # ------------------------------------------------------------------- alarm
    @property
    def favorites(self) -> list[str]:
        return [b.strip() for b in (self.settings.get("favorites") or "").split(",") if b.strip()]

    def is_favorite(self, deal: Deal) -> bool:
        return bool(self.favorites) and matches_brand(deal, self.favorites)

    @property
    def excluded(self) -> list[str]:
        return [b.strip() for b in (self.settings.get("excluded") or "").split(",") if b.strip()]

    def is_excluded(self, deal: Deal) -> bool:
        return bool(self.excluded) and matches_brand(deal, self.excluded)

    def visible(self, deals: list[Deal]) -> list[Deal]:
        """The deals without the hidden beers."""
        return [d for d in deals if not self.is_excluded(d)]

    def set_excluded(self, beer: str, on: bool) -> None:
        beers = [b for b in self.excluded if b.lower() != beer.lower()]
        if on:
            beers.append(beer)
            self.settings["favorites"] = ", ".join(b for b in self.favorites if b.lower() != beer.lower())
        self.settings["excluded"] = ", ".join(beers)
        self.save_settings()

    def is_match(self, deal: Deal) -> bool:
        if self.is_excluded(deal):
            return False
        limit = float(self.settings.get("max_crate_price") or 0)
        if self.is_favorite(deal):
            return True
        return bool(limit and deal.price_per_crate is not None and deal.price_per_crate <= limit)

    def set_favorite(self, beer: str, on: bool) -> None:
        brands = [b for b in self.favorites if b.lower() != beer.lower()]
        if on:
            brands.append(beer)
        self.settings["favorites"] = ", ".join(brands)
        self.save_settings()

    @property
    def beer_names(self) -> list[str]:
        """Known beers, the user's own entries and every other beer on offer (like the switches in Home Assistant)."""
        names = list(BEERS)
        for beer in self.favorites + self.excluded + extra_beers(self.cached_deals(), BEERS):
            if beer.lower() not in {n.lower() for n in names}:
                names.append(beer)
        return names

    def beer_image(self, beer: str) -> str | None:
        return (self.cache.get("images") or {}).get(beer.lower())

    def deals_for(self, beer: str, deals: list[Deal]) -> int:
        return sum(1 for d in deals if matches_brand(d, [beer]))

    # ------------------------------------------------------------------ nearby
    @property
    def radius_km(self) -> float:
        return float(self.settings.get("radius_km") or 0)

    @property
    def home(self) -> dict | None:
        home = self.settings.get("home")
        return home if home and "lat" in home else None

    def geocode(self, query: str) -> dict:
        """Address or postcode -> {"lat", "lon", "address"} via OpenStreetMap (Nominatim)."""
        params = urllib.parse.urlencode(
            {"format": "jsonv2", "q": query, "countrycodes": "at", "limit": 1, "addressdetails": 1, "accept-language": "de"}
        )
        found = json.loads(get(f"{GEOCODE_URL}?{params}", agent=nearby.USER_AGENT))
        if not found:
            raise RuntimeError(f"„{query}“ nicht gefunden")
        hit = found[0]
        return {
            "lat": round(float(hit["lat"]), 5),
            "lon": round(float(hit["lon"]), 5),
            "address": nearby.parse_address(hit) or query,
            "source": "address",
        }

    def set_device_location(self, lat: float, lon: float) -> bool:
        """Use the phone's position as start point. True if it changed (then reload)."""
        if not self.settings.get("use_location", True):
            return False
        home = self.home
        if home and home.get("source") == "device" and nearby.distance_km(home["lat"], home["lon"], lat, lon) < MOVE_KM:
            return False
        # Rounded to about 100 m, like the integration: OpenStreetMap never gets the exact position.
        lat, lon = round(lat, 3), round(lon, 3)
        address = None
        try:
            params = urllib.parse.urlencode(nearby.reverse_params(lat, lon))
            address = nearby.parse_address(json.loads(get(f"{nearby.REVERSE_URL}?{params}", agent=nearby.USER_AGENT)))
        except Exception:  # noqa: BLE001 - the address is only a label
            pass
        first = not home
        self.settings["home"] = {"lat": lat, "lon": lon, "address": address or "Aktueller Standort", "source": "device"}
        if first and not self.settings.get("radius_km"):
            self.settings["radius_km"] = 5
        self.save_settings()
        return True

    def nearby_branches(self) -> dict[str, list[dict]] | None:
        """Branches within the radius per store (None = radius off or no start point)."""
        home, radius = self.home, self.radius_km
        if not home or radius <= 0:
            return None
        stores = [s for s in ALL_STORES if s in nearby.WIKIDATA]
        key = f"{home['lat']:.5f},{home['lon']:.5f},{radius},{','.join(stores)}"
        cached = self.cache.get("nearby") or {}
        age_ok = cached.get("fetched", "") >= date.fromordinal(date.today().toordinal() - NEARBY_MAX_AGE_DAYS).isoformat()
        if cached.get("key") == key and age_ok:
            return cached["stores"]
        query = nearby.build_query(home["lat"], home["lon"], radius, stores)
        last: Exception | None = None
        for url in nearby.URLS:
            try:
                raw = get(url, agent=nearby.USER_AGENT, data=urllib.parse.urlencode({"data": query}).encode(), timeout=90)
                result = nearby.parse(json.loads(raw), home["lat"], home["lon"], radius)
                break
            except Exception as err:  # noqa: BLE001 - try the mirror
                last = err
        else:
            if cached.get("stores") is not None:
                return cached["stores"]
            raise RuntimeError(f"OpenStreetMap: {_describe(last)}")
        self.cache["nearby"] = {"key": key, "fetched": date.today().isoformat(), "stores": result}
        self._save(self.cache_path, self.cache)
        return result

    def file(self, url: str, agent: str = USER_AGENT) -> str:
        """Download a picture or map tile once and return the local path."""
        import hashlib  # noqa: PLC0415

        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1][:5] or ".img"
        path = os.path.join(self.files_dir, hashlib.sha1(url.encode()).hexdigest() + ext)
        if not os.path.exists(path):
            body = get(url, binary=True, agent=agent)
            with open(path + ".tmp", "wb") as f:
                f.write(body)
            os.replace(path + ".tmp", path)
        return path

    def tile(self, z: int, x: int, y: int) -> str:
        return self.file(TILE_URL.format(z=z, x=x, y=y), agent=nearby.USER_AGENT)

    def _remember_images(self, deals: list[Deal]) -> None:
        """One product photo per beer, kept after the offer has ended (like the integration)."""
        images = self.cache.setdefault("images", {})
        for beer in self.beer_names:
            radler = "radler" in beer.lower()
            for deal in deals:
                if (
                    deal.image and deal.image.startswith("https")
                    and ("radler" in deal.title.lower()) == radler
                    and matches_brand(deal, [beer])
                ):
                    images[beer.lower()] = deal.image
                    break

    def cached_deals(self) -> list[Deal]:
        return [Deal(**d) for d in self.cache.get("deals", [])]

    # ------------------------------------------------------------------- fetch
    def promos(self) -> list[Promo]:
        """Discounts on all beer ('bis zu 25 % auf Bier') that are still running."""
        today = date.today().isoformat()
        return [p for p in (Promo(**x) for x in self.cache.get("promos", [])) if not p.valid_to or p.valid_to >= today]

    def refresh(self) -> tuple[list[Deal], dict[str, str], list[Deal]]:
        """Return (deals, errors per store, new alarm deals); new discounts are in self.new_promos."""
        self._found_promos: dict[str, list[Promo]] = {}
        self.new_promos: list[Promo] = []
        stores = [s for s in self.settings.get("stores", []) if s in ALL_STORES]
        errors: dict[str, str] = {}
        try:
            branches = self.nearby_branches()
        except Exception as err:  # noqa: BLE001 - without locations, show all stores
            errors["umkreis"] = _describe(err)
            branches = None
        self.out_of_range = []
        if branches is not None:
            self.out_of_range = [s for s in stores if s in nearby.WIKIDATA and not branches.get(s)]
            stores = [s for s in stores if s not in self.out_of_range]
        jobs = {}
        if STORE_PENNY in stores:
            jobs[STORE_PENNY] = lambda: penny.parse(self._shop_page(penny.URL, STORE_PENNY))
        if STORE_LIDL in stores:
            jobs[STORE_LIDL] = lambda: lidl.parse(self._shop_page(lidl.URL, STORE_LIDL), str(self.settings.get("lidl_region", "1")))
        if STORE_MPREIS in stores:
            jobs[STORE_MPREIS] = lambda: mpreis.parse(self._shop_page(mpreis.URL, STORE_MPREIS))
        if STORE_BILLA in stores or STORE_BILLA_PLUS in stores:
            jobs["billa"] = lambda: self._billa(stores)
        if STORE_INTERSPAR in stores:
            jobs[STORE_INTERSPAR] = self._interspar
        if STORE_HOFER in stores:
            jobs[STORE_HOFER] = self._hofer

        old = {d.id: d for d in self.cached_deals()}
        deals: dict[str, Deal] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {name: pool.submit(job) for name, job in jobs.items()}
            for name, future in futures.items():
                try:
                    for deal in future.result():
                        deals[deal.id] = deal
                except Exception as err:  # noqa: BLE001 - one store failing must not stop the others
                    errors[name] = _describe(err)
                    owned = {STORE_BILLA, STORE_BILLA_PLUS} if name == "billa" else {name}
                    deals.update({i: d for i, d in old.items() if d.store in owned})
        today = date.today().isoformat()
        result = [d for d in deals.values() if d.store in stores and (not d.valid_to or d.valid_to >= today)]
        result.sort(key=lambda d: (d.price_per_crate is None, d.price_per_crate or 0, d.price or 0))

        notified = set(self.cache.get("notified", []))
        new = [d for d in result if self.is_match(d) and d.id not in notified]
        promos = {p.id: p for found in self._found_promos.values() for p in found if p.store in stores}
        for name in errors:  # keep the discounts of a store that failed this time
            owned = {STORE_BILLA, STORE_BILLA_PLUS} if name == "billa" else {name}
            promos.update({p.id: p for p in self.promos() if p.store in owned})
        promos = {i: p for i, p in promos.items() if not p.valid_to or p.valid_to >= today}
        if self.favorites or float(self.settings.get("max_crate_price") or 0):
            self.new_promos = [p for p in promos.values() if p.id not in notified]
        self.cache["promos"] = [_promo_fields(p) for p in promos.values()]
        self.cache["notified"] = sorted(notified | {d.id for d in new} | {p.id for p in self.new_promos})[-500:]
        self.cache["deals"] = [_fields(d) for d in result]
        self.cache["errors"] = errors
        self.cache["out_of_range"] = self.out_of_range
        self.cache["updated"] = datetime.now().isoformat(timespec="minutes")
        self._remember_images(result)
        self._prune()
        self._save(self.cache_path, self.cache)
        return result, errors, new

    def _pdf(self, key: str, store: str, download) -> list[Deal]:  # noqa: ANN001
        cached = self.cache["leaflets"].get(key)
        if cached and cached.get("parser") == pdf_layout.VERSION:
            self._found_promos[key] = [Promo(**p) for p in cached.get("promos", [])]
            return [Deal(**d) for d in cached["deals"]]
        deals, promos = pdf_layout.parse_all(download(), store, key, date.today().year)
        self._found_promos[key] = promos
        self.cache["leaflets"][key] = {"fetched": date.today().isoformat(), "parser": pdf_layout.VERSION,
                                       "deals": [_fields(d) for d in deals],
                                       "promos": [_promo_fields(p) for p in promos]}
        return deals

    def _billa(self, stores: list[str]) -> list[Deal]:
        found = billa.find_leaflets(get(billa.URL), self.settings.get("region", "Wien"))
        deals: list[Deal] = []
        for store, url in found.items():
            if store in stores:
                deals.extend(self._pdf(url, store, lambda url=url: get(url, binary=True)))
        if not found:
            raise RuntimeError("kein PDF-Flugblatt auf billa.at gefunden")
        return deals

    def _interspar(self) -> list[Deal]:
        for flipbook in interspar.flipbook_urls(self.settings.get("region", "Wien"), date.today()):
            if flipbook not in self.cache["leaflets"]:
                try:
                    get(flipbook)
                except urllib.error.HTTPError as err:
                    if err.code == 404:
                        continue
                    raise
            return self._pdf(flipbook, STORE_INTERSPAR, lambda flipbook=flipbook: _interspar_pdf(flipbook))
        raise RuntimeError("kein Flugblatt auf flugblatt.interspar.at gefunden")

    def _shop_page(self, url: str, store: str) -> str:
        """A shop page; '25 % auf alle Biere' on it becomes a banner."""
        page = get(url)
        self._found_promos[url] = text_promos.find(text_promos.html_text(page), store, url, date.today().year)
        return page

    def _hofer(self) -> list[Deal]:
        deals: dict[str, Deal] = {}
        found = False
        for flipbook in hofer.flipbook_urls(date.today()):
            cached = self.cache["leaflets"].get(flipbook)
            if cached and cached.get("parser") == hofer.VERSION:
                found = True
                read = [Deal(**d) for d in cached["deals"]]
                self._found_promos[flipbook] = [Promo(**p) for p in cached.get("promos", [])]
            else:
                try:
                    html = get(flipbook)
                except urllib.error.HTTPError as err:
                    if err.code == 404:
                        continue
                    raise
                found = True
                read = []
                year = date.today().year
                spreads = json.loads(get(f"{flipbook}spreads.json"))
                found_promos = {p.id: p for p in hofer.text_discounts(spreads, flipbook, year)}
                pages = hofer.beer_pages(spreads)
                pdf_url = hofer.find_pdf(html)
                if pages and pdf_url:  # the PDF only when there is beer in it
                    read, pdf_promos = hofer.parse_all(get(pdf_url, binary=True), flipbook, year, pages)
                    found_promos.update({p.id: p for p in pdf_promos if p.id not in found_promos})
                self._found_promos[flipbook] = list(found_promos.values())
                self.cache["leaflets"][flipbook] = {"fetched": date.today().isoformat(), "parser": hofer.VERSION,
                                                    "deals": [_fields(d) for d in read],
                                                    "promos": [_promo_fields(p) for p in found_promos.values()]}
            for deal in read:
                deals.setdefault(deal.id, deal)
        if not found:
            raise RuntimeError("kein Katalog auf katalog.hofer.at gefunden")
        return list(deals.values())

    def _prune(self) -> None:
        """Forget leaflets after 3 weeks."""
        cutoff = date.fromordinal(date.today().toordinal() - 21).isoformat()
        self.cache["leaflets"] = {k: v for k, v in self.cache["leaflets"].items() if v.get("fetched", "") >= cutoff}


def _interspar_pdf(flipbook: str) -> bytes:
    """POST GetPDF.ashx answers with a redirect to the PDF file."""
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_SSL))
    data = urllib.parse.urlencode({"pageNumbers": ""}).encode()
    try:
        opener.open(_request(interspar.pdf_endpoint(flipbook), data=data, referer=flipbook), timeout=TIMEOUT)
    except urllib.error.HTTPError as err:
        location = err.headers.get("Location")
        if err.code in (301, 302, 303, 307) and location:
            location = urllib.parse.urljoin(interspar.pdf_endpoint(flipbook), location)
            if not location.startswith("https://"):
                raise RuntimeError("INTERSPAR: PDF-Link ist nicht https, abgelehnt") from None
            return get(location, binary=True)
        raise
    raise RuntimeError("PDF-Download nicht verfügbar")


def _promo_fields(promo: Promo) -> dict:
    data = promo.as_dict()
    data.pop("id", None)
    data.pop("title", None)
    return data


def promo_text(group: list[Promo]) -> tuple[str, str]:
    """('BILLA & BILLA PLUS: bis zu 25 % auf Bier', 'Fr. 4.12. und Sa. 5.12. · Ausgenommen: Pfand ...')."""
    first = group[0]
    head = f"{' & '.join(store_name(p.store) for p in group)}: {first.title}"
    return head, " · ".join(x for x in (promo_days(first.valid_from, first.valid_to), first.note) if x)


def _fields(deal: Deal) -> dict:
    return {k: v for k, v in asdict(deal).items()}


def _describe(err: Exception) -> str:
    if isinstance(err, urllib.error.HTTPError):
        return f"HTTP {err.code}"
    if isinstance(err, urllib.error.URLError):
        return f"keine Verbindung ({err.reason})"
    return str(err) or type(err).__name__


def store_name(store: str) -> str:
    return STORE_NAMES.get(store, store)
