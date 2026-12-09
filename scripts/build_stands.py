#!/usr/bin/env python3
"""Build data/stands.pack: forest stands with age and tree species.

Source: open data of Národné lesnícke centrum (NLC), licence CC BY 4.0,
published in the national open data catalogue:

    JPRL - priestorové údaje 2025     stand polygons (GeoPackage, S-JTSK)
        https://data.slovensko.sk/datasety/2896fcca-3332-4d1a-a2bc-fd11c21ac538
    Lesné porasty - opis 2025         stand description per storey (CSV)
        https://data.slovensko.sk/datasety/9d34d917-a383-4aa1-845f-cbe4ae92529c

The two are joined on IDPS (stand id). The description has one row per
storey (ET): age (VEK) in the year the forest management plan started (RZP),
and up to eight species (DR1..8) with their share in % (ZS1..8) and height.
The app shows age as VEK + (current year - RZP).

Usage:
    python3 scripts/build_stands.py --download WORKDIR      # fetch + build
    python3 scripts/build_stands.py --gpkg JPRL.gpkg --opis opis_2025.csv

Requires: Python 3.9+, numpy, shapely >= 2, pyproj
    pip install numpy shapely pyproj
"""

import argparse
import csv
import http.cookiejar
import json
import os
import sqlite3
import sys
import urllib.request
import zipfile

import numpy as np
import pyproj
import shapely

from hxpack import PackWriter, grid, tile_bounds, update_manifest

CATALOG = 'https://data.slovensko.sk/datasets/search'
DATASETS = {
    'gpkg': ('2896fcca-3332-4d1a-a2bc-fd11c21ac538', 'file-type/GPKG', 'JTSK03'),
    'opis': ('9d34d917-a383-4aa1-845f-cbe4ae92529c', 'file-type/CSV', None),
}

Q = 50000          # coordinate units per degree (about 2.2 m north, 1.5 m east)
TOLERANCE = 8.0    # simplification, metres
SNAP = 0.00015     # degrees (~16 m): covers slivers the simplification opens
MAX_SPECIES = 4

ATTRS = [
    {'name': 'kl', 'type': 'dict'},      # category: H commercial, O protective, U special purpose
    {'name': 'area', 'type': 'num'},     # m2
    {'name': 'dc', 'type': 'num'},       # stand number = dc + cp + ps, e.g. 363a1
    {'name': 'cp', 'type': 'dict'},
    {'name': 'ps', 'type': 'num'},
    {'name': 'kind', 'type': 'dict'},    # only for land that is not a stand (roads, clearings...)
    {'name': 'rzp', 'type': 'num'},      # year the ages refer to, minus 2000
    {'name': 'st', 'type': 'group', 'fields': [      # storeys, main storey first
        {'name': 'et', 'type': 'num'},   # storey number (0 = single storey, 9 = see below)
        {'name': 'age', 'type': 'num'},  # years, in year rzp
        {'name': 'h', 'type': 'num'},    # height of the leading species, m
        {'name': 'sp', 'type': 'group', 'fields': [
            {'name': 'c', 'type': 'dict'},   # species code (decree 297/2011)
            {'name': 'p', 'type': 'num'},    # share, %
        ]},
    ]},
]


# ------------------------------------------------------------------ download

def catalog_url(dataset_id, file_type, exclude):
    body = json.dumps({'language': 'sk', 'page': 1, 'pageSize': 5,
                       'filters': {'id': [dataset_id]}, 'queryText': ''}).encode()
    req = urllib.request.Request(CATALOG, body, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        items = json.load(r)['items']
    for dist in items[0]['distributions']:
        if (dist.get('format') or '').endswith(file_type) and not (exclude and exclude in (dist.get('title') or '')):
            return dist['downloadUrl']
    raise SystemExit(f'No {file_type} distribution found for dataset {dataset_id}')


def download(url, dest):
    # The files sit behind SharePoint share links, which only work with the
    # cookies set along the redirect chain.
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0 (habitat-explorer data build)')]
    with opener.open(url, timeout=120) as r, open(dest, 'wb') as f:
        done = 0
        while True:
            chunk = r.read(1 << 22)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            print(f'\r  {os.path.basename(dest)}: {done / 1048576:.0f} MB', end='', flush=True)
    print()


def fetch(workdir):
    os.makedirs(workdir, exist_ok=True)
    out = {}
    for key, (dataset_id, file_type, exclude) in DATASETS.items():
        suffix = '.gpkg' if key == 'gpkg' else '.csv'
        target = os.path.join(workdir, key + suffix)
        if not os.path.exists(target):
            archive = os.path.join(workdir, key + '.zip')
            download(catalog_url(dataset_id, file_type, exclude), archive)
            with zipfile.ZipFile(archive) as z:
                name = next(n for n in z.namelist() if n.lower().endswith(suffix))
                with z.open(name) as src, open(target, 'wb') as dst:
                    while True:
                        chunk = src.read(1 << 24)
                        if not chunk:
                            break
                        dst.write(chunk)
            os.remove(archive)
        out[key] = target
    return out['gpkg'], out['opis']


# ------------------------------------------------------------------ description

def read_description(path):
    """IDPS -> {'kl': ..., 'st': [storeys, main first]}"""
    stands = {}
    # Declared as UTF-8 by the publisher but actually Windows-1250
    with open(path, encoding='cp1250', newline='') as f:
        reader = csv.reader(f, delimiter=';')
        col = {name: i for i, name in enumerate(next(reader))}
        for row in reader:
            def num(name):
                try:
                    return float(row[col[name]].replace(',', '.'))
                except ValueError:
                    return None
            species = []
            for i in range(1, 9):
                code, share = row[col[f'DR{i}']].strip(), num(f'ZS{i}')
                if code and share and share > 0:
                    species.append((share, code, num(f'vys{i}')))
            species.sort(key=lambda s: -s[0])
            height = species[0][2] if species else None
            storey = {
                'et': int(num('ET') or 0),
                'age': num('VEK'),
                'h': height if height and height > 0 else None,
                'sp': [{'c': code, 'p': share} for share, code, _ in species[:MAX_SPECIES]],
                '_area': num('VYM') or 0,
            }
            stand = stands.setdefault(row[col['IDPS']], {'kl': row[col['KL']].strip() or None, 'st': []})
            stand['st'].append(storey)

    for stand in stands.values():
        # Main storey: storey 0 if there is one, else the largest of 1-4.
        # Storey 9 (area 0) is never the main one.
        def rank(s):
            return (0 if s['et'] == 0 else 1 if s['et'] < 9 else 2, -s['_area'], s['et'])
        main = min(stand['st'], key=rank)
        stand['st'] = [main] + sorted((s for s in stand['st'] if s is not main), key=lambda s: s['et'])
    return stands


# ------------------------------------------------------------------ geometry

def gpkg_wkb(blob):
    """Strip the GeoPackage header in front of the WKB."""
    envelope = (blob[3] >> 1) & 7
    return blob[8 + (0, 32, 48, 48, 64)[envelope]:]


def read_polygons(path):
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    table, column, srs = db.execute(
        'select table_name, column_name, srs_id from gpkg_geometry_columns').fetchone()
    rows = db.execute(
        f'select "{column}", IDPS, DC, CP, PS, RZP, Plocha, DP, TXDP_SKR from "{table}"').fetchall()
    geoms = shapely.force_2d(shapely.from_wkb([gpkg_wkb(r[0]) for r in rows]))
    return geoms, [r[1:] for r in rows], srs


def to_rings(geoms):
    """Per geometry: list of rings, each a list of quantised (x, y), open."""
    # get_rings only looks inside plain polygons, so split multi-polygons first
    parts, part_owner = shapely.get_parts(geoms, return_index=True)
    rings, ring_part = shapely.get_rings(parts, return_index=True)
    owner = part_owner[ring_part]
    coords, ring_of = shapely.get_coordinates(rings, return_index=True)
    q = np.rint(coords * Q).astype(np.int64)
    starts = np.flatnonzero(np.r_[True, ring_of[1:] != ring_of[:-1], True])
    out = [[] for _ in range(len(geoms))]
    for i in range(len(starts) - 1):
        pts = []
        for x, y in q[starts[i]:starts[i + 1]].tolist():
            if not pts or pts[-1] != (x, y):
                pts.append((x, y))
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) >= 3:
            out[owner[ring_of[starts[i]]]].append(pts)
    return out


def main():
    parser = argparse.ArgumentParser(description='Build the forest stands pack from NLC open data')
    parser.add_argument('--download', metavar='DIR', help='Download both datasets into DIR first')
    parser.add_argument('--gpkg', help='Path to JPRL.gpkg')
    parser.add_argument('--opis', help='Path to opis_2025.csv')
    parser.add_argument('--tolerance', type=float, default=TOLERANCE, help='Simplification in metres')
    args = parser.parse_args()
    if args.download:
        args.gpkg, args.opis = fetch(args.download)
    if not args.gpkg or not args.opis:
        parser.error('give --download DIR, or both --gpkg and --opis')

    print('Reading stand descriptions...')
    described = read_description(args.opis)
    print(f'  {len(described)} stands')

    print('Reading polygons...')
    geoms, rows, srs = read_polygons(args.gpkg)
    print(f'  {len(geoms)} polygons, EPSG:{srs}, {shapely.get_num_coordinates(geoms).sum()} vertices')

    print(f'Simplifying to {args.tolerance} m...')
    geoms = shapely.simplify(geoms, args.tolerance, preserve_topology=True)
    to_wgs = pyproj.Transformer.from_crs(srs, 4326, always_xy=True)
    geoms = shapely.transform(geoms, lambda c: np.column_stack(to_wgs.transform(c[:, 0], c[:, 1])))
    rings = to_rings(geoms)

    values, joined = [], 0
    for idps, dc, cp, ps, rzp, area, dp, kind in rows:
        v = {'area': area, 'rzp': rzp - 2000 if rzp else None}
        if dp == 0:
            v.update(dc=dc, cp=cp, ps=ps)
            d = described.get(idps)
            if d:
                joined += 1
                v.update(kl=d['kl'], st=d['st'])
        else:
            v['kind'] = kind
        values.append(v)
    stands = sum(1 for r in rows if r[6] == 0)
    print(f'  {joined} of {stands} stands have a description')

    print('Writing pack...')
    writer = PackWriter('stands', ATTRS, SNAP, Q)
    tree = shapely.STRtree(geoms)
    x0, y0, nx, ny = grid()
    for ty in range(y0, y0 + ny):
        for tx in range(x0, x0 + nx):
            for i in tree.query(shapely.box(*tile_bounds(tx, ty)), predicate='intersects').tolist():
                if rings[i]:
                    writer.add(tx, ty, values[i], rings[i])
    # The app's forest stands used to come from the 'jprl' pack
    update_manifest([writer.write()], remove=['jprl'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
