"""Fetch all sources, analyse leaflets, and announce new deals."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import date, datetime
import logging
import re
from typing import Any

import aiohttp
from yarl import URL

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util, slugify

from .const import (
    AI_STORES,
    BEERS,
    CONF_AI_TASK_ENTITY,
    CONF_BILLA_REGION,
    CONF_EXTRA_LEAFLETS,
    CONF_EXCLUDED_BEERS,
    CONF_FAVORITE_BRANDS,
    CONF_LIDL_REGION,
    CONF_MAX_PRICE_PER_LITER,
    CONF_NOTIFY_ENTITY,
    CONF_RADIUS_KM,
    CONF_STORES,
    DEFAULT_BILLA_REGION,
    DEFAULT_LIDL_REGION,
    DEFAULT_STORES,
    DOMAIN,
    EVENT_NEW_DEAL,
    EVENT_NEW_PROMO,
    NEARBY_MAX_AGE,
    REQUEST_TIMEOUT,
    STORAGE_KEY,
    STORAGE_VERSION,
    STORE_HOFER,
    STORE_INTERSPAR,
    STORE_LIDL,
    STORE_MPREIS,
    STORE_NAMES,
    STORE_PENNY,
    UPDATE_INTERVAL,
    USER_AGENT,
)
from .models import Deal, Promo, extra_beers, extra_leaflet_urls, group_promos, matches_brand, promo_days
from .sources import billa, hofer, interspar, leaflet, lidl, mpreis, nearby, pdf_layout, penny, promos as text_promos

_LOGGER = logging.getLogger(__name__)

STORE_CUSTOM = "custom"
_JOB_STORES = {"billa": AI_STORES}
# HOFER's and INTERSPAR's Christmas catalogs reach 140-185 MB (Dec 2026); far bigger is no leaflet.
MAX_PDF_BYTES = 300_000_000
MAX_PAGE_BYTES = 15_000_000
# Own leaflets come from any https address: a smaller limit, so a hostile PDF cannot hog Home Assistant.
MAX_CUSTOM_PDF_BYTES = 30_000_000
MAX_CUSTOM_PDF_PAGES = 80


@dataclass
class BierData:
    deals: list[Deal] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    updated: datetime | None = None
    matches: list[str] = field(default_factory=list)
    # store -> branches within the radius (None = no radius set or unknown)
    nearby: dict[str, list[dict]] | None = None
    out_of_range: list[str] = field(default_factory=list)
    home_address: str | None = None
    # discounts on all beer, e.g. 'bis zu 25 % auf Bier' on Friday and Saturday
    promos: list[Promo] = field(default_factory=list)


class BierAlarmCoordinator(DataUpdateCoordinator[BierData]):
    """Coordinates fetching for one BierAlarm config entry."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self._session = async_get_clientsession(hass)
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}"
        )
        self._cache: dict[str, Any] = {}

    # ---------------------------------------------------------------- options
    @property
    def opts(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    @property
    def stores(self) -> list[str]:
        return list(self.opts.get(CONF_STORES, DEFAULT_STORES))

    @property
    def favorite_brands(self) -> list[str]:
        raw = self.opts.get(CONF_FAVORITE_BRANDS) or ""
        return [b.strip() for b in raw.split(",") if b.strip()]

    @property
    def brand_names(self) -> list[str]:
        """Beers that get a switch: the fixed list, typed favourites and hidden beers,
        and every other beer on offer ('Gambrinus Bier'), so each one can be hidden."""
        names = list(BEERS)
        seen = {slugify(n) for n in names}
        for beer in self.favorite_brands + self.excluded_beers + extra_beers(self._all_deals, BEERS):
            if slugify(beer) not in seen:  # one switch per entity id
                seen.add(slugify(beer))
                names.append(beer)
        return names

    def beer_image(self, beer: str) -> str | None:
        """Product photo of this beer from the latest deal that showed it."""
        return (self._cache.get("images") or {}).get(beer.lower())

    def _remember_images(self, deals: list[Deal]) -> None:
        """Keep one product photo per beer, also after the offer has ended."""
        images: dict[str, str] = self._cache.setdefault("images", {})
        for beer in self.brand_names:
            radler = "radler" in beer.lower()
            for deal in deals:
                if (
                    deal.image
                    and deal.image.startswith("https://")
                    and ("radler" in deal.title.lower()) == radler
                    and matches_brand(deal, [beer])
                ):
                    images[beer.lower()] = deal.image
                    break

    def favorite_options(self, brand: str, on: bool) -> dict[str, Any]:
        """Options with `brand` added to or removed from the favourite brands."""
        brands = [b for b in self.favorite_brands if b.lower() != brand.lower()]
        if on:
            brands.append(brand)
        return {**self.config_entry.options, CONF_FAVORITE_BRANDS: ", ".join(brands)}

    @property
    def excluded_beers(self) -> list[str]:
        """Beers the user hid ('Gösser Naturradler'): left out of the list, best prices and alarms."""
        raw = self.opts.get(CONF_EXCLUDED_BEERS) or ""
        return [b.strip() for b in raw.split(",") if b.strip()]

    def is_excluded(self, deal: Deal) -> bool:
        beers = self.excluded_beers
        return bool(beers) and matches_brand(deal, beers)

    def excluded_options(self, beer: str, on: bool) -> dict[str, Any]:
        """Options with `beer` hidden or shown again; a hidden beer is no favourite any more."""
        beers = [b for b in self.excluded_beers if b.lower() != beer.lower()]
        options = dict(self.config_entry.options)
        if on:
            beers.append(beer)
            options = self.favorite_options(beer, False)
        return {**options, CONF_EXCLUDED_BEERS: ", ".join(beers)}

    async def async_rematch(self) -> None:
        """Favourite or hidden beers changed: re-evaluate without fetching again."""
        if self.data is None:
            return
        self.data.deals = [d for d in self._all_deals if not self.is_excluded(d)]
        self.data.matches = [d.id for d in self.data.deals if self.is_match(d)]
        await self._announce(self.data)
        await self._store.async_save(self._cache)
        self.async_update_listeners()

    @property
    def radius_km(self) -> float | None:
        value = self.opts.get(CONF_RADIUS_KM)
        return float(value) if value else None

    def stores_in_range(self, data: BierData) -> list[str]:
        """Configured stores, minus chains without a branch within the radius."""
        if data.nearby is None:
            return self.stores
        return [s for s in self.stores if s not in nearby.WIKIDATA or data.nearby.get(s)]

    def distance(self, store: str) -> float | None:
        """Distance to the nearest branch of a store, if known."""
        branches = (self.data.nearby or {}).get(store) if self.data else None
        return branches[0]["distance_km"] if branches else None

    @property
    def max_price_per_liter(self) -> float | None:
        value = self.opts.get(CONF_MAX_PRICE_PER_LITER)
        return float(value) if value else None

    # ----------------------------------------------------------------- update
    async def async_load_cache(self) -> None:
        self._cache = await self._store.async_load() or {}
        self._cache.setdefault("leaflets", {})
        self._cache.setdefault("notified", [])

    async def _async_update_data(self) -> BierData:
        data = BierData()
        self._promos: dict[str, list[Promo]] = {}  # per leaflet URL, filled while the PDFs are read
        # every deal of the last fetch, also the hidden beers: unhiding one needs no new download
        self._all_deals: list[Deal] = []
        if self.radius_km:
            try:
                data.nearby = await self._nearby()
            except Exception as err:  # noqa: BLE001 - without locations, show all stores
                _LOGGER.warning("BierAlarm: store locations failed: %s", err)
                data.errors["umkreis"] = f"Filialen im Umkreis nicht abrufbar: {err}"
                data.nearby = (self._cache.get("nearby") or {}).get("stores")
            data.home_address = await self._home_address()
        stores = self.stores_in_range(data)
        data.out_of_range = [s for s in self.stores if s not in stores]
        jobs: dict[str, Any] = {}
        if STORE_PENNY in stores:
            jobs[STORE_PENNY] = self._fetch_penny()
        if STORE_LIDL in stores:
            jobs[STORE_LIDL] = self._fetch_lidl()
        if STORE_MPREIS in stores:
            jobs[STORE_MPREIS] = self._fetch_mpreis()
        if any(s in stores for s in AI_STORES):
            jobs["billa"] = self._fetch_billa()
        if STORE_INTERSPAR in stores:
            jobs[STORE_INTERSPAR] = self._fetch_interspar()
        if STORE_HOFER in stores:
            jobs[STORE_HOFER] = self._fetch_hofer()
        if self._extra_leaflets():
            jobs[STORE_CUSTOM] = self._fetch_extra()
        rejected = extra_leaflet_urls(self.opts.get(CONF_EXTRA_LEAFLETS) or "")[1]
        if rejected:
            data.errors["Eigene Flugblätter"] = "Nur https://-Links erlaubt, ignoriert: " + ", ".join(rejected)[:200]

        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
        for name, result in zip(jobs, results, strict=True):
            if isinstance(result, Exception):
                _LOGGER.warning("BierAlarm: %s failed: %s", name, result)
                data.errors[name] = str(result) or type(result).__name__
                # Keep showing what we had for this source until it works again.
                if self.data:
                    owned = _JOB_STORES.get(name, {name})
                    data.deals.extend(d for d in self._all_deals if d.store in owned)
                    data.promos.extend(p for p in self.data.promos if p.store in owned)
            else:
                data.deals.extend(result)
        data.promos.extend(p for promos in self._promos.values() for p in promos)
        # BILLA and BILLA PLUS come from one job: drop the one that is out of range.
        data.deals = [d for d in data.deals if d.store not in data.out_of_range]

        if jobs and len(set(data.errors) & set(jobs)) == len(jobs) and self.data is None:
            raise UpdateFailed(f"Alle Quellen fehlgeschlagen: {data.errors}")

        today = _today()
        data.deals = [d for d in data.deals if not d.valid_to or d.valid_to >= today]
        promos = {p.id: p for p in data.promos if p.store not in data.out_of_range and (not p.valid_to or p.valid_to >= today)}
        data.promos = sorted(promos.values(), key=lambda p: (p.valid_from or "", p.store))
        data.deals.sort(key=lambda d: (d.price_per_liter is None, d.price_per_liter or 0, d.price or 0))
        data.updated = dt_util.utcnow()
        self._all_deals = data.deals
        self._remember_images(data.deals)
        data.deals = [d for d in data.deals if not self.is_excluded(d)]
        data.matches = [d.id for d in data.deals if self.is_match(d)]
        await self._announce(data)
        self._prune_cache()
        await self._store.async_save(self._cache)
        return data

    def is_favorite(self, deal: Deal) -> bool:
        """One of the beers switched on in 'Benachrichtigen bei'."""
        brands = self.favorite_brands
        return bool(brands) and matches_brand(deal, brands)

    def is_match(self, deal: Deal) -> bool:
        """Alarm when a favourite brand is on offer OR the liter price is low enough."""
        brands = self.favorite_brands
        limit = self.max_price_per_liter
        if brands and matches_brand(deal, brands):
            return True
        return bool(
            limit and deal.price_per_liter is not None and deal.price_per_liter <= limit
        )

    # ---------------------------------------------------------------- sources
    async def _home_address(self) -> str | None:
        """Address of the home location, looked up once and cached (shown in the card)."""
        # Rounded to about 100 m: OpenStreetMap does not get the exact home position.
        lat, lon = round(self.hass.config.latitude, 3), round(self.hass.config.longitude, 3)
        key = f"{lat:.3f},{lon:.3f}"
        cached = self._cache.get("home_address") or {}
        if cached.get("key") == key:
            return cached.get("text")
        try:
            async with self._session.get(
                nearby.REVERSE_URL,
                params=nearby.reverse_params(lat, lon),
                headers={"User-Agent": nearby.USER_AGENT},
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                resp.raise_for_status()
                text = nearby.parse_address(await resp.json(content_type=None))
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("BierAlarm: address lookup failed: %s", err)
            return cached.get("text")  # try again next update
        self._cache["home_address"] = {"key": key, "text": text}
        return text

    async def _nearby(self) -> dict[str, list[dict]]:
        lat, lon, radius = self.hass.config.latitude, self.hass.config.longitude, self.radius_km
        key = f"v2,{lat:.5f},{lon:.5f},{radius},{','.join(sorted(self.stores))}"
        cached = self._cache.get("nearby") or {}
        if cached.get("key") == key and (
            dt_util.utcnow() - dt_util.parse_datetime(cached["fetched"]) < NEARBY_MAX_AGE
        ):
            return cached["stores"]
        query = nearby.build_query(lat, lon, radius, self.stores)
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT * 2)
        last_err: Exception | None = None
        for url in nearby.URLS:
            try:
                async with self._session.post(
                    url, data={"data": query}, headers={"User-Agent": nearby.USER_AGENT}, timeout=timeout
                ) as resp:
                    resp.raise_for_status()
                    result = nearby.parse(await resp.json(content_type=None), lat, lon, radius)
                break
            except (aiohttp.ClientError, TimeoutError) as err:
                last_err = err
        else:
            raise UpdateFailed(f"OpenStreetMap: {last_err}")
        self._cache["nearby"] = {"key": key, "fetched": dt_util.utcnow().isoformat(), "stores": result}
        return result

    async def _get(self, url: str, *, binary: bool = False, limit: int | None = None) -> str | bytes:
        """Download a page or PDF, with a size limit and no https -> http downgrade on redirects."""
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT * (16 if binary else 1))
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "de-AT,de;q=0.9",
        }
        async with self._session.get(url, headers=headers, timeout=timeout) as resp:
            if resp.status == 403:
                raise UpdateFailed(f"{_where(url)}: Zugriff verweigert (403)")
            resp.raise_for_status()
            if url.startswith("https://") and resp.url.scheme != "https":
                raise UpdateFailed(f"{_where(url)}: Weiterleitung auf unverschlüsselte Adresse abgelehnt")
            limit = limit or (MAX_PDF_BYTES if binary else MAX_PAGE_BYTES)
            length = getattr(resp, "content_length", None) or 0
            if length > limit:
                raise UpdateFailed(f"{_where(url)}: Datei zu groß ({length} Bytes)")
            body = bytearray()
            async for chunk in resp.content.iter_chunked(1 << 16):
                body.extend(chunk)
                if len(body) > limit:
                    raise UpdateFailed(f"{_where(url)}: Datei zu groß (über {limit // 1_000_000} MB)")
            if binary:
                return bytes(body)
            try:
                encoding = resp.get_encoding()
            except (AttributeError, RuntimeError):  # test mocks; or no charset in the header
                encoding = getattr(resp, "charset", None) or "utf-8"
            return body.decode(encoding, errors="replace")

    def _page_promos(self, page: str, store: str, url: str) -> None:
        """'25 % auf alle Biere' on a shop page (PENNY, Lidl, MPREIS)."""
        self._promos[url] = text_promos.find(text_promos.html_text(page), store, url, dt_util.now().year)

    async def _fetch_penny(self) -> list[Deal]:
        page = await self._get(penny.URL)
        self._page_promos(page, STORE_PENNY, penny.URL)
        return penny.parse(page)

    async def _fetch_lidl(self) -> list[Deal]:
        region = str(self.opts.get(CONF_LIDL_REGION, DEFAULT_LIDL_REGION))
        page = await self._get(lidl.URL)
        self._page_promos(page, STORE_LIDL, lidl.URL)
        return lidl.parse(page, region)

    async def _fetch_mpreis(self) -> list[Deal]:
        page = await self._get(mpreis.URL)
        self._page_promos(page, STORE_MPREIS, mpreis.URL)
        return mpreis.parse(page)

    async def _fetch_billa(self) -> list[Deal]:
        region = self.opts.get(CONF_BILLA_REGION, DEFAULT_BILLA_REGION)
        found = billa.find_leaflets(await self._get(billa.URL), region)
        wanted = {s: u for s, u in found.items() if s in self.stores}
        if not wanted:
            raise UpdateFailed("BILLA: kein PDF-Flugblatt auf billa.at gefunden")
        deals: list[Deal] = []
        for store, url in wanted.items():
            deals.extend(await self._analyse_pdf(store, STORE_NAMES[store], url))
        return deals

    async def _fetch_interspar(self) -> list[Deal]:
        region = self.opts.get(CONF_BILLA_REGION, DEFAULT_BILLA_REGION)
        for flipbook in interspar.flipbook_urls(region, dt_util.now().date()):
            if flipbook in self._cache["leaflets"]:
                # the flip book page is no PDF: a new reader version must download the PDF again
                return await self._analyse_pdf(STORE_INTERSPAR, "INTERSPAR", flipbook, download=self._interspar_pdf)
            try:
                await self._get(flipbook)
            except aiohttp.ClientResponseError as err:
                if err.status == 404:
                    continue  # this week's leaflet is not online yet
                raise
            return await self._analyse_pdf(
                STORE_INTERSPAR, "INTERSPAR", flipbook, download=self._interspar_pdf
            )
        raise UpdateFailed("INTERSPAR: kein Flugblatt auf flugblatt.interspar.at gefunden")

    async def _interspar_pdf(self, flipbook: str) -> bytes:
        """POST GetPDF.ashx answers with a redirect to the PDF (a POST must not follow it)."""
        async with self._session.post(
            interspar.pdf_endpoint(flipbook),
            data={"pageNumbers": ""},
            headers={"User-Agent": USER_AGENT, "Referer": flipbook},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as resp:
            location = resp.headers.get("Location")
            if resp.status not in (301, 302, 303, 307) or not location:
                raise UpdateFailed(f"INTERSPAR: PDF-Download nicht verfügbar ({resp.status})")
            location = str(resp.url.join(URL(location)))
            if not location.startswith("https://"):
                raise UpdateFailed("INTERSPAR: PDF-Link ist nicht https, abgelehnt")
        return await self._get(location, binary=True)

    async def _fetch_hofer(self) -> list[Deal]:
        """Next week's and this week's catalog; each is read once and kept in the cache."""
        deals: dict[str, Deal] = {}
        found = False
        for flipbook in hofer.flipbook_urls(dt_util.now().date()):
            cached = self._cache["leaflets"].get(flipbook)
            if cached is not None and cached.get("parser") == hofer.VERSION:
                found = True
                read = [Deal(**d) for d in cached["deals"]]
                self._promos[flipbook] = [Promo(**p) for p in cached.get("promos", [])]
            else:
                try:
                    html = await self._get(flipbook)
                except aiohttp.ClientResponseError as err:
                    if err.status == 404:
                        continue  # not online yet
                    raise
                found = True
                self._hofer_promos = []
                read = await self._read_hofer(flipbook, html)
                self._promos[flipbook] = self._hofer_promos
                self._cache["leaflets"][flipbook] = {
                    "fetched": dt_util.utcnow().isoformat(),
                    "parser": hofer.VERSION,
                    "deals": [_deal_fields(d) for d in read],
                    "promos": [_promo_fields(p) for p in self._hofer_promos],
                }
            for deal in read:
                deals.setdefault(deal.id, deal)
        if not found:
            raise UpdateFailed("HOFER: kein Katalog auf katalog.hofer.at gefunden")
        return list(deals.values())

    async def _read_hofer(self, flipbook: str, html: str) -> list[Deal]:
        spreads = json.loads(await self._get(f"{flipbook}spreads.json"))
        year = dt_util.now().year
        self._hofer_promos = hofer.text_discounts(spreads, flipbook, year)
        pages = hofer.beer_pages(spreads)
        if not pages:
            return []  # no beer this week: the PDF is not downloaded
        pdf_url = hofer.find_pdf(html)
        if not pdf_url:
            raise UpdateFailed("HOFER: PDF-Link im Katalog nicht gefunden")
        pdf = await self._get(pdf_url, binary=True)
        deals, promos = await self.hass.async_add_executor_job(hofer.parse_all, pdf, flipbook, year, pages)
        known = {p.id for p in self._hofer_promos}
        self._hofer_promos += [p for p in promos if p.id not in known]
        return deals

    def _extra_leaflets(self) -> list[str]:
        raw = self.opts.get(CONF_EXTRA_LEAFLETS) or ""
        # https only: over plain http anyone on the way could swap the PDF (and steer the AI).
        return extra_leaflet_urls(raw)[0]

    async def _fetch_extra(self) -> list[Deal]:
        deals: list[Deal] = []
        for url in self._extra_leaflets():
            label = url.rsplit("/", 1)[-1][:40]
            deals.extend(await self._analyse_pdf(STORE_CUSTOM, label, url, download=self._custom_pdf))
        return deals

    async def _custom_pdf(self, url: str) -> bytes:
        return await self._get(url, binary=True, limit=MAX_CUSTOM_PDF_BYTES)

    async def _analyse_pdf(
        self, store: str, store_name: str, url: str, download: Any = None
    ) -> list[Deal]:
        """Read a PDF leaflet: first from the page layout (no AI), the AI only as a fallback.

        The result is cached per PDF URL, so each leaflet is read once per week.
        """
        cached = self._cache["leaflets"].get(url)
        if cached is not None and cached.get("parser") in (pdf_layout.VERSION, "ai"):
            self._promos[url] = [Promo(**p) for p in cached.get("promos", [])]
            return [Deal(**d) for d in cached["deals"]]
        pdf = await download(url) if download else await self._get(url, binary=True)
        year = dt_util.now().year
        max_pages = MAX_CUSTOM_PDF_PAGES if store == STORE_CUSTOM else None
        deals, promos = await self.hass.async_add_executor_job(pdf_layout.parse_all, pdf, store, url, year, max_pages)
        self._promos[url] = promos
        parser = pdf_layout.VERSION
        ai_entity = self.opts.get(CONF_AI_TASK_ENTITY)
        if not deals and ai_entity:
            text = await self.hass.async_add_executor_job(leaflet.extract_beer_text, pdf, max_pages)
            if text:
                response = await self.hass.services.async_call(
                    "ai_task",
                    "generate_data",
                    {
                        "task_name": f"BierAlarm {store_name}",
                        "entity_id": ai_entity,
                        "instructions": leaflet.build_instructions(store_name, text, year),
                    },
                    blocking=True,
                    return_response=True,
                )
                deals = leaflet.parse_ai_answer((response or {}).get("data"), store, url)
                parser = "ai"
        self._cache["leaflets"][url] = {
            "fetched": dt_util.utcnow().isoformat(),
            "parser": parser,
            "deals": [_deal_fields(d) for d in deals],
            "promos": [_promo_fields(p) for p in promos],
        }
        return deals

    # ----------------------------------------------------------- notification
    async def _announce(self, data: BierData) -> None:
        notified: list[str] = self._cache["notified"]
        new = [d for d in data.deals if d.id in data.matches and d.id not in notified]
        # A discount on all beer concerns everybody who set an alarm (a favourite beer or a price limit).
        alarms_on = bool(self.favorite_brands or self.max_price_per_liter)
        new_promos = [p for p in data.promos if p.id not in notified] if alarms_on else []
        if not new and not new_promos:
            return
        for deal in new:
            self.hass.bus.async_fire(EVENT_NEW_DEAL, deal.as_dict())
        for promo in new_promos:
            self.hass.bus.async_fire(EVENT_NEW_PROMO, {**promo.as_dict(), "store": STORE_NAMES.get(promo.store, promo.store)})
        notified.extend(d.id for d in new)
        notified.extend(p.id for p in new_promos)

        lines = [promo_line(group) for group in group_promos(new_promos)]
        lines += [_line(d, self.is_favorite(d)) for d in new[:10]]
        if len(new) > 10:
            lines.append(f"… und {len(new) - 10} weitere")
        message = "\n".join(lines)
        if new_promos and not new:
            title = "🍺 BierAlarm: Rabatt auf Bier"
        else:
            title = f"🍺 BierAlarm: {len(new)} neue Bieraktion{'en' if len(new) > 1 else ''}"
            if new_promos:
                title += " und Rabatt auf Bier"
        notify_entity = self.opts.get(CONF_NOTIFY_ENTITY)
        try:
            if notify_entity:
                await self.hass.services.async_call(
                    "notify",
                    "send_message",
                    {"entity_id": notify_entity, "title": title, "message": message},
                    blocking=True,
                )
            else:
                await self.hass.services.async_call(
                    "persistent_notification",
                    "create",
                    {"title": title, "message": message, "notification_id": f"{DOMAIN}_new"},
                    blocking=True,
                )
        except Exception as err:  # noqa: BLE001 - a broken notifier must not break updates
            _LOGGER.warning("BierAlarm: Benachrichtigung fehlgeschlagen: %s", err)

    def _prune_cache(self) -> None:
        self._cache["notified"] = self._cache["notified"][-500:]
        leaflets = self._cache["leaflets"]
        for url in sorted(leaflets, key=lambda u: leaflets[u]["fetched"])[:-20]:
            leaflets.pop(url)

    async def async_clear_leaflet_cache(self) -> None:
        self._cache["leaflets"] = {}
        await self._store.async_save(self._cache)


def _today() -> str:
    return dt_util.now().date().isoformat()


def _promo_fields(promo: Promo) -> dict:
    data = promo.as_dict()
    data.pop("id", None)
    data.pop("title", None)
    return data


def _where(url: str) -> str:
    """Host and file name for error messages: download links can carry access tokens."""
    from urllib.parse import urlsplit  # noqa: PLC0415

    parts = urlsplit(url)
    return f"{parts.netloc}/…/{parts.path.rsplit('/', 1)[-1]}" if parts.path.count("/") > 1 else f"{parts.netloc}{parts.path}"


_MARKUP = re.compile(r"[\[\]()<>*_`#|!~\\]")
# bare addresses: Home Assistant's Markdown would turn them into links
_LINK = re.compile(r"\b(?:[a-z][a-z0-9+.-]*://|(?:javascript|data|vbscript|mailto|tel):|www\.)\S*", re.I)


def plain(text: str | None, limit: int = 200) -> str:
    """Leaflet text for notifications: no Markdown or HTML (persistent notifications render
    Markdown, so a manipulated PDF could otherwise add links or load outside images)."""
    text = re.sub(r"\s+", " ", _MARKUP.sub("", _LINK.sub("", text or ""))).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def promo_line(group: list[Promo]) -> str:
    first = group[0]
    stores = " & ".join(STORE_NAMES.get(p.store, p.store) for p in group)
    days = promo_days(first.valid_from, first.valid_to)
    note = f" ({plain(first.note)})" if first.note else ""
    return f"🏷️ {stores}: {plain(first.title, 60)}{f', {days}' if days else ''}{note}"


def _deal_fields(deal: Deal) -> dict:
    data = deal.as_dict()
    for key in ("id", "title", "price_per_liter", "price_per_crate", "discount_percent", "alcohol_typical"):
        data.pop(key, None)
    data["alcohol"] = deal.alcohol
    return data


def _line(deal: Deal, favorite: bool = True) -> str:
    price = f"€ {deal.price:.2f}".replace(".", ",") if deal.price is not None else "?"
    per_l = (
        f" (20er-Kiste € {deal.price_per_crate:.2f})".replace(".", ",")
        if deal.price_per_crate
        else ""
    )
    store = STORE_NAMES.get(deal.store, deal.store)
    extra = f" – {plain(deal.condition, 120)}" if deal.condition else ""
    alcohol = deal.as_dict()["alcohol"]
    alc = f" · {alcohol:.1f} % vol".replace(".", ",") if alcohol else ""
    why = "" if favorite else " (Preis-Alarm)"
    title, package = plain(deal.title, 100), plain(deal.package, 100)
    return f"• {store}: {title} {package}{alc} {price}{per_l}{extra}{why}".replace("  ", " ")
