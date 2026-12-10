#!/usr/bin/env python3
"""Check the English names against the packs and list the file in the manifest.

data/names.en.json is a hand-maintained table, Slovak name -> English, for
the names that exist only in Slovak in the source data: forest types, forest
type groups (HSLT), geological descriptions and formations. The app shows the
Slovak name for anything missing from the table, so a gap is not an error;
this script reports the gaps so they can be filled after a data refresh.

Usage: python3 scripts/check_names.py           (also run by build_packs.py)
"""

import hashlib
import json
import os
import struct
import sys

from hxpack import DATA_DIR, update_manifest

NAMES_FILE = 'names.en.json'
# pack -> dictionaries whose strings are shown to the user as names
TRANSLATED = {'lestypy': ['lt', 'lt2', 'hslt'], 'geo': ['popis', 'suv']}


def pack_strings():
    found = {}
    for pack, dicts in TRANSLATED.items():
        path = os.path.join(DATA_DIR, pack + '.pack')
        if not os.path.exists(path):
            continue
        with open(path, 'rb') as f:
            magic, size = struct.unpack('<4sI', f.read(8))
            if magic != b'HXP1':
                raise SystemExit(f'{path} is not a pack')
            head = json.loads(f.read(size))
        for name in dicts:
            for text in head['dicts'].get(name, []):
                found.setdefault(text, f'{pack}.{name}')
    return found


def main():
    path = os.path.join(DATA_DIR, NAMES_FILE)
    with open(path, encoding='utf-8') as f:
        names = json.load(f)
    bad = [k for k, v in names.items() if not isinstance(v, str) or not v.strip()]
    if bad:
        raise SystemExit(f'{NAMES_FILE}: empty translation for {bad[:5]}')

    needed = pack_strings()
    missing = sorted(s for s in needed if s not in names)
    unused = sorted(s for s in names if s not in needed)
    print(f'{NAMES_FILE}: {len(names)} names, {len(needed) - len(missing)} of {len(needed)} pack names covered')
    for text in missing[:40]:
        print(f'  no English for {needed[text]}: {text}')
    if len(missing) > 40:
        print(f'  ... and {len(missing) - 40} more')
    if unused:
        print(f'  {len(unused)} entries are no longer used by any pack')

    with open(path, 'rb') as f:
        raw = f.read()
    update_manifest([{'id': 'names-en', 'file': NAMES_FILE, 'bytes': len(raw),
                      'hash': hashlib.sha256(raw).hexdigest()[:16]}])
    return 0


if __name__ == '__main__':
    sys.exit(main())
