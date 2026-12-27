#!/usr/bin/env python3
"""Build a link-only catalog from the public Godot Asset Store read API."""
import argparse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler

HOST = 'store.godotengine.org'
BASE = f'https://{HOST}/api/v1/'
BATCH = 100
WINDOW = 8
MAX_PAGES = 60
INCREMENTAL_PAGES = 12
DETAIL_BUDGET = 12
SLUG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,159}\Z')
ORDERS = ('created_desc', 'updated_desc')


class SyncError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def require(test, message):
    if not test:
        raise SyncError(message)


def stamp(now):
    return now.isoformat(timespec='seconds').replace('+00:00', 'Z')


def read_retry_after(value):
    if not value:
        return None
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


class Store:
    def __init__(self):
        self.opener = build_opener(NoRedirect)

    def get(self, endpoint, **params):
        url = BASE + endpoint + ('?' + urlencode(params) if params else '')
        request = Request(url, headers={'User-Agent': 'GodotAssetRadar/1.0 (+https://github.com/dwhavi/godot-asset-radar)', 'Accept': 'application/json'})
        for attempt in range(4):
            time.sleep(0.35)
            try:
                with self.opener.open(request, timeout=20) as response:
                    data = response.read(8_000_001)
                    require(len(data) <= 8_000_000, 'API response exceeded size limit')
                    return json.loads(data), response.headers
            except HTTPError as exc:
                retry = read_retry_after(exc.headers.get('Retry-After'))
                if exc.code == 429 and (retry is None or retry > 60 or attempt >= 1):
                    raise SyncError('Store throttled requests; retaining last good catalog') from None
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                    raise SyncError(f'Store HTTP {exc.code} for {endpoint.split("/")[0]}') from None
                time.sleep(max(retry or 0, 2 ** attempt))
            except (URLError, TimeoutError):
                if attempt == 3:
                    raise SyncError('Store network request failed') from None
                time.sleep(2 ** attempt)
            except (ValueError, UnicodeError):
                raise SyncError('Store response was not valid JSON') from None


def text(value, maximum=240):
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    return value[:maximum] or None


def source_date(value):
    if isinstance(value, str) and 'T' in value and len(value) <= 40:
        try:
            datetime.fromisoformat(value.replace('Z', '+00:00'))
            return value
        except ValueError:
            pass
    return None


def identity(raw):
    pub = raw.get('publisher') if isinstance(raw, dict) else None
    p = pub.get('slug') if isinstance(pub, dict) else None
    a = raw.get('slug') if isinstance(raw, dict) else None
    require(all(isinstance(s, str) and SLUG.fullmatch(s) for s in (p, a)), 'Missing or invalid asset slug')
    return f'godot-store:{p}/{a}'


def normalize(raw, when, old=None):
    key = identity(raw)
    path = key.split(':', 1)[1]
    old = old or {}
    name, publisher = text(raw.get('name')), text(raw['publisher'].get('name'))
    require(name and publisher, 'Missing asset or publisher name')
    price = raw.get('price_cent')
    tags = raw.get('tags')
    require(isinstance(tags, list), 'Invalid tag list')
    unique = {}
    for tag in tags:
        if isinstance(tag, dict):
            slug, label = text(tag.get('slug'), 160), text(tag.get('display_name'), 100)
            if slug and label:
                unique[slug] = min(label, unique.get(slug, label))
    return {
        'id': key, 'source': 'godot-store', 'name': name,
        'publisher': {'slug': path.split('/')[0], 'name': publisher},
        'type': raw['type'] if type(raw.get('type')) is int and raw['type'] in (0, 1) else None,
        'tags': [{'slug': slug, 'label': label} for slug, label in sorted(unique.items())],
        'license': {'name': text(raw.get('license_type')), 'url': None},
        'price': {'amount_minor': price if type(price) is int and 0 <= price <= 1_000_000_000 else None, 'currency': 'EUR'},
        'store_url': f'https://{HOST}/asset/{path}/', 'thumbnail_url': None,
        'created_at_source': old.get('created_at_source'), 'updated_at_source': old.get('updated_at_source'),
        'first_seen_at': old.get('first_seen_at', when),
        'uses_ai': raw['uses_ai'] if type(raw.get('uses_ai')) is bool else None,
        'releases': old.get('releases'),
    }


def unique_rows(rows):
    require(isinstance(rows, list) and rows, 'Empty or invalid Store page')
    data = {identity(row): row for row in rows}
    require(len(data) == len(rows), 'Duplicate asset ID within page')
    return data


def full_list(api):
    merged = {}
    announced_total = None
    for page in range(1, MAX_PAGES + 1):
        rows, headers = api.get('assets/', page=page, page_size=BATCH)
        current = unique_rows(rows)
        try:
            info = json.loads(headers['X-Pagination'])
            total = int(info['total'])
            next_page = info.get('next_page')
            require(info['page'] == page and total > 0 and len(current) <= BATCH, 'Invalid listing pagination')
        except (KeyError, ValueError, TypeError):
            raise SyncError('Unexpected listing pagination') from None
        if announced_total is None:
            announced_total = total
        require(total == announced_total and not (merged.keys() & current.keys()), 'Store listing shifted during paging')
        merged.update(current)
        if not next_page:
            require(len(merged) == total, 'Store listing was incomplete')
            return merged
        require(next_page == page + 1, 'Invalid next page')
    raise SyncError('Full listing exceeded page budget')


def boundary_start(ids, boundary):
    # The saved boundary is the previous head window, in order. New assets can
    # be interleaved inside that window (and, for updated_desc, a boundary
    # asset can move), so requiring the exact consecutive sequence makes
    # recovery fail even when the whole window is on page 1. Accept the
    # boundary when a majority of it still appears as an in-order
    # subsequence; unique IDs in order are strong evidence it is the same
    # window, and anything weaker falls through to full reconciliation.
    if not boundary:
        return None
    positions = {key: i for i, key in enumerate(ids)}
    matched, last = [], -1
    for key in boundary:
        at = positions.get(key)
        if at is not None and at > last:
            matched.append(at)
            last = at
    if len(matched) * 2 <= len(boundary):
        return None
    return matched[0]


def scan(api, order, boundary=None, full=False, head=False):
    # Keep scroll tokens opaque. Only IDs, not tokens, persist between runs.
    seen_tokens, ordered = set(), {}
    cursor, first_boundary_page, first_total = None, None, None
    for page in range(1, (MAX_PAGES if full else INCREMENTAL_PAGES) + 1):
        params = dict(query='', sort=order, batch_size=BATCH)
        if cursor:
            params['scroll'] = cursor
        payload, _ = api.get('search/query/', **params)
        require(isinstance(payload, dict) and isinstance(payload.get('hits'), list), 'Invalid search page')
        try:
            if first_total is None:
                first_total = int(payload['count'])
                require(first_total > 0, 'Search returned no assets')
            rows = [item['asset'] for item in payload['hits']]
        except (KeyError, TypeError, ValueError):
            raise SyncError('Invalid search data') from None
        if rows:
            current = unique_rows(rows)
            require(not (ordered.keys() & current.keys()), 'Store search shifted during paging')
            ordered.update(current)
        if boundary_start(list(ordered), boundary) is not None:
            if first_boundary_page is not None and page > first_boundary_page:
                return ordered
            first_boundary_page = page
        if head and page == 1 and rows:
            return ordered
        cursor = payload.get('scroll')
        if not rows or not cursor or len(ordered) == first_total:
            require((full and len(ordered) == first_total) or first_boundary_page is not None, f'{order}: saved boundary not recovered; run full reconciliation')
            return ordered
        require(isinstance(cursor, str) and cursor not in seen_tokens and len(ordered) <= first_total, 'Search cursor loop or count mismatch')
        seen_tokens.add(cursor)
    raise SyncError(f'{order}: page budget exceeded; run full reconciliation')


def enrich(api, key, row):
    path = key.split(':', 1)[1]
    detail, _ = api.get(f'assets/{path}/')
    require(identity(detail) == key, 'Detail response ID does not match')
    raw, _ = api.get(f'releases/{path}/')
    require(isinstance(raw, list), 'Invalid release response')
    releases = []
    for release in raw:
        require(isinstance(release, dict) and type(release.get('id')) is int, 'Invalid release ID')
        releases.append({'id': release['id'], 'version': text(release.get('version'), 64),
                         'stable': release['stable'] if type(release.get('stable')) is bool else None,
                         'godot_min': text(release.get('min_godot_version'), 40),
                         'godot_max': text(release.get('max_godot_version'), 40)})
    require(len({release['id'] for release in releases}) == len(releases), 'Duplicate release ID')
    new = normalize(detail, row['first_seen_at'], row)
    new.update(created_at_source=source_date(detail.get('created')), updated_at_source=source_date(detail.get('last_updated')),
               releases=sorted(releases, key=lambda item: item['id'], reverse=True))
    return new


def sync(api, previous, state, previous_changes, now, force_full=False, budget=DETAIL_BUDGET):
    when = stamp(now)
    old = {item['id']: item for item in previous['assets']}
    require(len(old) == len(previous['assets']), 'Duplicate local asset ID')
    last_full = state.get('last_full_at')
    full = force_full or not old or not last_full or now - datetime.fromisoformat(last_full.replace('Z', '+00:00')) >= timedelta(days=7)
    current = full_list(api) if full else {}
    if full and old:
        require(len(current) >= len(old) * 0.85, 'Listing shrank unexpectedly; keeping last good catalog')
    boundaries = state.get('boundaries', {})

    def collect(full_mode):
        return {order: scan(api, order, boundary=None if full_mode else boundaries.get(order),
                            full=full_mode, head=full_mode and order == 'updated_desc') for order in ORDERS}

    try:
        streams = collect(full)
    except SyncError as exc:
        # A boundary that cannot be recovered incrementally is not a reason
        # to fail the run (and leave the catalog stale until the weekly
        # full sync): reconcile in full instead. Other errors (network,
        # malformed pages, a listing that shifted) still fail the run.
        if full or not any(marker in str(exc) for marker in
                           ('saved boundary not recovered', 'page budget exceeded')):
            raise
        full = True
        current = full_list(api)
        if old:
            require(len(current) >= len(old) * 0.85, 'Listing shrank unexpectedly; keeping last good catalog')
        streams = collect(True)
    if full:
        require(current.keys() == streams['created_desc'].keys(), 'Store listing and registration search disagree; retry after the listing settles')
    for rows in streams.values():
        current.update(rows)
    catalog = old.copy()
    missing = dict(state.get('missing', {}))
    if full:
        for key in old:
            if key in current:
                missing.pop(key, None)
                continue
            missing[key] = missing.get(key, 0) + 1
            if missing[key] < 2:
                continue
            try:
                detail, _ = api.get(f'assets/{key.split(":", 1)[1]}/')
            except SyncError as exc:
                if str(exc) != 'Store HTTP 404 for assets':
                    raise
                del catalog[key]
                del missing[key]
            else:
                require(identity(detail) == key, 'Missing item detail identity changed')
    for key, raw in current.items():
        catalog[key] = normalize(raw, when, old.get(key))
    created = list(streams['created_desc'])
    updated = list(streams['updated_desc'])
    def new_head(order, ids):
        if full:
            return ids[:WINDOW]
        at = boundary_start(ids, boundaries.get(order))
        require(at is not None, 'Previous boundary not found')
        return ids[:max(1, at)]
    recent = (created[:WINDOW] + updated[:WINDOW]) if full else (new_head('created_desc', created) + new_head('updated_desc', updated))
    added = sorted(k for k in catalog if k not in old)
    changed_base = sorted(k for k in current if k in old and catalog[k] != old[k])
    backlog = {key for key in catalog if catalog[key]['releases'] is None}
    queued = state.get('queue', [])
    eligible = set(recent + added + changed_base + queued) | backlog
    to_do = [key for key in dict.fromkeys(recent + changed_base + queued + created + sorted(eligible))
             if key in catalog and key in eligible]
    for key in to_do[:budget]:
        catalog[key] = enrich(api, key, catalog[key])
    changed = sorted(k for k in old.keys() & catalog.keys() if old[k] != catalog[k])
    removed = sorted(old.keys() - catalog.keys())
    # Keep persistent listing order from the upstream registration search, including records
    # whose individual detail timestamps have not yet been inspected.
    order = [key for key in dict.fromkeys(created + [item['id'] for item in previous['assets']] + sorted(catalog)) if key in catalog]
    new_catalog = {'schema_version': 1, 'assets': [catalog[key] for key in order]}
    status = {'checked_at': when, 'count': len(catalog), 'new_count': len(added) if old else 0,
              'updated_count': len(changed), 'removed_count': len(removed), 'uninspected_count': sum(row['releases'] is None for row in catalog.values()),
              'mode': 'initial' if not old else ('full' if full else 'incremental')}
    changes = previous_changes
    if not old or added or changed or removed:
        changes = {'checked_at': when, 'added_ids': added if old else [], 'updated_ids': changed, 'removed_ids': removed}
    new_state = {'boundaries': {order: list(streams[order])[:WINDOW] for order in ORDERS},
                 'last_full_at': when if full else last_full, 'missing': missing, 'queue': to_do[budget:]}
    require(len(catalog) > 0, 'Catalog is empty')
    return new_catalog, new_state, changes, status


def load(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def write(path, value):
    contents = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n'
    if path.exists() and path.read_text(encoding='utf-8') == contents:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
        output.write(contents)
        name = output.name
    os.replace(name, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--full', action='store_true', help='Reconcile full listing and recover incremental boundaries')
    parser.add_argument('--detail-budget', type=int, default=DETAIL_BUDGET, choices=range(DETAIL_BUDGET+1), metavar='0..12')
    args = parser.parse_args()
    data = args.root / 'docs' / 'data'
    path = data / 'catalog.json'
    state_path = args.root / 'sync' / 'state.json'
    change_path = data / 'changes.json'
    try:
        catalog, state, changes, status = sync(Store(), load(path, {'schema_version': 1, 'assets': []}),
             load(state_path, {}), load(change_path, {}), datetime.now(timezone.utc), args.full, args.detail_budget)
        # No disk writes until all requests and data checks complete.
        for filename, document in ((path, catalog), (state_path, state), (change_path, changes), (data / 'status.json', status)):
            write(filename, document)
        print(json.dumps(status, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, SyncError) as exc:
        parser.exit(1, f'Sync stopped: {exc}\n')


if __name__ == '__main__':
    main()
