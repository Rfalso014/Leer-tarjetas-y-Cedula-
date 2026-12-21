// Guarda la «carcasa» de la app para que abra rápido. Los datos (/api) nunca se guardan aquí.
const CACHE = "escaner-v20";
const ARCHIVOS = ["/", "/estilos.css", "/app.js", "/icono.svg", "/manifest.webmanifest", "/paises.json"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ARCHIVOS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  // (el panel del administrador nunca se guarda en el teléfono)
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/") || url.pathname.startsWith("/admin")) return;
  // primero la red (para tener siempre la última versión); si no hay, lo guardado
  e.respondWith(
    fetch(e.request).then((r) => {
      const copia = r.clone();
      caches.open(CACHE).then((c) => c.put(e.request, copia));
      return r;
    }).catch(() => caches.match(e.request))
  );
});
