# Habitat Explorer SK

Interactive map of Slovak forests, geology and nature protection. Tap anywhere to see the forest type, the age and species of the stand, the geological formation and the protected areas at that point. Works offline.

**Live:** [mrkva.github.io/habitat-explorer-sk](https://mrkva.github.io/habitat-explorer-sk/)

## Features

- **Tap to identify** — forest type, HSLT group, vegetation zone, **stand age and tree species**, forest category, stand number and area, geology, **national park / protected landscape area / reserve, Natura 2000 sites and the degree of protection (1–5)**; one compact popup that fits a phone screen
- **Works offline** — the forest, geology and nature protection data for the whole country is a 54 MB download; map tiles you have looked at are kept automatically
- **Overlays** — tree species, geological map 1:50 000, each with adjustable opacity
- **Position** — shows where you are and follows you
- **Go to coordinates** — type or paste decimal degrees, degrees-minutes-seconds, UTM, MGRS, S-JTSK or a link from Google Maps, Mapy.com or OpenStreetMap; the map moves there and shows the result
- **Installable** — add to the home screen on iOS or Android
- **Slovak and English** — follows the device language, switch with the SK/EN button; forest type and geology names are translated for English
- **Clear coverage** — everything outside Slovakia is greyed out

## Data sources

| Data | Provider | Used for |
|------|----------|----------|
| Forest stands with age and species: [JPRL 2025](https://data.slovensko.sk/datasety/2896fcca-3332-4d1a-a2bc-fd11c21ac538) + [stand description 2025](https://data.slovensko.sk/datasety/9d34d917-a383-4aa1-845f-cbe4ae92529c), CC BY 4.0 | [Národné lesnícke centrum](https://web.nlcsk.org) | tap info |
| Forest types, tree species map | [Národné lesnícke centrum](https://web.nlcsk.org) | overlay, tap info |
| Geological map 1:50 000 | [ŠGÚDŠ](https://www.geology.sk) | overlay, tap info |
| Protected areas, Natura 2000 sites, degrees of protection (open data, CC BY 4.0) | [Štátna ochrana prírody SR](https://www.sopsr.sk) | tap info |
| Base map | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, Esri | background |

## Tech

Static site, no build step: [Leaflet](https://leafletjs.com) (vendored in `lib/`), one HTML file, a service worker.

Tap info is answered from compact binary "packs" in `data/*.pack`. Online the app reads only the bytes it needs with HTTP Range requests; saved for offline it reads them from the device. See `CLAUDE.md` for the architecture and `scripts/` for how the data is produced:

```
# forest stands with age and species, from NLC open data (needs numpy, shapely, pyproj)
python3 scripts/build_stands.py --download /tmp/nlc

# protected areas and degrees of protection, from ŠOP SR open data (needs numpy, shapely, pyproj)
python3 scripts/build_protection.py --download /tmp/sop

# forest types and geology, from the ArcGIS servers
python3 scripts/generate_tiles.py   # download GeoJSON tiles (slow)
python3 scripts/build_packs.py      # pack them into data/*.pack + data/packs.json
```

Stand age is the age recorded in the stand's forest management plan (plans start between 2016 and 2025) plus the years since. Stands logged or damaged after their plan started still show the old age.

The degree of protection is the one published by ŠOP SR (mostly as of 2024). It is for orientation; what is binding is the regulation that declared the area.

The EUNIS habitat lookup and overlay (EEA Ecosystem Type Map) were removed in December 2026 because the EEA map service had stopped answering.
