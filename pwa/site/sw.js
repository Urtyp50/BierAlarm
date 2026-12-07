/* BierAlarm service worker: the app works offline with the last loaded deals. */
const VERSION = "bieralarm-0.13.13";  // same number as the integration and the apps
const SHELL = [
  "./", "index.html", "app.js", "bieralarm-card.js", "manifest.webmanifest",
  "icons/icon-192.png", "icons/icon-512.png", "icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  // cache: "reload" skips the browser's HTTP cache, which may still hold the old files for ten minutes
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: "reload" })))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET") return;  // OpenStreetMap queries go straight to the network
  const own = url.origin === self.location.origin;
  if (own && url.pathname.includes("/data/")) {
    // deals: always try the network first, the cached copy only when offline
    event.respondWith(
      fetch(event.request).then((resp) => {
        const copy = resp.clone();
        caches.open(VERSION).then((c) => c.put(event.request, copy));
        return resp;
      }).catch(() => caches.match(event.request)),
    );
    return;
  }
  if (own || url.hostname === "cdn.jsdelivr.net") {
    // app files and the icon font: cache first, refresh in the background
    event.respondWith(
      caches.match(event.request).then((hit) => {
        // own files by URL: a page request cannot be copied with options
        const net = (own ? fetch(event.request.url, { cache: "no-cache" }) : fetch(event.request)).then((resp) => {
          if (resp.ok) { const copy = resp.clone(); caches.open(VERSION).then((c) => c.put(event.request, copy)); }
          return resp;
        }).catch(() => hit);
        return hit || net;
      }),
    );
  }
});

// tapping a notification opens the app
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: "window" }).then((list) => (list[0] ? list[0].focus() : self.clients.openWindow("./"))),
  );
});
