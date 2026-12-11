"""Verify that only approved public fields can reach the Pages artifact."""
from datetime import datetime
import json
from pathlib import Path
from sync_store import identity, require, HOST

ROOT = Path(__file__).resolve().parents[1] / 'docs' / 'data'
FIELDS = set('id source name publisher type tags license price store_url thumbnail_url created_at_source updated_at_source first_seen_at uses_ai releases'.split())


def keys(obj, expected):
    require(isinstance(obj, dict) and obj.keys() == set(expected.split()), 'Unexpected public field')


def validate(root=ROOT):
    files = {file.name for file in root.iterdir()}
    require(files == {'catalog.json', 'changes.json', 'status.json'}, 'Unexpected public data file')
    cat, changes, status = [json.loads((root / name).read_text(encoding='utf-8')) for name in ('catalog.json', 'changes.json', 'status.json')]
    keys(cat, 'schema_version assets')
    keys(changes, 'checked_at added_ids updated_ids removed_ids')
    keys(status, 'checked_at count new_count updated_count removed_count uninspected_count mode')
    require(cat['schema_version'] == 1 and isinstance(cat['assets'], list) and cat['assets'], 'Catalog is empty or invalid')
    require(status['count'] == len(cat['assets']), 'Status disagrees with catalog')
    datetime.fromisoformat(status['checked_at'].replace('Z', '+00:00'))
    seen = set()
    for row in cat['assets']:
        require(isinstance(row, dict) and row.keys() == FIELDS, 'Unexpected catalog field')
        require(row['id'] not in seen and row['source'] == 'godot-store', 'Duplicate or unexpected source')
        seen.add(row['id'])
        keys(row['publisher'], 'slug name')
        keys(row['license'], 'name url')
        keys(row['price'], 'amount_minor currency')
        require(row['price']['currency'] == 'EUR', 'Unexpected currency')
        require(row['thumbnail_url'] is None and row['license']['url'] is None, 'Unexpected linked media or license URL')
        path = row['id'].removeprefix('godot-store:')
        require(row['id'] == identity({'publisher': row['publisher'], 'slug': path.split('/')[-1]}) and
                row['store_url'] == f'https://{HOST}/asset/{path}/', 'Unexpected Store URL')
        for tag in row['tags']:
            keys(tag, 'slug label')
        for release in row['releases'] or []:
            keys(release, 'id version stable godot_min godot_max')
    print(f'Validated {len(seen)} public asset records.')


if __name__ == '__main__':
    validate()
