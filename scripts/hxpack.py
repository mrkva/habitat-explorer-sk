"""Writer for the binary data packs the app reads (format "HXP1").

Used by build_packs.py (forest types, geology) and build_stands.py (stands).

Pack layout (little endian):
    0   4   magic "HXP1"
    4   4   uint32 header length H
    8   H   header, UTF-8 JSON (grid, attribute schema, string dictionaries)
    ..      directory: (nx*ny + 1) uint32 offsets into the tile section
    ..      tile section: one blob per zoom-12 tile, row-major (x fastest)

Tile blob (all numbers are unsigned LEB128 varints, "z" = zigzag signed):
    nFeatures
    z ox, z oy      tile origin, relative to header.ox / header.oy
    per feature:
        attributes, in the order of header.attrs:
            dict  : index into header.dicts[name] + 1, 0 = missing
            num   : value + 1, 0 = missing
            group : item count, then for each item its own fields in order
        nRings
        per ring: nPoints, then nPoints (z dx, z dy) pairs in units of
            1/header.q degrees. The first pair is relative to the tile
            origin, the rest to the previous point. Rings are stored open
            (no repeated closing point).

A point is inside a feature when it is inside an odd number of its rings,
which handles both holes and multi-part polygons.
"""

import datetime
import hashlib
import json
import math
import os
import struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, 'data')

# Slovakia, slightly padded. Must match generate_tiles.py
SK_SOUTH, SK_NORTH = 47.73, 49.61
SK_WEST, SK_EAST = 16.83, 22.57
ZOOM = 12

# Order of the packs in the manifest (and of the download in the app)
PACK_ORDER = ['stands', 'lestypy', 'geo']


def latlng_to_tile(lat, lng, z=ZOOM):
    n = 2 ** z
    x = int((lng + 180) / 360 * n)
    lat_rad = math.radians(lat)
    y = int((1 - math.log(math.tan(lat_rad) + 1 / math.cos(lat_rad)) / math.pi) / 2 * n)
    return x, y


def tile_bounds(x, y, z=ZOOM):
    """(west, south, east, north) of a tile in degrees."""
    n = 2 ** z
    lat = lambda ty: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * ty / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def grid():
    """(x0, y0, nx, ny) of the zoom-12 tiles covering the country."""
    x0, y0 = latlng_to_tile(SK_NORTH, SK_WEST)
    x1, y1 = latlng_to_tile(SK_SOUTH, SK_EAST)
    return x0, y0, x1 - x0 + 1, y1 - y0 + 1


def varint(n, out):
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def zigzag(n):
    return (n << 1) if n >= 0 else ((-n << 1) - 1)


class PackWriter:
    """Collects features tile by tile and writes one .pack file.

    attrs: [{'name': ..., 'type': 'dict' | 'num' | 'group', 'fields': [...]}]
    snap : how far (degrees) the app may reach for the nearest polygon when a
           tap lands in a sliver between polygons
    q    : coordinate units per degree
    """

    def __init__(self, name, attrs, snap, q=10000):
        self.name, self.attrs, self.snap, self.q = name, attrs, snap, q
        self.ox, self.oy = int(round(SK_WEST * q)), int(round(SK_SOUTH * q))
        self.x0, self.y0, self.nx, self.ny = grid()
        self.dicts = {}
        self._register(attrs)
        self.tiles = {}
        self.features = self.points = 0

    def _register(self, fields):
        for f in fields:
            if f['type'] == 'dict':
                self.dicts.setdefault(f['name'], {})
            elif f['type'] == 'group':
                self._register(f['fields'])

    def _attrs(self, fields, values, out):
        for f in fields:
            v = values.get(f['name'])
            if f['type'] == 'group':
                items = v or []
                varint(len(items), out)
                for item in items:
                    self._attrs(f['fields'], item, out)
            elif v is None:
                varint(0, out)
            elif f['type'] == 'dict':
                d = self.dicts[f['name']]
                s = str(v)
                if s not in d:
                    d[s] = len(d) + 1
                varint(d[s], out)
            else:
                varint(max(0, int(round(float(v)))) + 1, out)

    def origin(self, tx, ty):
        west, south, _, _ = tile_bounds(tx, ty)
        return int(math.floor(west * self.q)), int(math.floor(south * self.q))

    def add(self, tx, ty, values, rings):
        """Add a feature to a tile. rings: lists of (qx, qy) integer points,
        open, at least 3 points each."""
        if not (0 <= tx - self.x0 < self.nx and 0 <= ty - self.y0 < self.ny):
            return
        ox, oy = self.origin(tx, ty)
        out = bytearray()
        self._attrs(self.attrs, values, out)
        varint(len(rings), out)
        for pts in rings:
            varint(len(pts), out)
            px, py = ox, oy
            for qx, qy in pts:
                varint(zigzag(qx - px), out)
                varint(zigzag(qy - py), out)
                px, py = qx, qy
            self.points += len(pts)
        self.tiles.setdefault((tx, ty), []).append(bytes(out))
        self.features += 1

    def write(self, path=None):
        """Write the pack; returns its manifest entry."""
        path = path or os.path.join(DATA_DIR, self.name + '.pack')
        blobs = []
        for ty in range(self.y0, self.y0 + self.ny):
            for tx in range(self.x0, self.x0 + self.nx):
                feats = self.tiles.get((tx, ty))
                if not feats:
                    blobs.append(b'')
                    continue
                head = bytearray()
                varint(len(feats), head)
                # Written out rather than recomputed by the reader, so decoding
                # never depends on two platforms rounding mercator maths alike.
                ox, oy = self.origin(tx, ty)
                varint(zigzag(ox - self.ox), head)
                varint(zigzag(oy - self.oy), head)
                blobs.append(bytes(head) + b''.join(feats))

        header = {
            'v': 1, 'source': self.name, 'zoom': ZOOM,
            'x0': self.x0, 'y0': self.y0, 'nx': self.nx, 'ny': self.ny,
            'q': self.q, 'ox': self.ox, 'oy': self.oy,
            'snap': self.snap,
            'attrs': self.attrs,
            'dicts': {k: [s for s, _ in sorted(d.items(), key=lambda kv: kv[1])]
                      for k, d in self.dicts.items()},
        }
        header_bytes = json.dumps(header, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        offsets = [0]
        for b in blobs:
            offsets.append(offsets[-1] + len(b))
        directory = struct.pack(f'<{len(offsets)}I', *offsets)

        sha = hashlib.sha256()
        with open(path, 'wb') as f:
            for chunk in [b'HXP1', struct.pack('<I', len(header_bytes)), header_bytes, directory] + blobs:
                f.write(chunk)
                sha.update(chunk)
        size = os.path.getsize(path)
        head_len = 8 + len(header_bytes) + len(directory)
        print(f'  {self.name}: {len(self.tiles)} tiles, {self.features} features, {self.points} points '
              f'-> {size / 1048576:.1f} MB (head {head_len / 1024:.0f} KB, '
              f'largest tile {max(len(b) for b in blobs) / 1024:.0f} KB)')
        return {'id': self.name, 'file': os.path.basename(path), 'bytes': size, 'head': head_len,
                'hash': sha.hexdigest()[:16]}


def update_manifest(new_entries, remove=()):
    """Merge pack entries into data/packs.json. The version changes whenever
    any pack's bytes change, so the app can tell a saved copy is out of date."""
    path = os.path.join(DATA_DIR, 'packs.json')
    entries = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            entries = {p['id']: p for p in json.load(f).get('packs', [])}
    for e in new_entries:
        entries[e['id']] = e
    for name in remove:
        entries.pop(name, None)
    order = PACK_ORDER + sorted(set(entries) - set(PACK_ORDER))
    packs = [entries[n] for n in order if n in entries]
    version = hashlib.sha256('|'.join(p['hash'] for p in packs).encode()).hexdigest()[:12]
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'version': version, 'built': datetime.date.today().isoformat(), 'packs': packs}, f, indent=1)
        f.write('\n')
    total = sum(p['bytes'] for p in packs)
    print(f'Manifest: version {version}, {len(packs)} packs, {total / 1048576:.1f} MB total')
