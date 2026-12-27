import copy
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch
from scripts import sync_store as radar

NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


def asset(slug, price=0):
    return dict(slug=slug, publisher=dict(slug='test', name='Publisher'), name=slug.title(),
                tags=[dict(slug='audio',display_name='Audio')], type=0, price_cent=price,
                description='private fixture', thumbnail='https://example.com/preview.png',
                license_type='MIT', store_url='https://example.com/untrusted')


class FakeStore:
    def __init__(self, rows, broken=False):
        self.rows = rows
        self.broken = broken
        self.calls = []

    def get(self, endpoint, **kw):
        self.calls.append((endpoint, kw))
        if endpoint == 'assets/':
            page = kw['page']; start = (page-1)*radar.BATCH
            data = self.rows[start:start+radar.BATCH]
            end = start+len(data)
            pages = {'page':page,'total':len(self.rows),'next_page':page+1 if end<len(self.rows) else None}
            return data, {'X-Pagination':json.dumps(pages)}
        if endpoint == 'search/query/':
            start = int(kw.get('scroll', 0)); end = min(start+radar.BATCH,len(self.rows))
            if self.broken and start:
                raise radar.SyncError('transient failure fixture')
            return {'hits':[{'asset':r} for r in self.rows[start:end]], 'count':str(len(self.rows)-start), 'scroll':str(end) if end < len(self.rows) else None}, {}
        if endpoint.startswith('releases/'):
            return [{'id':1,'version':'v1','stable':True,'min_godot_version':'4.4','download_url':'https://example.com/never'}], {}
        slug = endpoint.split('/')[2]
        return next(r for r in self.rows if r['slug'] == slug), {}


class SyncTests(unittest.TestCase):
    def setUp(self):
        a = patch.object(radar,'BATCH',3); a.start(); self.addCleanup(a.stop)
        a = patch.object(radar,'WINDOW',2); a.start(); self.addCleanup(a.stop)
        self.rows = [asset(str(i)) for i in range(6)]

    def initial(self, budget=0):
        return radar.sync(FakeStore(self.rows),{'assets':[]},{},{},NOW,budget=budget)

    def test_initial_and_public_field_allowlist(self):
        data, _, changes, status = self.initial(1)
        self.assertEqual(status['count'],6)
        self.assertEqual(changes['added_ids'],[])
        self.assertEqual(len({r['id'] for r in data['assets']}),6)
        encoded = json.dumps(data)
        self.assertNotIn('example.com',encoded)
        self.assertNotIn('private fixture',encoded)
        self.assertNotIn('download_url',encoded)
        self.assertEqual(data['assets'][0]['releases'][0]['godot_min'],'4.4')

    def test_incremental_diff_and_noop(self):
        data, state, changes, _ = self.initial()
        new_rows = [asset('new'),asset('0',100)] + self.rows[1:]
        api = FakeStore(new_rows)
        data, state, changes, status = radar.sync(api,data,state,changes,NOW+timedelta(days=1),budget=0)
        self.assertEqual(status['new_count'],1)
        self.assertEqual(status['updated_count'],1)
        self.assertEqual(changes['updated_ids'],['godot-store:test/0'])
        self.assertGreaterEqual(len(api.calls),4)
        after, _, same_changes, status = radar.sync(FakeStore(new_rows),data,state,changes,NOW+timedelta(days=2),budget=0)
        self.assertEqual(data,after)
        self.assertEqual(changes,same_changes)
        self.assertEqual((status['new_count'],status['updated_count']),(0,0))

    def test_midstream_error_does_not_modify_previous(self):
        data, state, changes, _ = self.initial()
        before = copy.deepcopy((data,state,changes))
        with self.assertRaises(radar.SyncError):
            radar.sync(FakeStore(self.rows, broken=True),data,state,changes,NOW+timedelta(days=1),budget=0)
        self.assertEqual(before,(data,state,changes))

    def test_interleaved_new_assets_still_recover_boundary(self):
        # Regression: new assets landing inside the saved head window used
        # to break exact-consecutive boundary matching and fail the run.
        data, state, changes, _ = self.initial()
        new_rows = [asset('new1'), self.rows[0], asset('new2')] + self.rows[1:]
        data, state, changes, status = radar.sync(FakeStore(new_rows),data,state,changes,NOW+timedelta(days=1),budget=0)
        self.assertEqual(status['mode'],'incremental')
        self.assertEqual(status['new_count'],2)

    def test_missing_boundary_falls_back_to_full(self):
        data, state, changes, _ = self.initial()
        data, state, changes, status = radar.sync(FakeStore([asset('alt'+str(i)) for i in range(6)]),data,state,changes,NOW+timedelta(days=1),budget=0)
        self.assertEqual(status['mode'],'full')
        self.assertEqual(status['new_count'],6)
        self.assertEqual(state['last_full_at'],'2026-12-12T00:00:00Z')
