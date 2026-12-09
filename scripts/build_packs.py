#!/usr/bin/env python3
"""Pack the GeoJSON data tiles into compact binary files the app reads directly.

Input : data/{source}/12/{x}/{y}.json   (written by generate_tiles.py)
Output: data/{source}.pack              (one file per source)
        data/packs.json                 (manifest the app fetches first)

Why: the raw tiles are ~600 MB of JSON in ~3900 files. Packed they are ~25 MB
in 3 files, so "save for offline" is a few seconds instead of thousands of
requests, and online a tap costs one small HTTP Range request per source.

Pack layout (little endian):
    0   4   magic "HXP1"
    4   4   uint32 header length H
    8   H   header, UTF-8 JSON (grid, attribute schema, string dictionaries)
    ..      directory: (nx*ny + 1) uint32 offsets into the tile section
    ..      tile section: one blob per z12 tile, row-major (x fastest)

Tile blob (all numbers are unsigned LEB128 varints, "z" = zigzag signed):
    nFeatures
    z ox, z oy      tile origin, relative to header.ox / header.oy
    per feature:
        one varint per attribute in header.attrs
            dict attr: index into header.dicts[name], 0 = missing
            num  attr: value + 1, 0 = missing
        nRings
        per ring: nPoints, then nPoints (z dx, z dy) pairs in units of
            1/header.q degrees. The first pair is relative to the tile
            origin, the rest to the previous point. Rings are
            stored open (no repeated closing point).

A point is inside a feature when it is inside an odd number of its rings,
which handles both holes and multi-part polygons.

Usage:
    python3 scripts/build_packs.py [--source jprl|lestypy|geo]

Requires: Python 3.8+ (stdlib only)
"""

import argparse
import datetime
import hashlib
import json
import math
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, 'data')

# Must match generate_tiles.py
SK_SOUTH, SK_NORTH = 47.73, 49.61
SK_WEST, SK_EAST = 16.83, 22.57
ZOOM = 12

Q = 10000  # coordinate units per degree (source tiles carry 4 decimals)
OX, OY = int(round(SK_WEST * Q)), int(round(SK_SOUTH * Q))  # global origin

# Each source: attributes to keep, and where to find them in the tile
# properties (first present name wins; names differ between regenerations).
# "snap" is how far (in degrees) the app may reach for the nearest polygon
# when a tap lands in a sliver between simplified polygons.
SOURCES = {
    'jprl': {
        'snap': 0.0005,
        'attrs': [
            ('kl', 'dict', ['Kategória lesa', 'Kategoria lesa', 'KL']),
            ('area', 'num', ['Výmera v m2', 'Vymera v m2', 'Plocha']),
        ],
    },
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


def latlng_to_tile(lat, lng, z):
    n = 2 ** z
    x = int((lng + 180) / 360 * n)
    lat_rad = math.radians(lat)
    y = int((1 - math.log(math.tan(lat_rad) + 1 / math.cos(lat_rad)) / math.pi) / 2 * n)
    return x, y


def tile_sw(x, y, z):
    """South-west corner of a tile as (lng, lat)."""
    n = 2 ** z
    west = x / n * 360 - 180
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return west, south


def varint(n, out):
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def zigzag(n):
    return (n << 1) if n >= 0 else ((-n << 1) - 1)


def pick(props, names):
    for name in names:
        v = props.get(name)
        if isinstance(v, str):
            v = v.strip()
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

    x0, y0 = latlng_to_tile(SK_NORTH, SK_WEST, ZOOM)
    x1, y1 = latlng_to_tile(SK_SOUTH, SK_EAST, ZOOM)
    nx, ny = x1 - x0 + 1, y1 - y0 + 1

    dicts = {a[0]: {} for a in spec['attrs'] if a[1] == 'dict'}
    blobs = []
    stats = {'tiles': 0, 'features': 0, 'rings': 0, 'points': 0, 'dropped': 0}
    newest = 0.0

    for ty in range(y0, y1 + 1):
        for tx in range(x0, x1 + 1):
            path = os.path.join(src_dir, str(tx), f'{ty}.json')
            if not os.path.exists(path):
                blobs.append(b'')
                continue
            newest = max(newest, os.path.getmtime(path))
            with open(path, encoding='utf-8') as f:
                features = json.load(f).get('features', [])

            west, south = tile_sw(tx, ty, ZOOM)
            ox, oy = int(math.floor(west * Q)), int(math.floor(south * Q))

            body = bytearray()
            count = 0
            for feat in features:
                geom = feat.get('geometry') or {}
                if geom.get('type') == 'MultiPolygon':
                    raw = [r for poly in geom.get('coordinates', []) for r in poly]
                else:
                    raw = geom.get('coordinates') or []
                rings = [r for r in (clean_ring(r) for r in raw) if r]
                if not rings:
                    stats['dropped'] += 1
                    continue

                props = feat.get('properties') or {}
                for key, kind, names in spec['attrs']:
                    v = pick(props, names)
                    if v is None:
                        varint(0, body)
                    elif kind == 'dict':
                        d = dicts[key]
                        s = str(v)
                        if s not in d:
                            d[s] = len(d) + 1
                        varint(d[s], body)
                    else:
                        varint(max(0, int(round(float(v)))) + 1, body)

                varint(len(rings), body)
                for pts in rings:
                    varint(len(pts), body)
                    px, py = ox, oy
                    for (qx, qy) in pts:
                        varint(zigzag(qx - px), body)
                        varint(zigzag(qy - py), body)
                        px, py = qx, qy
                    stats['points'] += len(pts)
                stats['rings'] += len(rings)
                count += 1

            if count:
                head = bytearray()
                varint(count, head)
                # The origin is written out rather than recomputed by the
                # reader, so decoding never depends on two platforms rounding
                # the mercator maths identically.
                varint(zigzag(ox - OX), head)
                varint(zigzag(oy - OY), head)
                blobs.append(bytes(head) + bytes(body))
                stats['tiles'] += 1
                stats['features'] += count
            else:
                blobs.append(b'')

    built = datetime.date.fromtimestamp(newest).isoformat() if newest else None
    header = {
        'v': 1,
        'source': name,
        'zoom': ZOOM,
        'x0': x0, 'y0': y0, 'nx': nx, 'ny': ny,
        'q': Q, 'ox': OX, 'oy': OY,
        'snap': spec['snap'],
        'attrs': [{'name': a[0], 'type': a[1]} for a in spec['attrs']],
        'dicts': {k: [s for s, _ in sorted(d.items(), key=lambda kv: kv[1])]
                  for k, d in dicts.items()},
    }
    header_bytes = json.dumps(header, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

    offsets = [0]
    for b in blobs:
        offsets.append(offsets[-1] + len(b))
    directory = struct.pack(f'<{len(offsets)}I', *offsets)

    head_len = 8 + len(header_bytes) + len(directory)
    out_path = os.path.join(DATA_DIR, f'{name}.pack')
    sha = hashlib.sha256()
    with open(out_path, 'wb') as f:
        for chunk in [b'HXP1', struct.pack('<I', len(header_bytes)), header_bytes, directory] + blobs:
            f.write(chunk)
            sha.update(chunk)

    size = os.path.getsize(out_path)
    print(f'  {name}: {stats["tiles"]} tiles, {stats["features"]} features, '
          f'{stats["points"]} points, {stats["dropped"]} degenerate dropped '
          f'-> {size / 1048576:.1f} MB (head {head_len / 1024:.0f} KB)')
    return {'id': name, 'file': f'{name}.pack', 'bytes': size, 'head': head_len,
            'hash': sha.hexdigest()[:16]}


def main():
    parser = argparse.ArgumentParser(description='Build binary data packs from GeoJSON tiles')
    parser.add_argument('--source', choices=list(SOURCES.keys()),
                        help='Rebuild a single source (others keep their manifest entry)')
    args = parser.parse_args()

    manifest_path = os.path.join(DATA_DIR, 'packs.json')
    entries = {}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding='utf-8') as f:
            entries = {p['id']: p for p in json.load(f).get('packs', [])}

    print('Building packs...')
    for name, spec in SOURCES.items():
        if args.source and name != args.source:
            continue
        entry = build(name, spec)
        if entry:
            entries[name] = entry

    packs = [entries[n] for n in SOURCES if n in entries]
    if not packs:
        print('No packs built.')
        return 1

    # The version changes whenever any pack's bytes change, so the app can
    # tell a saved copy is out of date.
    version = hashlib.sha256('|'.join(p['hash'] for p in packs).encode()).hexdigest()[:12]
    manifest = {
        'version': version,
        'built': datetime.date.today().isoformat(),
        'packs': packs,
    }
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=1)
        f.write('\n')
    total = sum(p['bytes'] for p in packs)
    print(f'Manifest: version {version}, {len(packs)} packs, {total / 1048576:.1f} MB total')
    return 0


if __name__ == '__main__':
    sys.exit(main())
