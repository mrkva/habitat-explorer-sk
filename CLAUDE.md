# Habitat Explorer SK — Project Notes

## Overview

Single-page PWA for exploring Slovak habitat, forest and geology data on a map, usable offline.
Deployed via GitHub Pages from the `main` branch (no build step, `.nojekyll`).

**Repo:** `mrkva/habitat-explorer-sk` (renamed from `slovak-habitat-explorer`, earlier `Forest-explorer`; git redirects, GitHub Pages does not)
**Live:** https://mrkva.github.io/habitat-explorer-sk/

## Project structure

```
index.html            — Entire app (HTML + CSS + JS inline)
sw.js                 — Service worker (app shell + map tile caching)
lib/leaflet/          — Leaflet 1.9.4, vendored (no CDN at runtime)
data/*.pack           — Binary data packs read by the app (jprl, lestypy, geo)
data/packs.json       — Pack manifest (file, bytes, hash, version)
data/{src}/12/x/y.json— Raw GeoJSON tiles, input of build_packs.py only (the app never loads them)
scripts/generate_tiles.py — Downloads the raw tiles from the ArcGIS servers
scripts/build_packs.py    — Builds data/*.pack + data/packs.json from the raw tiles
.github/workflows/refresh-data.yml — Yearly/manual: generate tiles, build packs, commit
manifest.json, icon-*.png — PWA manifest and icons
```

## Development

- **No build step.** Edit `index.html` / `sw.js` directly. Vanilla JS + Leaflet.
- **Branch:** `main` only; the live site deploys from it.
- **After changing `index.html` only:** nothing else to do. The service worker serves the cached page, refetches it in the background and shows "New version ready — tap to reload" when it differs.
- **After changing `sw.js` or files in `lib/`:** bump `VERSION` in `sw.js`.
- **After changing data:** run `python3 scripts/build_packs.py` and commit the packs + `packs.json`. No version bump needed (packs are addressed by content hash).
- **Testing:** needs a static server with HTTP Range support (`python -m http.server` has none; the app then falls back to downloading whole packs). The source map servers must be mocked or reachable.

## Architecture

### Map layers

Base maps: OpenStreetMap (default), Esri satellite. WMS overlays:

| ID    | Name                 | Server                                                        | Default |
|-------|----------------------|---------------------------------------------------------------|---------|
| eunis | EUNIS habitats       | bio.discomap.eea.europa.eu/.../EcosystemTypeMap_v3_1_Terrestrial | off  |
| drev  | Tree species         | gis.nlcsk.org/.../Inspire/DrevinoveZlozenie                   | ON      |
| geo   | Geological map 1:50k | ags.geology.sk/.../WebServices/GM50                           | off     |

View, base map, overlays and opacities are remembered in `localStorage` (`hx.*` keys).

### Tap to identify

Every tap asks all sources, whatever layers are shown. The popup renders progressively.

| Slot  | Pack      | Live service (ArcGIS REST identify)         | Shows |
|-------|-----------|----------------------------------------------|-------|
| stand | `jprl`    | gis.nlcsk.org `MPRV/JPRL_ZBGIS`              | category H/O/U, stand area |
| type  | `lestypy` | gis.nlcsk.org `Inspire/LesneTypy`            | forest type, HSLT, vegetation zone |
| geo   | `geo`     | none: the GM50 service stopped publishing descriptions (index codes only) | Popis, Útvar, Vek1, Súvrstvie |
| —     | —         | EEA `EcosystemTypeMap` (L2) + `EUNIS/Mosaic_*` ImageServers (L3) | EUNIS habitat, online only |

- The **pack answer is shown immediately**. When online, the **live answer replaces it** (an empty live answer counts: "nothing here"). If the live service fails, the pack answer stays with a "simplified boundaries" note.
- Live identify uses a synthetic 0.001° extent / 101 px display so tolerance is ~2 m at every zoom.
- Pack polygons were simplified at 0.002° (~200 m) by `generate_tiles.py`; taps that fall in a sliver between polygons snap to the nearest polygon within the pack's `snap` distance and say so.
- All strings from data or services go through `esc()` before entering HTML.

### Data packs (`HXP1`)

Format is documented at the top of `scripts/build_packs.py`. Per pack: magic, JSON header (grid, attribute schema, string dictionaries), directory of tile offsets, then one varint/delta-encoded blob per zoom-12 tile. Point-in-polygon is even-odd over all rings (holes and multi-part polygons).

- Online: `readRange()` fetches header+directory once per session, then one Range request per tapped tile. ETag mismatch between requests → reload the pack header.
- Offline: "Save data for offline" stores whole packs in Cache `hxsk-packs-1` under `data/x.pack?h=<hash>` plus `data/packs.saved.json`; `loadPack()` prefers the saved copy.
- `localStorage hx.saved` only remembers that a save happened, to tell the user when the system evicted it.

### Service worker (sw.js)

Cache Storage is shared by every GitHub Pages project of the user (same origin), so all names are prefixed and cleanup only deletes this app's own caches.

- `hxsk-shell-<VERSION>` — page, manifest, Leaflet, `data/packs.json`. Page: stale-while-revalidate + "updated" message. `packs.json`: network-first (4 s timeout). `lib/`: cache-first.
- `hxsk-tiles-1-<shard>` — map tiles (OSM, Esri, WMS), cache-first, keyed by `layer/z/x/y`. One cache per zoom-10 tile (`low` for z<10, rolling `recent` for z>14). **Do not merge these into one cache and never call global `caches.match()`**: on iOS opening a cache costs time proportional to its entry count, which made launches take 20–30 s.
- Tiles are requested with CORS so responses can be validated and cached; origins that refuse fall back to no-cors (not cached).
- Offline misses: tile from the legacy `habitat-tiles-v3` cache (old bulk download, read-only), else an enlarged lower-zoom tile, else a transparent PNG.
- `data/*.pack` requests are not intercepted.

### Offline policy

Bulk-downloading OpenStreetMap tiles is prohibited by the OSM tile usage policy, so there is no "download the map" feature; only tiles the user has viewed are kept. A full offline base map needs self-hosted tiles (e.g. a Protomaps PMTiles extract).

## Style notes

- Green (#1a5c1a) forest, brown (#8b5e3c) geology, blue (#2563eb) habitat/position
- System font stack; default cursor instead of Leaflet's grab cursor
- Mobile first: no user scaling, standalone PWA, `env(safe-area-inset-*)` on all controls
