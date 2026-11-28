// Service worker: faz o app abrir rápido e funcionar sem internet
// (mostra as últimas notícias que já foram baixadas).
const CACHE = "colmeia-v1";
const BASE = ["./", "index.html", "manifest.webmanifest", "icones/icone.svg", "icones/icone-192.png", "fontes/bricolage.woff2"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(BASE)));
  self.skipWaiting();
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});

// Primeiro tenta a internet (para pegar notícias novas); se falhar, usa o que está guardado.
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET" || new URL(e.request.url).origin !== location.origin) return;
  e.respondWith(
    fetch(e.request)
      .then(r => { const copia = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copia)); return r; })
      .catch(() => caches.match(e.request))
  );
});
