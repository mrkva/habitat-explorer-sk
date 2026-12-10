# Habitat Explorer SK — Project Notes

## Overview

Single-page PWA for exploring Slovak forest, geology and nature protection data on a map, usable offline.
Deployed via GitHub Pages from the `main` branch (no build step, `.nojekyll`).

**Repo:** `mrkva/habitat-explorer-sk` (renamed from `slovak-habitat-explorer`, earlier `Forest-explorer`; git redirects, GitHub Pages does not)
**Live:** https://mrkva.github.io/habitat-explorer-sk/

## Project structure

```
index.html            — Entire app (HTML + CSS + JS inline)
sw.js                 — Service worker (app shell + map tile caching)
lib/leaflet/          — Leaflet 1.9.4, vendored (no CDN at runtime)
lib/sk-border.js      — Outline of Slovakia for the grey mask (generated, do not edit)
data/*.pack           — Binary data packs read by the app (stands, lestypy, geo, chu)
data/names.en.json    — English names of forest types and geological units (hand-maintained, Slovak -> English)
data/packs.json       — Manifest of the packs and the names file (file, bytes, hash, version)
data/{src}/12/x/y.json— Raw GeoJSON tiles (lestypy, geo), input of build_packs.py only; data/jprl/ is unused legacy
scripts/hxpack.py         — Pack format writer + manifest update (shared)
scripts/build_stands.py   — Builds data/stands.pack from NLC open data (age, species, 8 m geometry)
scripts/build_protection.py — Builds data/chu.pack from ŠOP SR open data (protected areas, degrees of protection)
scripts/generate_tiles.py — Downloads the raw lestypy/geo tiles from the ArcGIS servers
scripts/build_packs.py    — Builds lestypy.pack and geo.pack from the raw tiles
scripts/check_names.py    — Reports pack names missing from names.en.json, lists the file in the manifest
scripts/build_border.py   — Builds lib/sk-border.js from NLC forest regions (needs shapely, pyproj)
.github/workflows/refresh-data.yml — Yearly/manual: generate tiles, build packs, commit
manifest.json, icon-*.png — PWA manifest and icons
```

## Development

- **No build step.** Edit `index.html` / `sw.js` directly. Vanilla JS + Leaflet.
- **Branch:** `main` only; the live site deploys from it.
- **After changing `index.html` only:** nothing else to do. The service worker serves the cached page, refetches it in the background and shows "New version ready — tap to reload" when it differs.
- **After changing `sw.js` or files in `lib/`:** bump `VERSION` in `sw.js`.
- **After editing `data/names.en.json`:** run `python3 scripts/check_names.py` (updates its hash in `packs.json`) and commit both.
- **After changing data:** run `python3 scripts/build_packs.py` (types, geology) or `python3 scripts/build_stands.py --download DIR` (stands; needs `pip install numpy shapely pyproj`, downloads ~470 MB) and commit the packs + `packs.json`. No version bump needed (packs are addressed by content hash).
- **Nature protection data:** `python3 scripts/build_protection.py --download DIR` (same Python packages, downloads ~100 MB of GeoJSON from the ŠOP SR WFS, about a minute to build), commit `data/chu.pack` + `packs.json`. Not part of the yearly workflow; run it by hand. The server answers 403 to the default User-Agent of curl/urllib (the script sends an ordinary one).
- **Stands data is yearly:** NLC publishes a new dataset per year under a new catalogue id. Update `DATASETS` in `build_stands.py`. Files sit behind SharePoint share links that need the redirect cookies (handled in the script). The description CSV is Windows-1250 although declared UTF-8; the GeoPackage is EPSG:5514.
- **Testing:** needs a static server with HTTP Range support (`python -m http.server` has none; the app then falls back to downloading whole packs). The source map servers must be mocked or reachable.

## Architecture

### Map layers

Base maps: OpenStreetMap (default), Esri satellite. WMS overlays (the EEA EUNIS habitat overlay and tap lookup were removed in December 2026 at the owner's request while the EEA service answered only 503; the commit that removed them shows what to bring back):

| ID    | Name                 | Server                                                        | Default |
|-------|----------------------|---------------------------------------------------------------|---------|
| drev  | Tree species         | gis.nlcsk.org/.../Inspire/DrevinoveZlozenie                   | ON      |
| geo   | Geological map 1:50k | ags.geology.sk/.../WebServices/GM50                           | off     |

View, base map, overlays and opacities are remembered in `localStorage` (`hx.*` keys).

Everything outside Slovakia is greyed out: one polygon (world with the country cut out) in its own pane `mask` (z-index 350: above all map pictures, below the position dot and popups, no pointer events). The outline is `window.SK_BORDER` from `lib/sk-border.js`, an encoded polyline accurate to ~20 m; if the file is missing the map just has no mask.

### Tap to identify

Every tap asks all sources, whatever layers are shown. The popup renders progressively: each section starts as a heading with a spinner.

**The popup must fit a phone screen without scrolling.** One line per fact, 12–15 px type, the source link at the right edge of each section heading (with `±200 m` when the answer comes from simplified boundaries), no explanatory sentences (those belong in the help panel). Its width and auto-pan padding keep it clear of the buttons, which are drawn above popups (left column 50 px, layer button 62 px from the top). Check new content with a 375×667 viewport.

| Slot  | Pack      | Live service (ArcGIS REST identify)         | Shows |
|-------|-----------|----------------------------------------------|-------|
| stand | `stands`  | gis.nlcsk.org `MPRV/JPRL_ZBGIS` (fallback only) | age + species per storey, category H/O/U, stand number, area, other forest land kind |
| type  | `lestypy` | gis.nlcsk.org `Inspire/LesneTypy`            | forest type, HSLT, vegetation zone |
| geo   | `geo`     | none: the GM50 service stopped publishing descriptions (index codes only) | Popis, Útvar, Vek1, Súvrstvie |
| prot  | `chu`     | none                                         | degree of protection, NP / CHKO / reserves with their kind, Natura 2000 sites |

- The **pack answer is shown immediately**. For forest type, when online, the **live answer replaces it** (an empty live answer counts: "nothing here"); if the live service fails, the pack answer stays with a "simplified boundaries" note. For stands the pack is authoritative (it is accurate to ~8 m and the only source of age/species); the live service is asked only when the pack cannot be read (`liveIsFallback`). The live service returns category as a label ("lesy hospodárske"), not a code.
- **Age:** `VEK` in the source is the storey's age in the plan's first year (`RZP`, 2016–2025). The app shows `VEK + (current year − RZP)` and says which plan year it comes from. Main storey = storey 0, else the largest of 1–4; storey 9 = scattered older trees. Species abbreviations follow NLC's list for stand descriptions (https://gis.nlcsk.org/IBULH/Zoznam%20drevin.pdf; `SPECIES` map in index.html with Slovak and English names; `TS` is not in that list, unknown codes are shown raw).
- Live identify uses a synthetic 0.001° extent / 101 px display so tolerance is ~2 m at every zoom.
- `lestypy` and `geo` polygons were simplified at 0.002° (~200 m) by `generate_tiles.py`; taps that fall in a sliver between polygons snap to the nearest polygon within the pack's `snap` distance (geology says so).
- **Nature protection** (`protectionHtml`): the `chu` pack holds named areas (`c` category code, `n` name) and, separately, degree polygons (`d` = 2–5, merged per degree). Degree shown = highest degree polygon at the point. No degree polygon: 1st degree (Act 543/2002 §12: the whole country outside protected areas), also inside Natura 2000 bird areas, which have no degrees of their own; but inside a national area (NP, CHKO, reserve...) with no degree polygon the popup says the source gives none, since ŠOP's degree layer lags behind newly declared areas (e.g. some parts of PR Pralesy Slovenska). A point in no polygon gets the section only when it is inside `SK_BORDER` (`inSlovakia()`); the pack grid reaches across the border. Polygons are cut to the tiles and the pack's `snap` is 0: outside is outside. Simplified to 3 m.
- All strings from data or services go through `esc()` before entering HTML.

### Go to coordinates

The target button opens `#goto-panel`; `parseCoords(text)` returns `{lat, lng}` (WGS 84) or `null`, then the map moves there and `identify()` runs as for a tap. Understood: decimal degrees (decimal point or comma, any separator), degrees-minutes(-seconds), hemisphere letters before or after including Slovak ones (`s. š.`, `v. d.`, `S` = sever unless paired with E/W, `J`, `V`, `Z`), UTM, MGRS, S-JTSK (either order, with or without minus signs), `geo:` addresses and links from Google Maps, Mapy.com/Mapy.cz, OpenStreetMap, Apple Maps. Without letters the order is lat, lng unless only lng, lat fits (or only that lands in Slovakia). Short links (`maps.app.goo.gl/...`) carry no coordinates and cannot be read. No place-name search: that would need a geocoding service.

The projections are written out in the page (no library): UTM by Krüger series, Krovak inverse plus the 7-parameter shift EPSG "S-JTSK to WGS 84 (4)", which is what pyproj picks for Slovakia and what the packs were built with (checked against pyproj: S-JTSK within 0.1 m, UTM within 0.02 m). The field's font is 16 px on purpose: smaller makes iOS zoom the page on focus.

### Languages

Slovak and English, switched in place (button on the map, or in the help panel) and remembered in `localStorage hx.lang`. First launch: the first Slovak, Czech (→ Slovak) or English entry in `navigator.languages`, else English.

- Interface text: the `T` table (`T.en`, `T.sk`, same keys; values are strings or functions) read through `t(key, ...args)`. Static elements carry `data-t` (text) or `data-t-title` (title + aria-label); `applyLang()` fills them, rebuilds the layer menu, the open popup and the open panels. **Every new user-facing string goes into both `T.en` and `T.sk`**; never write display text inline.
- Numbers shown to the user go through `dec()` (decimal comma in Slovak). Coordinates keep the decimal point, they are meant to be copied.
- Names that come with the data: species (`SPECIES`), land kinds (`KIND_EN`), geological unit and age (`GEO_UNIT_EN`, `GEO_WORD_EN`, word-for-word), kinds of protected areas (`prot_<code>` keys in `T`; codes in `PROT_ORDER`, assigned by `build_protection.py`). Names of protected areas are proper names and stay as published.
- Forest type and HSLT names, geological descriptions and formation names (~2,400 distinct strings, published only in Slovak): `data/names.en.json`, one flat table Slovak -> English, the app's own translation. It is listed in `packs.json` as `names-en`, so "Save data for offline" stores it with the packs; `loadNames()` fetches it only when English is shown, `named()` falls back to the Slovak name for anything missing or not yet loaded. Live forest type answers are looked up in the same table by their Slovak name.

### Data packs (`HXP1`)

Format is documented at the top of `scripts/hxpack.py`. Per pack: magic, JSON header (grid, attribute schema, string dictionaries), directory of tile offsets, then one varint/delta-encoded blob per zoom-12 tile. Attributes are `dict`, `num` or `group` (repeated nested fields, used for storeys and species). Keep headers small: online they are fetched whole before the first tap. Point-in-polygon is even-odd over all rings (holes and multi-part polygons).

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

- Green (#1a5c1a) forest, brown (#8b5e3c) geology, teal (#0f766e) nature protection, blue (#2563eb) position
- System font stack; default cursor instead of Leaflet's grab cursor
- Mobile first: no user scaling, standalone PWA, `env(safe-area-inset-*)` on all controls
