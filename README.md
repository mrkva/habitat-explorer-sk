# Habitat Explorer SK

Interactive map of Slovak forests and geology. Tap anywhere to identify the habitat, forest type and geological formation at that point. Works offline.

**Live:** [mrkva.github.io/habitat-explorer-sk](https://mrkva.github.io/habitat-explorer-sk/)

## Features

- **Tap to identify** — EUNIS habitat, forest type, HSLT group, vegetation zone, **stand age and tree species**, forest category, stand number and area, geology
- **Works offline** — the forest and geology data for the whole country is a 50 MB download; map tiles you have looked at are kept automatically
- **Overlays** — tree species, EUNIS habitats, geological map 1:50 000, each with adjustable opacity
- **Position** — shows where you are and follows you
- **Installable** — add to the home screen on iOS or Android
- **Slovak and English** — follows the device language, switch with the SK/EN button; forest type and geology names are translated for English
- **Clear coverage** — everything outside Slovakia is greyed out

## Data sources

| Data | Provider | Used for |
|------|----------|----------|
| Forest stands with age and species: [JPRL 2025](https://data.slovensko.sk/datasety/2896fcca-3332-4d1a-a2bc-fd11c21ac538) + [stand description 2025](https://data.slovensko.sk/datasety/9d34d917-a383-4aa1-845f-cbe4ae92529c), CC BY 4.0 | [Národné lesnícke centrum](https://web.nlcsk.org) | tap info |
| Forest types, tree species map | [Národné lesnícke centrum](https://web.nlcsk.org) | overlay, tap info |
| Geological map 1:50 000 | [ŠGÚDŠ](https://www.geology.sk) | overlay, tap info |
| Ecosystem Type Map v3.1 (EUNIS) | [EEA](https://www.eea.europa.eu) | overlay, tap info (online only) |
| Base map | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, Esri | background |

## Tech

Static site, no build step: [Leaflet](https://leafletjs.com) (vendored in `lib/`), one HTML file, a service worker.

Tap info is answered from compact binary "packs" in `data/*.pack`. Online the app reads only the bytes it needs with HTTP Range requests; saved for offline it reads them from the device. See `CLAUDE.md` for the architecture and `scripts/` for how the data is produced:

```
# forest stands with age and species, from NLC open data (needs numpy, shapely, pyproj)
python3 scripts/build_stands.py --download /tmp/nlc

# forest types and geology, from the ArcGIS servers
python3 scripts/generate_tiles.py   # download GeoJSON tiles (slow)
python3 scripts/build_packs.py      # pack them into data/*.pack + data/packs.json
```

Stand age is the age recorded in the stand's forest management plan (plans start between 2016 and 2025) plus the years since. Stands logged or damaged after their plan started still show the old age.
