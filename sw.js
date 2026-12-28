/* NHL Pronos — service worker
   Objectif : l'app s'ouvre instantanément et reste lisible hors ligne.
   · l'interface vient du cache, puis est rafraîchie en arrière-plan ;
   · les données tentent le réseau d'abord, et retombent sur le cache sinon.
   Les photos de joueurs viennent d'assets.nhle.com : hors ligne elles
   manquent, l'app affiche les initiales à la place. */
// Version remplacée à chaque dépôt par GitHub Actions (date du build) :
// le cache change donc de nom à chaque mise à jour, l'ancien est purgé.
const VERSION = "__SW_VERSION__";
// Chemins RELATIFS au dossier du service worker : le site peut vivre à la
// racine (Netlify) ou dans un sous-dossier (GitHub Pages /NHL-PRO-/).
const BASE = new URL(".", self.location).pathname;
const COQUILLE = ["", "app.html", "manifest.webmanifest",
                  "icons/icon-192.png", "icons/icon-512.png"].map(p => BASE + p);

self.addEventListener("install", e => {
  e.waitUntil(caches.open(VERSION)
    .then(c => Promise.all(COQUILLE.map(u => c.add(u).catch(() => null))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// seuls ces contenus ne changent jamais : photos, logos et moteur Python
const FIGES = ["assets.nhle.com", "cdn.jsdelivr.net"];

const garder = (req, r) => {
  if (r && (r.ok || r.type === "opaque")) {
    const copie = r.clone();          // tout de suite : le corps n'est lisible qu'une fois
    caches.open(VERSION).then(c => c.put(req, copie)).catch(() => {});
  }
  return r;
};

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (url.hostname !== self.location.hostname) {
    // scores en direct, rafraîchissement : jamais de cache, sinon ils se figent
    if (!FIGES.includes(url.hostname)) return;
    e.respondWith(caches.match(req).then(c => c || fetch(req).then(r => garder(req, r))
      .catch(err => req.destination === "image"
        ? caches.match(BASE + "icons/icon-192.png") : Promise.reject(err))));
    return;
  }

  // gardiens en direct : toujours le réseau
  if (url.pathname.startsWith(BASE + "api/")) return;

  // interface : réseau d'abord, cache en secours — toujours la dernière
  // version en ligne ; hors ligne, le cache prend le relais.
  if (req.mode === "navigate" || COQUILLE.includes(url.pathname)) {
    e.respondWith(fetch(req).then(r => garder(req, r))
      .catch(() => caches.match(req).then(c => c || caches.match(BASE + "app.html"))));
    return;
  }

  // données : réseau d'abord, cache en secours (elles changent à chaque dépôt)
  e.respondWith(fetch(req).then(r => garder(req, r))
    .catch(() => caches.match(req).then(c => c || Response.error())));
});
