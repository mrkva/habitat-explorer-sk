#!/usr/bin/env python3
"""Pack the GeoJSON data tiles into compact binary files the app reads directly.

Input : data/{source}/12/{x}/{y}.json   (written by generate_tiles.py)
Output: data/{source}.pack              (one file per source)
        data/packs.json                 (manifest the app fetches first)

Why: the raw tiles are hundreds of MB of JSON in thousands of files. Packed
they are a few MB per source, so "save for offline" is a few seconds instead
of thousands of requests, and online a tap costs one small HTTP Range request
per source. The format is described in hxpack.py.

Forest stands are not built here: they come from NLC's open data, see
build_stands.py.

Usage:
    python3 scripts/build_packs.py [--source lestypy|geo]

Requires: Python 3.8+ (stdlib only)
"""

import argparse
import json
import os
import sys

import check_names
from hxpack import DATA_DIR, ZOOM, PackWriter, grid, update_manifest

Q = 10000  # coordinate units per degree (source tiles carry 4 decimals)

# Each source: attributes to keep, and where to find them in the tile
# properties (first present name wins; names differ between regenerations).
SOURCES = {
    'lestypy': {
        'snap': 0.0005,
        'attrs': [
            ('lt', 'dict', ['Hlavny lesny typ', 'Nazov lesneho typu 1', 'hlLT', 'NLT1']),
            ('lt2', 'dict', ['Nazov lesneho typu 2']),
            ('hslt', 'dict', ['Nazov HSLT', 'NHSLT']),
            ('kl', 'dict', ['Kod kategorie lesa', 'KAT']),
            ('lvs', 'num', ['Kod Lesneho vegetacneho stupna']),
            ('er', 'num', ['Kod ekologickeho radu']),
        ],
    },
    'geo': {
        'snap': 0.002,
        'attrs': [
            ('popis', 'dict', ['Popis', 'popis']),
            ('utvar', 'dict', ['Útvar', 'Utvar', 'utv']),
            ('vek', 'dict', ['Vek1', 'vek1']),
            ('suv', 'dict', ['Súvrstvie', 'Suvrstvie', 'ksuvrstvie']),
        ],
    },
}

MISSING = (None, '', ' ', '-', 'Null', 'None')

# The geological service delivers a few names with Windows-1250 letters read
# as Latin-1 ("ïumbiersky", "Grúòa") and with non-breaking spaces.
FIX_CHARS = str.maketrans({'ï': 'ď', 'ò': 'ň', '\xa0': ' '})


def pick(props, names):
    for name in names:
        v = props.get(name)
        if isinstance(v, str):
            v = v.translate(FIX_CHARS).strip()
        if v not in MISSING:
            return v
    return None


def clean_ring(ring):
    """Quantise, drop consecutive duplicates and the closing point."""
    pts = []
    for p in ring:
        q = (int(round(p[0] * Q)), int(round(p[1] * Q)))
        if not pts or pts[-1] != q:
            pts.append(q)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    return pts if len(pts) >= 3 else None


def build(name, spec):
    src_dir = os.path.join(DATA_DIR, name, str(ZOOM))
    if not os.path.isdir(src_dir):
        print(f'  {name}: no tiles in {src_dir}, skipping')
        return None

    writer = PackWriter(name, [{'name': a[0], 'type': a[1]} for a in spec['attrs']], spec['snap'], Q)
    x0, y0, nx, ny = grid()
    dropped = 0
    for ty in range(y0, y0 + ny):
        for tx in range(x0, x0 + nx):
            path = os.path.join(src_dir, str(tx), f'{ty}.json')
            if not os.path.exists(path):
                continue
            with open(path, encoding='utf-8') as f:
                features = json.load(f).get('features', [])
            for feat in features:
                geom = feat.get('geometry') or {}
                if geom.get('type') == 'MultiPolygon':
                    raw = [r for poly in geom.get('coordinates', []) for r in poly]
                else:
                    raw = geom.get('coordinates') or []
                rings = [r for r in (clean_ring(r) for r in raw) if r]
                if not rings:
                    dropped += 1
                    continue
                props = feat.get('properties') or {}
                writer.add(tx, ty, {a[0]: pick(props, a[2]) for a in spec['attrs']}, rings)
    if dropped:
        print(f'  {name}: {dropped} degenerate features dropped')
    return writer.write()


def main():
    parser = argparse.ArgumentParser(description='Build binary data packs from GeoJSON tiles')
    parser.add_argument('--source', choices=list(SOURCES.keys()),
                        help='Rebuild a single source (others keep their manifest entry)')
    args = parser.parse_args()

    print('Building packs...')
    entries = []
    for name, spec in SOURCES.items():
        if args.source and name != args.source:
            continue
        entry = build(name, spec)
        if entry:
            entries.append(entry)
    if not entries:
        print('No packs built.')
        return 1
    update_manifest(entries)
    check_names.main()      # report names without an English version
    return 0


if __name__ == '__main__':
    sys.exit(main())
