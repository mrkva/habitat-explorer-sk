# Habitat Explorer SK

Interactive map of Slovak forests and geology. Tap anywhere to identify the habitat, forest type and geological formation at that point. Works offline.

**Live:** [mrkva.github.io/habitat-explorer-sk](https://mrkva.github.io/habitat-explorer-sk/)

## Features

- **Tap to identify** — EUNIS habitat, forest type, HSLT group, vegetation zone, forest category, stand area, geology
- **Works offline** — the forest and geology data for the whole country is a 22 MB download; map tiles you have looked at are kept automatically
- **Overlays** — tree species, EUNIS habitats, geological map 1:50 000, each with adjustable opacity
- **Position** — shows where you are and follows you
- **Installable** — add to the home screen on iOS or Android

## Data sources

| Data | Provider | Used for |
|------|----------|----------|
| Forest stands (JPRL), forest types, tree species | [Národné lesnícke centrum](https://web.nlcsk.org) | overlay, tap info |
| Geological map 1:50 000 | [SGÚDŠ](https://www.geology.sk) | overlay, tap info |
| Ecosystem Type Map v3.1 (EUNIS) | [EEA](https://www.eea.europa.eu) | overlay, tap info (online only) |
| Base map | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, Esri | background |

## Tech

Static site, no build step: [Leaflet](https://leafletjs.com) (vendored in `lib/`), one HTML file, a service worker.

Tap info is answered from compact binary "packs" in `data/*.pack`. Online the app reads only the bytes it needs with HTTP Range requests; saved for offline it reads them from the device. See `CLAUDE.md` for the architecture and `scripts/` for how the data is produced:

```
python3 scripts/generate_tiles.py   # download GeoJSON tiles from the source servers (slow)
python3 scripts/build_packs.py      # pack them into data/*.pack + data/packs.json
```
