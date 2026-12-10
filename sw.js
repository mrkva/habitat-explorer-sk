'use strict';

// Bump when the app shell (index.html, vendor files, this file) changes in a
// way that old cached copies must not survive. Data and map tiles live in
// separately named caches and are never touched by a version bump.
const VERSION = '24';

// Cache Storage is shared by everything on this origin (all GitHub Pages
// projects of the same user), so every name carries an app prefix and
// cleanup only ever deletes names this app created.
const SHELL = 'hxsk-shell-' + VERSION;
const SHELL_PREFIX = 'hxsk-shell-';
const TILES = 'hxsk-tiles-1-';
const LEGACY_PREFIX = 'habitat-';
// Tiles bulk-saved by earlier versions. Kept as a read-only offline fallback.
const LEGACY_TILES = 'habitat-tiles-v3';

const SHELL_FILES = [
    './',
    'manifest.json',
    'icon-192.png',
    'lib/leaflet/leaflet.css',
    'lib/leaflet/leaflet.js',
    'lib/leaflet/images/layers.png',
    'lib/leaflet/images/layers-2x.png',
    'lib/sk-border.js',
    'data/packs.json'
];

const INDEX_URL = new URL('./', self.registration.scope).href;
const WORLD = 40075016.685578488; // web mercator width in metres

self.addEventListener('install', event => {
    event.waitUntil(
        caches.open(SHELL)
            // cache:'reload' so a stale HTTP-cached copy never ends up in a new shell
            .then(cache => cache.addAll(SHELL_FILES.map(u => new Request(u, { cache: 'reload' }))))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', event => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        const stale = names.filter(n =>
            (n.startsWith(SHELL_PREFIX) && n !== SHELL) ||
            (n.startsWith(LEGACY_PREFIX) && n !== LEGACY_TILES));
        const isUpdate = stale.some(n => n.startsWith(SHELL_PREFIX));
        await Promise.all(stale.map(n => caches.delete(n)));
        await self.clients.claim();
        if (isUpdate) notifyClients();
    })());
});

function notifyClients() {
    return self.clients.matchAll({ type: 'window' }).then(clients => {
        clients.forEach(c => c.postMessage({ type: 'UPDATED' }));
    });
}

self.addEventListener('fetch', event => {
    const req = event.request;
    if (req.method !== 'GET') return;
    const url = new URL(req.url);

    if (url.origin === self.location.origin) {
        // Data packs are read by the page with HTTP Range requests (or from
        // its own saved copy). Leave them, and everything else under data/
        // except the manifest, to the network.
        if (url.pathname.endsWith('/data/packs.json')) {
            event.respondWith(manifest(url));
            return;
        }
        if (url.pathname.indexOf('/data/') !== -1) return;
        event.respondWith(shell(event, req, url));
        return;
    }

    const t = tileInfo(url);
    if (t) event.respondWith(tile(event, req, t));
    // Anything else (identify queries etc.) goes straight to the network.
});

// A home-screen app can stay in memory for days without ever navigating, so
// the page asks for an update check whenever it comes back to the foreground.
//
// 'HELLO' covers a race: the background refresh of a page load can finish
// before the new page exists as a client, so the "updated" message has
// nobody to go to. The page says hello once it runs and is told then.
let pageChangedAt = 0;

self.addEventListener('message', event => {
    const type = event.data && event.data.type;
    if (type === 'HELLO') {
        if (Date.now() - pageChangedAt < 120000 && event.source) event.source.postMessage({ type: 'UPDATED' });
        return;
    }
    if (type !== 'CHECK') return;
    event.waitUntil((async () => {
        const cache = await caches.open(SHELL);
        const cached = await cache.match(INDEX_URL);
        const res = await fetch(new Request(INDEX_URL, { cache: 'no-cache' }));
        if (!res.ok || !cached) return;
        const [a, b] = await Promise.all([cached.text(), res.clone().text()]);
        if (a === b) return;
        await cache.put(INDEX_URL, res);
        notifyClients();
    })().catch(() => {}));
});

// ---------------------------------------------------------------- app shell

// Serve from cache immediately, refresh in the background. Only ever looks in
// the one small shell cache: never caches.match() across all caches, which on
// iOS has to open every cache on disk first.
async function shell(event, req, url) {
    const cache = await caches.open(SHELL);
    const isPage = req.mode === 'navigate';
    const key = isPage ? INDEX_URL : url.origin + url.pathname;
    const cached = await cache.match(key);
    if (isPage) pageChangedAt = 0; // this load gets the newest copy we have

    if (cached && url.pathname.indexOf('/lib/') !== -1) return cached; // versioned, immutable

    // Taken now: once `cached` is handed to the page its body can't be cloned.
    const beforeText = isPage && cached ? cached.clone().text() : null;
    const refresh = fetch(new Request(key, { cache: 'no-cache' })).then(async res => {
        if (!res.ok) return res;
        const before = await beforeText;
        await cache.put(key, res.clone());
        if (before !== null && before !== await res.clone().text()) {
            pageChangedAt = Date.now();
            notifyClients();
        }
        return res;
    });

    if (cached) {
        event.waitUntil(refresh.catch(() => {}));
        return cached;
    }
    return refresh;
}

// The data manifest says which pack files are current, so it should be fresh
// whenever there is a connection, but must never hold the app up without one.
async function manifest(url) {
    const cache = await caches.open(SHELL);
    const key = url.origin + url.pathname;
    try {
        const ctl = new AbortController();
        const timer = setTimeout(() => ctl.abort(), 4000);
        const res = await fetch(key, { cache: 'no-cache', signal: ctl.signal });
        clearTimeout(timer);
        if (res.ok) {
            await cache.put(key, res.clone());
            return res;
        }
    } catch (e) { /* offline or slow: use the saved copy */ }
    return (await cache.match(key)) || Response.error();
}

// ---------------------------------------------------------------- map tiles

// Every tile request is reduced to layer/z/x/y so the cache key does not
// depend on subdomain, parameter order or float formatting, and so tiles can
// be spread over many small caches ("shards", one per zoom-10 tile). Opening
// a cache costs time proportional to the number of entries in it on iOS;
// one cache holding a whole country made every launch take 20-30 s.
function tileInfo(url) {
    const host = url.hostname, path = url.pathname;
    let m;
    if (host.endsWith('tile.openstreetmap.org') && (m = path.match(/^\/(\d+)\/(\d+)\/(\d+)\.png$/))) {
        return mk('osm', +m[1], +m[2], +m[3]);
    }
    if (host.endsWith('arcgisonline.com') && (m = path.match(/\/tile\/(\d+)\/(\d+)\/(\d+)/))) {
        return mk('sat', +m[1], +m[3], +m[2]);
    }
    if (/\/wmsserver$/i.test(path)) {
        const q = {};
        url.searchParams.forEach((v, k) => { q[k.toLowerCase()] = v; });
        if ((q.request || '').toLowerCase() !== 'getmap' || !q.bbox) return null;
        const b = q.bbox.split(',').map(Number);
        const w = b[2] - b[0];
        if (b.length !== 4 || !(w > 1000)) return null; // not a web-mercator tile
        const z = Math.round(Math.log2(WORLD / w));
        if (z < 0 || z > 22) return null;
        const size = WORLD / Math.pow(2, z);
        const x = Math.round((b[0] + WORLD / 2) / size);
        const y = Math.round((WORLD / 2 - b[3]) / size);
        if (Math.abs(x * size - WORLD / 2 - b[0]) > 1) return null; // not on the tile grid
        return mk('wms:' + host + path + ':' + (q.layers || ''), z, x, y);
    }
    return null;
}

function mk(layer, z, x, y) {
    let shard;
    if (z < 10) shard = 'low';
    else if (z > 14) shard = 'recent';
    else shard = (x >> (z - 10)) + '-' + (y >> (z - 10));
    return {
        layer: layer, z: z, x: x, y: y,
        key: 'https://tiles.invalid/' + encodeURIComponent(layer) + '/' + z + '/' + x + '/' + y,
        cacheName: TILES + shard
    };
}

// Cache first. Tiles the user looks at while online stay available offline.
async function tile(event, req, t) {
    let cache = null;
    try {
        cache = await caches.open(t.cacheName);
        const hit = await cache.match(t.key);
        if (hit) {
            // Maps change; replace copies older than a month when online.
            const age = Date.now() - Date.parse(hit.headers.get('date') || '');
            if (age > MAX_AGE) {
                const c = cache;
                event.waitUntil(fetchTile(req).then(res => keep(res) && store(c, t, res)).catch(() => {}));
            }
            return hit;
        }
    } catch (e) { /* storage unavailable: fall through to network */ }

    let res;
    try {
        res = await fetchTile(req);
    } catch (e) {
        return (await legacyTile(t)) || (await fromParent(t)) || blank();
    }
    if (cache && keep(res)) event.waitUntil(store(cache, t, res.clone()));
    return res;
}

const MAX_AGE = 30 * 24 * 3600 * 1000;

function keep(res) {
    return res.ok && res.type !== 'opaque' &&
        (res.headers.get('content-type') || '').indexOf('image/') === 0;
}

// 1x1 transparent PNG: an unavailable tile shows as empty, not as a broken image.
function blank() {
    const b = atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNgAAIAAAUAAen63NgAAAAASUVORK5CYII=');
    const u = new Uint8Array(b.length);
    for (let i = 0; i < b.length; i++) u[i] = b.charCodeAt(i);
    return new Response(u, { headers: { 'Content-Type': 'image/png', 'Cache-Control': 'no-store' } });
}

// <img> tiles are requested no-cors, which yields opaque responses that
// cannot be checked or cached sensibly. Ask with CORS instead; servers that
// do not allow it are remembered and served the plain way.
const noCorsOrigins = new Set();

async function fetchTile(req) {
    if (req.mode !== 'no-cors') return fetch(req);
    const origin = new URL(req.url).origin;
    if (noCorsOrigins.has(origin)) return fetch(req);
    try {
        return await fetch(req.url, { mode: 'cors', credentials: 'omit' });
    } catch (e) {
        const res = await fetch(req); // throws too when really offline
        noCorsOrigins.add(origin);
        return res;
    }
}

let recentPuts = 0;

async function store(cache, t, res) {
    try {
        await cache.put(t.key, res);
        // Zoom 15+ tiles go to one rolling cache: keep the newest few hundred.
        if (t.z > 14 && ++recentPuts % 40 === 0) {
            const keys = await cache.keys();
            if (keys.length > 600) {
                await Promise.all(keys.slice(0, keys.length - 400).map(k => cache.delete(k)));
            }
        }
    } catch (e) { /* quota exceeded: the tile simply is not kept */ }
}

let legacyCache;

function legacyTile(t) {
    if (t.layer !== 'osm') return Promise.resolve(undefined);
    // The old download stored tiles under their a/b/c subdomain URLs.
    const url = 'https://' + 'abc'[(t.x + t.y) % 3] + '.tile.openstreetmap.org/' + t.z + '/' + t.x + '/' + t.y + '.png';
    if (legacyCache === undefined) {
        legacyCache = caches.has(LEGACY_TILES).then(has => has ? caches.open(LEGACY_TILES) : null);
    }
    return legacyCache.then(c => c ? c.match(url) : undefined).catch(() => undefined);
}

// Offline and the tile was never seen: enlarge the matching part of a saved
// lower-zoom tile, so the map gets blurry instead of blank.
async function fromParent(t) {
    if (typeof OffscreenCanvas === 'undefined' || typeof createImageBitmap === 'undefined') return null;
    try {
        for (let dz = 1; dz <= 5 && t.z - dz >= 0; dz++) {
            const p = mk(t.layer, t.z - dz, t.x >> dz, t.y >> dz);
            if (!(await caches.has(p.cacheName))) continue;
            const hit = await (await caches.open(p.cacheName)).match(p.key);
            if (!hit) continue;
            const bmp = await createImageBitmap(await hit.blob());
            const part = bmp.width / (1 << dz);
            const canvas = new OffscreenCanvas(256, 256);
            canvas.getContext('2d').drawImage(bmp,
                (t.x - (p.x << dz)) * part, (t.y - (p.y << dz)) * part, part, part,
                0, 0, 256, 256);
            const blob = await canvas.convertToBlob({ type: 'image/png' });
            return new Response(blob, { headers: { 'Content-Type': 'image/png', 'Cache-Control': 'no-store' } });
        }
    } catch (e) { /* no canvas support in this worker */ }
    return null;
}
