/* BierAlarm web app: the Home Assistant dashboard card (bieralarm-card.js) outside Home Assistant.
 *
 * The deals come as JSON files from GitHub Actions (pwa/build_data.py). This file plays the part
 * of Home Assistant for the card: it builds the entity states the card reads and handles the
 * actions it sends (beer switches, radius, price alarm, filters). Settings stay in this browser.
 * The location is rounded before it is sent anywhere: OpenStreetMap gets about 100 m (address)
 * and a ~1 km box (branches), like the integration does.
 */
"use strict";

const STORE_KEY = "bieralarm-pwa";
const WIKIDATA = {
  penny: "Q284688", lidl: "Q151954", mpreis: "Q873491", billa: "Q537781",
  billa_plus: "Q115431077", interspar: "Q15820339", hofer: "Q15815751",
};
const OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"];
const NOMINATIM = "https://nominatim.openstreetmap.org/reverse";
const WEEK = 7 * 864e5;

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// ------------------------------------------------------------------ settings
const defaults = {
  region: null, regionManual: false, favorites: [], excluded: [], radius: 0, limit: 0, filter: "", store: "Alle",
  home: null, useLocation: true, seen: [], nearby: null,
};
function load() {
  try { return { ...defaults, ...JSON.parse(localStorage.getItem(STORE_KEY) || "{}") }; } catch (e) { return { ...defaults }; }
}
function save() {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(S)); } catch (e) { /* private mode */ }
}
const S = load();
let DATA = null;
let REGIONS = [];

// ------------------------------------------------------------ beer matching
const norm = (t) => String(t || "").toLowerCase().replace(/ß/g, "ss").replace(/(\d)\.(\d)/g, "$1,$2")  // '0.0%' == '0,0%'
  .normalize("NFKD").replace(/[̀-ͯ]/g, "");
function matchesBrand(deal, brands) {
  const hay = norm(`${deal.brand || ""} ${deal.name || deal.title}`);
  return brands.some((b) => { const w = norm(b).split(/\s+/).filter(Boolean); return w.length && w.every((x) => hay.includes(x)); });
}
const isFavorite = (d) => S.favorites.length > 0 && matchesBrand(d, S.favorites);
// hidden beers ('ausblenden'): left out of the list, the best prices and the alarms
const isExcluded = (d) => S.excluded.length > 0 && matchesBrand(d, S.excluded);
const isMatch = (d) => isFavorite(d) || (S.limit > 0 && d.price_per_crate != null && d.price_per_crate <= S.limit);

// OpenStreetMap servers are sometimes slow or overloaded: never wait for them for long
async function fetchWithin(url, options, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try { return await fetch(url, { ...options, signal: ctrl.signal }); } finally { clearTimeout(timer); }
}

// ------------------------------------------------------------------- distance
function km(lat1, lon1, lat2, lon2) {
  const r = (x) => (x * Math.PI) / 180;
  const a = Math.sin(r(lat2 - lat1) / 2) ** 2 + Math.cos(r(lat1)) * Math.cos(r(lat2)) * Math.sin(r(lon2 - lon1) / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(a));
}

// Branches within the radius, from OpenStreetMap; only a rounded box (+2 km) is sent.
async function loadNearby() {
  if (!S.home || !S.radius) return;
  const key = `${S.home.lat.toFixed(3)},${S.home.lon.toFixed(3)},${S.radius}`;
  if (S.nearby && S.nearby.key === key && Date.now() - S.nearby.time < WEEK) return;
  const lat = Math.round(S.home.lat * 100) / 100, lon = Math.round(S.home.lon * 100) / 100;
  const dlat = (S.radius + 2) / 111.32, dlon = (S.radius + 2) / (111.32 * Math.max(Math.cos((lat * Math.PI) / 180), 0.1));
  const bbox = [lat - dlat, lon - dlon, lat + dlat, lon + dlon].map((v) => v.toFixed(4)).join(",");
  const ids = Object.values(WIKIDATA).join("|");
  const query = `[out:json][timeout:30];nwr["shop"]["brand:wikidata"~"^(${ids})$"](${bbox});out center tags;`;
  const byId = Object.fromEntries(Object.entries(WIKIDATA).map(([s, q]) => [q, s]));
  for (const url of OVERPASS) {
    try {
      const resp = await fetchWithin(url, { method: "POST", body: new URLSearchParams({ data: query }) }, 12e3);
      if (!resp.ok) continue;
      const found = {};
      for (const el of (await resp.json()).elements || []) {
        const tags = el.tags || {}, store = byId[tags["brand:wikidata"]], p = el.lat != null ? el : el.center || {};
        if (!store || p.lat == null) continue;
        const d = km(S.home.lat, S.home.lon, p.lat, p.lon);
        if (d > S.radius) continue;
        const street = [tags["addr:street"], tags["addr:housenumber"]].filter(Boolean).join(" ");
        (found[store] = found[store] || []).push({
          address: [street, tags["addr:city"]].filter(Boolean).join(", "),
          distance_km: Math.round(d * 10) / 10, lat: p.lat, lon: p.lon,
        });
      }
      Object.values(found).forEach((l) => l.sort((a, b) => a.distance_km - b.distance_km));
      S.nearby = { key, time: Date.now(), stores: found };
      save();
      return;
    } catch (e) { /* next mirror */ }
  }
  status("Filialen im Umkreis gerade nicht abrufbar (OpenStreetMap).");
}

// Street name for the start point; OpenStreetMap gets the position rounded to ~100 m.
async function reverse(lat, lon) {
  const p = new URLSearchParams({ format: "jsonv2", lat: lat.toFixed(3), lon: lon.toFixed(3), zoom: 17, addressdetails: 1, "accept-language": "de" });
  try {
    const a = ((await (await fetchWithin(`${NOMINATIM}?${p}`, {}, 8e3)).json()) || {}).address || {};
    const street = a.road || a.pedestrian || a.hamlet;
    const town = a.city || a.town || a.village || a.municipality;
    const place = [a.postcode, town].filter(Boolean).join(" ");
    return { text: [street, place].filter(Boolean).join(", ") || "Aktueller Standort", town, state: a.state };
  } catch (e) { return { text: "Aktueller Standort", town: null, state: null }; }
}

function position() {
  return new Promise((resolve) => {
    if (!navigator.geolocation) { resolve(null); return; }
    navigator.geolocation.getCurrentPosition(resolve, () => resolve(null), { maximumAge: 15 * 60e3, timeout: 10e3 });
  });
}

// The device position becomes the start point; its state (Bundesland) picks the region
// unless a region was chosen by hand. Returns false when there is no position.
async function locate() {
  if (!S.useLocation) return false;
  const pos = await position();
  if (!pos) {
    status(S.region ? "" : "Ohne Standort: Region oben wählen, der Umkreis bleibt aus.");
    return false;
  }
  const lat = pos.coords.latitude, lon = pos.coords.longitude;
  const moved = !S.home || km(S.home.lat, S.home.lon, lat, lon) >= 0.3;  // less than 300 m: keep it
  if (moved || !S.home.state) {
    const where = await reverse(lat, lon);
    S.home = { lat: Math.round(lat * 1000) / 1000, lon: Math.round(lon * 1000) / 1000,
               address: where.text, town: where.town, state: where.state };
    if (!S.radius) S.radius = 5;
  }
  const match = REGIONS.find((r) => r.name === S.home.state);
  if (match && !S.regionManual && S.region !== match.name) {
    S.region = match.name;
    await loadData();
  }
  status("");
  save();
  showRegions();
  render();             // the deals at once ...
  await loadNearby();   // ... the branches in the radius follow
  render();
  return true;
}

// --------------------------------------------------------------- data files
async function loadRegions() {
  const info = await (await fetch("data/regions.json", { cache: "no-cache" })).json();
  REGIONS = info.regions;
  if (info.version) $("version").textContent = `Version ${info.version}`;
  showRegions();
}
// top left: the region; '📍' marks the one taken from the device position
function showRegions() {
  const auto = !S.regionManual && S.home && S.home.state;
  $("region").innerHTML = REGIONS.map((r) => {
    const here = auto && r.name === S.home.state;
    return `<option value="${esc(r.name)}"${r.name === S.region ? " selected" : ""}>${here ? "📍 " : ""}${esc(r.name)}</option>`;
  }).join("");
  if (S.region) $("region").value = S.region;
}
async function loadData() {
  const region = REGIONS.find((r) => r.name === S.region) || REGIONS[0];
  S.region = region.name;
  $("region").value = region.name;
  try {
    DATA = await (await fetch(`data/${region.file}`, { cache: "no-cache" })).json();
  } catch (e) {
    status("Keine Verbindung – zeige die zuletzt geladenen Aktionen.");
  }
}

// ------------------------------------------- Home Assistant for the card
function entity(id, key, state, attributes) {
  return { reg: { entity_id: id, platform: "bieralarm", translation_key: key },
           st: { entity_id: id, state: String(state), attributes, last_updated: DATA ? DATA.updated : new Date().toISOString() } };
}

function buildHass() {
  const today = new Date().toISOString().slice(0, 10);
  const all = (DATA ? DATA.deals : []).filter((d) => !d.valid_to || d.valid_to >= today);
  // branches only together with the deals: without data there are no store names for the map pins
  const nearby = (DATA && S.home && S.radius && S.nearby && S.nearby.stores) || null;
  const stores = DATA ? DATA.stores : {};
  const away = nearby ? Object.keys(WIKIDATA).filter((s) => !(nearby[s] || []).length) : [];
  const deals = all.filter((d) => !away.includes(d.store_id) && !isExcluded(d)).map((d) => {
    const near = nearby && nearby[d.store_id] && nearby[d.store_id][0];
    return { ...d, match: isMatch(d), favorite: isFavorite(d), distance_km: near ? near.distance_km : null };
  }).sort((a, b) => (a.price_per_crate ?? 1e9) - (b.price_per_crate ?? 1e9));
  const crates = deals.filter((d) => d.price_per_crate != null);
  const best = crates[0];
  const bestL = deals.filter((d) => d.price_per_liter != null).sort((a, b) => a.price_per_liter - b.price_per_liter)[0];
  const promos = (DATA ? DATA.promos : []).filter((p) => (!p.valid_to || p.valid_to >= today) && !away.includes(p.store_id));
  const list = [];
  list.push(entity("sensor.bieralarm_bieraktionen", "deals", deals.length, {
    deals, errors: DATA ? DATA.errors : {}, promos,
    nearby: nearby ? Object.fromEntries(Object.entries(nearby).filter(([, b]) => b.length).map(([s, b]) => [stores[s], b[0]])) : {},
    out_of_range: away.map((s) => stores[s]),
    radius_km: S.home ? S.radius : 0,
    start_address: S.home ? S.home.address : "Standort nicht freigegeben",
    branches: nearby ? Object.entries(nearby).flatMap(([s, b]) => b.slice(0, 8).map((x) => ({ ...x, store: stores[s] }))) : [],
  }));
  list.push(entity("sensor.bieralarm_bester_preis_pro_20er_kiste", "best_crate_price", best ? best.price_per_crate : "unknown",
    best ? { store: best.store, title: best.title } : {}));
  list.push(entity("sensor.bieralarm_bester_literpreis", "best_price", bestL ? bestL.price_per_liter : "unknown",
    bestL ? { package: bestL.package } : {}));
  list.push(entity("text.bieralarm_filter", "filter", S.filter, {}));
  const options = ["Alle", ...[...new Set(deals.map((d) => d.store))]];
  if (!options.includes(S.store)) S.store = "Alle";
  list.push(entity("select.bieralarm_store_filter", "store_filter", S.store, { options }));
  list.push(entity("number.bieralarm_radius", "radius", S.home ? S.radius : 0, {}));
  list.push(entity("number.bieralarm_alarm_below_crate_price", "crate_limit", S.limit, {}));
  // the fixed list, own entries and every other beer on offer ('Gambrinus Bier'), so each can be hidden
  const beers = [...(DATA ? DATA.beers : [])];
  [...S.favorites, ...S.excluded, ...((DATA && DATA.extra_beers) || [])]
    .forEach((f) => { if (!beers.some((b) => norm(b) === norm(f))) beers.push(f); });
  beers.forEach((beer, i) => {
    const [brand, ...rest] = beer.split(" ");
    const on = S.favorites.some((f) => norm(f) === norm(beer));
    const image = DATA && DATA.images ? DATA.images[beer] : null;
    list.push(entity(`switch.bieralarm_alarm_${i}`, "brand", on ? "on" : "off", {
      beer, brand, sort: rest.join(" ") || "alle Sorten", friendly_name: beer,
      deals: deals.filter((d) => matchesBrand(d, [beer])).length,
      entity_picture: image && /^https:\/\//.test(image) ? image : undefined,
    }));
    list.push(entity(`switch.bieralarm_exclude_${i}`, "exclude", S.excluded.some((f) => norm(f) === norm(beer)) ? "on" : "off",
      { beer, friendly_name: `${beer} ausblenden` }));
  });
  return {
    entities: Object.fromEntries(list.map((e) => [e.reg.entity_id, e.reg])),
    states: Object.fromEntries(list.map((e) => [e.st.entity_id, e.st])),
    config: S.home ? { latitude: S.home.lat, longitude: S.home.lon, location_name: "Startpunkt" } : { location_name: "Startpunkt" },
    themes: { darkMode: matchMedia("(prefers-color-scheme: dark)").matches },
    callService,
  };
}

async function callService(domain, service, data) {
  const id = data.entity_id || "";
  if (domain === "text") S.filter = data.value || "";
  else if (domain === "select") S.store = data.option;
  else if (domain === "number" && id.endsWith("radius")) {
    S.radius = Number(data.value) || 0;
    if (!S.home) { status("Für den Umkreis den Standort freigeben."); S.radius = 0; }
  } else if (domain === "number") S.limit = Number(data.value) || 0;
  else if (domain === "switch" && id.startsWith("switch.bieralarm_exclude_")) {
    const beer = HASS.states[id].attributes.beer;
    const on = S.excluded.some((f) => norm(f) === norm(beer));
    S.excluded = on ? S.excluded.filter((f) => norm(f) !== norm(beer)) : [...S.excluded, beer];
    if (!on) S.favorites = S.favorites.filter((f) => norm(f) !== norm(beer));  // a hidden beer is no favourite
  } else if (domain === "switch") {
    const beer = HASS.states[id].attributes.beer;
    const on = S.favorites.some((f) => norm(f) === norm(beer));
    S.favorites = on ? S.favorites.filter((f) => norm(f) !== norm(beer)) : [...S.favorites, beer];
    askNotifications();
  }
  save();
  if (domain === "number" && id.endsWith("radius")) await loadNearby();
  render();
}

// ------------------------------------------------------------ notifications
async function askNotifications() {
  if (!("Notification" in window) || Notification.permission !== "default") return;
  try { await Notification.requestPermission(); } catch (e) { /* not supported here */ }
}
async function notifyNew(hass) {
  const deals = hass.states["sensor.bieralarm_bieraktionen"].attributes.deals.filter((d) => d.match && !S.seen.includes(d.id));
  const alarms = S.favorites.length || S.limit;
  const promos = alarms ? hass.states["sensor.bieralarm_bieraktionen"].attributes.promos.filter((p) => !S.seen.includes(p.id)) : [];
  if (!deals.length && !promos.length) return;
  S.seen = [...S.seen, ...deals.map((d) => d.id), ...promos.map((p) => p.id)].slice(-500);
  save();
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const lines = [...new Set(promos.map((p) => `${p.store}: ${p.title}`))]
    .concat(deals.slice(0, 5).map((d) => `${d.store}: ${d.title} – 20er-Kiste € ${(d.price_per_crate ?? 0).toFixed(2).replace(".", ",")}`));
  const title = promos.length && !deals.length ? "Rabatt auf Bier" : deals.length === 1 ? "Bier in Aktion" : `${deals.length} Bieraktionen`;
  try {
    const reg = await navigator.serviceWorker.ready;
    await reg.showNotification(title, { body: lines.join("\n"), icon: "icons/icon-192.png", badge: "icons/icon-192.png", tag: "bieralarm" });
  } catch (e) {
    try { new Notification(title, { body: lines.join("\n"), icon: "icons/icon-192.png" }); } catch (e2) { /* not supported */ }
  }
}

// ----------------------------------------------------------------- rendering
let HASS = null;
let CARD = null;
function status(text) { $("status").textContent = text || ""; }
function render() {
  HASS = buildHass();
  if (!CARD) {
    CARD = document.createElement("bieralarm-card");
    CARD.setConfig({ title: "BierAlarm", max_rows: 200 });
    $("card").appendChild(CARD);
  }
  try { CARD.hass = HASS; } catch (e) { console.error(e); }  // a drawing error must not stop the app
  const upd = DATA ? new Date(DATA.updated) : null;
  $("updated").textContent = upd ? `Stand ${upd.toLocaleDateString("de-AT", { day: "2-digit", month: "2-digit" })} ${upd.toLocaleTimeString("de-AT", { hour: "2-digit", minute: "2-digit" })}` : "";
  $("loc").textContent = S.home ? `📍 ${S.home.town || "Standort"}` : "📍 Standort";
  $("loc").title = S.home ? `Startpunkt: ${S.home.address}` : "Aktuellen Standort verwenden";
  notifyNew(HASS);
}

async function start() {
  if ("serviceWorker" in navigator) {
    // a new version takes over: reload once so the new files show at once, not only at the next start
    if (navigator.serviceWorker.controller) {
      let reloaded = false;
      navigator.serviceWorker.addEventListener("controllerchange", () => { if (!reloaded) { reloaded = true; location.reload(); } });
    }
    navigator.serviceWorker.register("sw.js", { updateViaCache: "none" }).catch(() => {});
  }
  await loadRegions();
  if (S.region) { await loadData(); showRegions(); render(); }  // the last region at once, the position may change it
  if (!S.region || !S.regionManual) {
    // first the device position (it picks the region), Wien only if there is none
    status(S.useLocation && navigator.geolocation ? "Standort wird gesucht …" : "");
    if (await locate()) {
      if (!DATA) { await loadData(); showRegions(); render(); }  // position outside Austria: default region
      return listen();
    }
  }
  await loadData();
  showRegions();
  render();
  await loadNearby();
  render();
  listen();
}

function listen() {
  $("region").addEventListener("change", async (e) => {
    S.region = e.target.value;
    S.regionManual = true;  // chosen by hand: the position no longer changes it
    save(); showRegions(); await loadData(); render();
  });
  $("loc").addEventListener("click", async () => {
    S.useLocation = true;
    S.regionManual = false;  // back to the region of the device position
    save();
    status("Standort wird gesucht …");
    await locate();
    askNotifications();
  });
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState === "visible") { await loadData(); render(); locate(); }
  });
  pullToRefresh();
}

// pull down at the top of the page to load the deals again
async function refresh() {
  status("");
  try { await loadRegions(); } catch (e) { /* offline: keep the list we have */ }
  await loadData();
  render();
  await loadNearby();
  render();
}
function pullToRefresh() {
  const ind = $("ptr");
  const GO = 64, MAX = 96;   // pixels (after damping) needed to refresh / furthest the circle moves
  let y0 = null, pull = 0, busy = false;
  const move = (px, animate) => {
    ind.style.transition = animate ? "transform .2s, opacity .2s" : "none";
    ind.style.transform = `translate(-50%, ${px - 48}px)`;
    ind.style.opacity = String(Math.min(1, px / GO));
    ind.firstElementChild.style.transform = busy ? "" : `rotate(${px * 4}deg)`;
  };
  const reset = () => { y0 = null; ind.classList.remove("ready"); move(0, true); };
  window.addEventListener("touchstart", (e) => {
    if (busy || window.scrollY > 0 || e.touches.length !== 1) return;
    y0 = e.touches[0].clientY;
    pull = 0;
  }, { passive: true });
  window.addEventListener("touchmove", (e) => {
    if (y0 === null) return;
    if (window.scrollY > 0) return reset();   // the page scrolls: no refresh
    pull = Math.min(MAX, Math.max(0, e.touches[0].clientY - y0) * 0.5);
    ind.classList.toggle("ready", pull >= GO);
    move(pull, false);
  }, { passive: true });
  window.addEventListener("touchcancel", reset);
  window.addEventListener("touchend", async () => {
    if (y0 === null) return;
    y0 = null;
    if (pull < GO) return reset();
    busy = true;
    ind.classList.add("spin");
    move(GO, true);
    try { await refresh(); } finally {
      busy = false;
      ind.classList.remove("spin", "ready");
      move(0, true);
    }
  });
}
start();
