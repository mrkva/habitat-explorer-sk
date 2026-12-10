#!/usr/bin/env python3
"""Build data/chu.pack: protected areas and the degree of nature protection.

Source: open data of Štátna ochrana prírody SR (ŠOP SR, State Nature
Conservancy), licence CC BY 4.0, served as WFS by https://www.sopsr.sk/geoserver
and listed in the national open data catalogue (data.slovensko.sk):

    chranene_objekty:chranene_uzemia_vchu   national parks, their buffer zones,
                                            protected landscape areas
    chranene_objekty:chranene_uzemia_mchu   reserves, monuments, protected sites
                                            and their buffer zones
    chranene_objekty:chranene_uzemia_uev    Natura 2000 sites of Community importance
    chranene_objekty:chranene_uzemia_chvu   Natura 2000 special protection areas (birds)
    sz:sz_protection_degree                 degree of protection 2-5 (zones included)

The pack holds two kinds of features:
    named areas   c = category, n = name
    degrees       d = degree of protection; polygons of one degree are merged
Where no degree polygon lies, the 1st degree applies (the whole country
outside protected areas, Act 543/2002 §12); the app says so only when the
point is in no named area either.

Unlike the other packs, polygons are cut to the tiles (a national park covers
hundreds of them) and nothing snaps to a nearby polygon: outside is outside.

Usage:
    python3 scripts/build_protection.py --download WORKDIR   # fetch + build
    python3 scripts/build_protection.py --dir WORKDIR        # build from fetched files

Requires: Python 3.9+, numpy, shapely >= 2.1, pyproj
"""

import argparse
import collections
import json
import os
import sys
import urllib.request

import numpy as np
import pyproj
import shapely

from hxpack import PackWriter, grid, tile_bounds, update_manifest

WFS = ('https://www.sopsr.sk/geoserver/{ws}/ows?service=WFS&version=2.0.0&request=GetFeature'
       '&typeNames={ws}:{layer}&outputFormat=application/json')
# The server refuses urllib's and curl's default User-Agent
USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) data-build'

AREAS = [
    ('chranene_objekty', 'chranene_uzemia_vchu'),
    ('chranene_objekty', 'chranene_uzemia_mchu'),
    ('chranene_objekty', 'chranene_uzemia_uev'),
    ('chranene_objekty', 'chranene_uzemia_chvu'),
]
DEGREES = ('sz', 'sz_protection_degree')

# ŠOP's category numbers -> the codes the app knows (PROT_ORDER in index.html)
CATEGORY = {
    1: 'NPR', 2: 'PR', 3: 'NPP', 4: 'PP', 5: 'CHA', 13: 'CHKP',
    6: 'OP', 7: 'OP',                 # buffer zones of the small areas
    8: 'NP', 9: 'OPNP', 10: 'CHKO',
    20: 'CHVU', 21: 'UEV',
}

Q = 50000          # coordinate units per degree (about 2.2 m north, 1.5 m east)
TOLERANCE = 3.0    # simplification, metres
SRC_CRS = 5514     # S-JTSK / Krovak East North, what the service stores

ATTRS = [
    {'name': 'c', 'type': 'dict'},   # category code
    {'name': 'n', 'type': 'dict'},   # name
    {'name': 'd', 'type': 'num'},    # degree of protection (degree features only)
]


def fetch(workdir):
    os.makedirs(workdir, exist_ok=True)
    for ws, layer in AREAS + [DEGREES]:
        dest = os.path.join(workdir, layer + '.json')
        print(f'Downloading {ws}:{layer}...')
        req = urllib.request.Request(WFS.format(ws=ws, layer=layer), headers={'User-Agent': USER_AGENT})
        with urllib.request.urlopen(req, timeout=600) as r, open(dest + '.part', 'wb') as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(dest + '.part', dest)


def read_layer(workdir, layer):
    """(geometries in S-JTSK, properties) of the features that have a geometry."""
    with open(os.path.join(workdir, layer + '.json'), encoding='utf-8') as f:
        data = json.load(f)
    crs = ((data.get('crs') or {}).get('properties') or {}).get('name', '')
    if not crs.endswith(':' + str(SRC_CRS)):
        raise SystemExit(f'{layer}: expected EPSG:{SRC_CRS}, got {crs!r}')
    feats = [f for f in data['features'] if f.get('geometry')]
    geoms = shapely.from_geojson([json.dumps(f['geometry']) for f in feats])
    return shapely.make_valid(geoms), [f['properties'] for f in feats]


def polygons_only(geoms):
    """make_valid and overlay can leave lines and points behind."""
    out = []
    for g in np.atleast_1d(geoms):
        parts = [p for p in shapely.get_parts(g) if p.geom_type == 'Polygon' and not p.is_empty]
        out.append(shapely.multipolygons(parts) if parts else shapely.Polygon())
    return np.array(out, dtype=object)


def read_areas(workdir):
    geoms, values = [], []
    for _, layer in AREAS:
        g, props = read_layer(workdir, layer)
        kept = 0
        for geom, p in zip(g, props):
            if (p.get('STATUS') or 'active') != 'active':
                continue
            name = ' '.join(str(p.get('SITETITLE_SK') or '').split())
            cat = CATEGORY.get(p.get('CATEGORY'))
            if not name or not cat:
                print(f'  skipped: category {p.get("CATEGORY")!r}, name {name!r}')
                continue
            geoms.append(geom)
            values.append({'c': cat, 'n': name})
            kept += 1
        print(f'  {layer}: {kept} areas')
    return polygons_only(np.array(geoms, dtype=object)), values


def read_degrees(workdir):
    """One geometry per degree, higher degrees cut out of the lower ones so
    that they do not overlap."""
    g, props = read_layer(workdir, DEGREES[1])
    by = collections.defaultdict(list)
    for geom, p in zip(g, props):
        d = p.get('stupen')
        if d in (2, 3, 4, 5):
            by[d].append(geom)
        elif d not in (None, 1):
            raise SystemExit(f'unexpected degree of protection {d!r}')
    degrees = sorted(by, reverse=True)
    merged, above = [], None
    for d in degrees:
        u = shapely.union_all(by[d])
        if above is not None:
            u = shapely.difference(u, above)
        above = u if above is None else shapely.union(above, u)
        merged.append(u)
    merged = polygons_only(np.array(merged, dtype=object))
    for d, u in zip(degrees, merged):
        print(f'  degree {d}: {len(by[d])} polygons, {u.area / 1e6:.0f} km2')
    total = sum(u.area for u in merged) / 1e6
    # 12,578 km2 in 2025; a different order of magnitude means the layer changed
    if not 9000 < total < 17000:
        raise SystemExit(f'degrees of protection cover {total:.0f} km2, expected about 12,500')
    return merged, degrees


def to_wgs(geoms):
    tr = pyproj.Transformer.from_crs(SRC_CRS, 4326, always_xy=True)
    return shapely.transform(geoms, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1])))


def to_rings(geom):
    """Rings of a (multi)polygon as lists of quantised (x, y), open."""
    out = []
    rings = shapely.get_rings(shapely.get_parts(geom))
    for ring in rings:
        pts = []
        for x, y in np.rint(shapely.get_coordinates(ring) * Q).astype(np.int64).tolist():
            if not pts or pts[-1] != (x, y):
                pts.append((x, y))
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) >= 3:
            out.append(pts)
    return out


def tiles_of(geom):
    """(tx, ty, rings) for every tile the polygon reaches, cut to the tile."""
    x0, y0, nx, ny = grid()
    west, south, east, north = geom.bounds
    n = 2 ** 12
    tx0 = max(x0, int((west + 180) / 360 * n))
    tx1 = min(x0 + nx - 1, int((east + 180) / 360 * n))
    shapely.prepare(geom)
    for ty in range(y0, y0 + ny):
        _, s, _, nn = tile_bounds(tx0, ty)
        if nn < south or s > north:
            continue
        for tx in range(tx0, tx1 + 1):
            box = shapely.box(*tile_bounds(tx, ty))
            if not geom.intersects(box):
                continue
            piece = box if geom.contains(box) else polygons_only(shapely.intersection(geom, box))[0]
            rings = to_rings(piece)
            if rings:
                yield tx, ty, rings


def main():
    parser = argparse.ArgumentParser(description='Build the nature protection pack from ŠOP SR open data')
    parser.add_argument('--download', metavar='DIR', help='Download the layers into DIR first')
    parser.add_argument('--dir', help='Directory with the downloaded layers')
    parser.add_argument('--tolerance', type=float, default=TOLERANCE, help='Simplification in metres')
    args = parser.parse_args()
    if args.download:
        fetch(args.download)
        args.dir = args.download
    if not args.dir:
        parser.error('give --download DIR or --dir DIR')

    print('Reading protected areas...')
    areas, values = read_areas(args.dir)
    count = collections.Counter(v['c'] for v in values)
    print('  ' + ', '.join(f'{k} {v}' for k, v in sorted(count.items())))
    if count['NP'] < 5 or count['CHKO'] < 5 or count['NPR'] + count['PR'] < 300:
        raise SystemExit('too few national parks, protected landscape areas or reserves: the layers changed')

    print('Reading degrees of protection...')
    merged, degrees = read_degrees(args.dir)

    print(f'Simplifying to {args.tolerance} m...')
    before = shapely.get_num_coordinates(areas).sum() + shapely.get_num_coordinates(merged).sum()
    areas = shapely.simplify(areas, args.tolerance, preserve_topology=True)
    # Degrees border each other; simplify them as one coverage so that shared
    # boundaries stay shared and no slivers open between them.
    if shapely.coverage_is_valid(merged):
        merged = shapely.coverage_simplify(merged, args.tolerance)
    else:
        print('  degrees do not form a clean coverage, simplifying one by one')
        merged = shapely.simplify(merged, args.tolerance, preserve_topology=True)
    after = shapely.get_num_coordinates(areas).sum() + shapely.get_num_coordinates(merged).sum()
    print(f'  {before} -> {after} vertices')
    areas, merged = to_wgs(areas), to_wgs(merged)

    print('Writing pack...')
    writer = PackWriter('chu', ATTRS, 0, Q)
    # Named areas first, large before small, so tiles read naturally in a dump
    for geom, v in zip(areas, values):
        for part in shapely.get_parts(geom):
            for tx, ty, rings in tiles_of(part):
                writer.add(tx, ty, v, rings)
    for geom, d in zip(merged, degrees):
        per_tile = collections.defaultdict(list)
        for part in shapely.get_parts(geom):
            for tx, ty, rings in tiles_of(part):
                per_tile[(tx, ty)].extend(rings)
        for (tx, ty), rings in sorted(per_tile.items()):
            writer.add(tx, ty, {'d': d}, rings)
    update_manifest([writer.write()])
    return 0


if __name__ == '__main__':
    sys.exit(main())
