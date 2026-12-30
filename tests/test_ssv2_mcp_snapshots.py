"""ssv2_mcp dated snapshots and diff_scans since=: rotation, since parsing,
drift after a change and after a delete. No AWS call: store.put with fixed times."""
import asyncio
import os
import stat
import sys
from datetime import datetime, timezone

import pytest

pytest.importorskip('mcp')

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from ssv2_mcp import store, tools  # noqa: E402
from ssv2_mcp.validate import InputError  # noqa: E402

ACCT = '000000000000'
DAY = 86400
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / 'store'
    monkeypatch.setenv('SSV2_MCP_HOME', str(h))
    monkeypatch.delenv('SSV2_MCP_SNAPSHOTS', raising=False)
    return h


def snapdir(home):
    return home / ACCT / 'us-east-1' / 's3.snapshots'


class _NoEngine:
    def known_account(self):
        return None

    def busy(self):
        return []


def diff(args):
    return asyncio.run(tools.Handlers(_NoEngine()).diff_scans(args))


def test_snapshot_rotation_and_perms(home, monkeypatch):
    monkeypatch.setenv('SSV2_MCP_SNAPSHOTS', '3')
    for i in range(5):
        store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketVersioning': [-1, 'off'], 'Ok': [1, None]}},
                  now=NOW - (5 - i) * DAY)
    files = sorted(p.name for p in snapdir(home).iterdir())
    assert files == ['20261227T120000Z.json', '20261228T120000Z.json', '20261229T120000Z.json']
    f = snapdir(home) / files[-1]
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert stat.S_IMODE(snapdir(home).stat().st_mode) == 0o700
    # passing rows are cut, the resource stays
    rec = store._read(f)
    assert rec['results'] == {'b1': {'BucketVersioning': [-1, 'off']}}
    # snapshots are not records
    assert [r['service'] for r in store.records(ACCT)] == ['s3']


def test_snapshot_keep_env(monkeypatch):
    for raw, want in [('', 30), ('0', 0), ('7', 7), ('1000', 1000), ('1001', 30), ('-1', 30), ('x', 30)]:
        monkeypatch.setenv('SSV2_MCP_SNAPSHOTS', raw)
        assert store.snapshot_keep() == want


def test_snapshots_off(home, monkeypatch):
    monkeypatch.setenv('SSV2_MCP_SNAPSHOTS', '0')
    store.put(ACCT, 'us-east-1', 's3', {'b1': {}}, now=NOW)
    assert not snapdir(home).exists()


@pytest.mark.parametrize('value,want', [
    ('7d', NOW - 7 * DAY), ('24h', NOW - DAY), ('30m', NOW - 1800), ('2w', NOW - 14 * DAY),
    ('2026-12-01', datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()),
    ('2026-12-29T08:00:00Z', datetime(2026, 12, 29, 8, tzinfo=timezone.utc).timestamp()),
    ('2026-12-29T16:00:00+08:00', datetime(2026, 12, 29, 8, tzinfo=timezone.utc).timestamp()),
])
def test_parse_since_ok(value, want):
    assert store.parse_since(value, now=NOW) == want


@pytest.mark.parametrize('value', ['', '7', 'd7', '7x', '0d', '3651d', '-7d', '7 d', 'yesterday',
                                   '2027-01-01', '2000-01-01', 7, None, ['7d'], 'x' * 41,
                                   '2026-13-01', '7d; rm -rf /'])
def test_parse_since_refused(value):
    with pytest.raises(InputError):
        store.parse_since(value, now=NOW)


def _scans(home):
    """b1 fails versioning 10 days ago; b2 exists. 3 days ago b1 is fixed and b3
    gets a new finding; today b2 is gone."""
    store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketVersioning': [-1, 'off']}, 'b2': {'BucketVersioning': [-1, 'off']}},
              now=NOW - 10 * DAY)
    store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketVersioning': [1, 'on']}, 'b2': {'BucketVersioning': [-1, 'off']},
                                        'b3': {'BucketVersioning': [-1, 'off']}}, now=NOW - 3 * DAY)
    store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketVersioning': [1, 'on']}, 'b3': {'BucketVersioning': [-1, 'off']}},
              now=NOW - 60)


def _ids(d, kind):
    return sorted(r['resource'] for r in d[kind])


def test_diff_since_change_and_delete(home, monkeypatch):
    _scans(home)
    monkeypatch.setattr(store.time, 'time', lambda: NOW)
    d = diff({'since': '7d'})                    # vs the scan 10 days ago
    assert d['since'] == '2026-12-23T12:00:00Z'
    assert d['snapshots'] == [{'service': 's3', 'region': 'us-east-1', 'snapshot_at': '2026-12-20T12:00:00Z'}]
    assert d['a'] == 'snapshot<=2026-12-23T12:00:00Z' and d['b'] == 'store'
    assert _ids(d, 'fixed') == ['b1'] and _ids(d, 'removed') == ['b2'] and _ids(d, 'new') == ['b3']
    d = diff({'since': '2d'})                    # vs the scan 3 days ago: only b2's delete
    assert _ids(d, 'removed') == ['b2'] and d['counts']['fixed'] == 0 and d['counts']['new'] == 0
    assert d['counts']['unchanged'] == 1


def test_diff_since_none_old_enough(home, monkeypatch):
    _scans(home)
    monkeypatch.setattr(store.time, 'time', lambda: NOW)
    with pytest.raises(InputError, match='oldest is from 2026-12-20T12:00:00Z'):
        diff({'since': '30d'})
    with pytest.raises(InputError, match='Pass a or since'):
        diff({'since': '7d', 'a': 'previous'})


def test_diff_since_empty_store(home):
    with pytest.raises(InputError, match='No results in the store'):
        diff({'since': '7d'})
    store.put(ACCT, 'us-east-1', 's3', {'b1': {}}, now=NOW)
    import shutil
    shutil.rmtree(snapdir(home))
    with pytest.raises(InputError, match='no snapshots yet'):
        diff({'since': '1m', 'account_id': ACCT})


def test_diff_default_unchanged(home, monkeypatch):
    """No since: previous vs store, as on main, and no since keys."""
    _scans(home)
    d = diff({})
    assert d['a'] == 'previous' and d['b'] == 'store'
    assert 'since' not in d and 'snapshots' not in d
    assert _ids(d, 'removed') == ['b2'] and d['counts']['new'] == 0


def test_check_scans_do_not_push_out_the_baseline(home, monkeypatch):
    """Many single-check scans must not rotate the old full-scan snapshot out:
    a check scan replaces the newest snapshot of the same UTC day when that one
    is also from a check scan."""
    store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketVersioning': [-1, 'off'], 'BucketLogging': [-1, 'off']}},
              now=NOW - 8 * DAY)
    for i in range(40):                          # 40 check scans, 30 minutes apart, from 2 days ago
        store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketLogging': [-1, 'off']}}, check='BucketLogging',
                  now=NOW - 2 * DAY + i * 1800)
    monkeypatch.setattr(store.time, 'time', lambda: NOW)
    d = diff({'since': '7d'})
    assert d['snapshots'][0]['snapshot_at'] == '2026-12-22T12:00:00Z'
    files = sorted(p.name for p in snapdir(home).iterdir())
    # the full scan, and the last check scan of each UTC day (the 40 cross midnight)
    assert files == ['20261222T120000Z.json', '20261228T233000Z.json', '20261229T073000Z.json']
    # a full scan after check scans is never merged away, and a check scan after it starts a new one
    store.put(ACCT, 'us-east-1', 's3', {'b1': {}}, now=NOW - DAY)
    store.put(ACCT, 'us-east-1', 's3', {'b1': {}}, check='BucketLogging', now=NOW - DAY + 60)
    store.put(ACCT, 'us-east-1', 's3', {'b1': {}}, check='BucketLogging', now=NOW - DAY + 120)
    files = sorted(p.name for p in snapdir(home).iterdir())
    assert files[-2:] == ['20261229T120000Z.json', '20261229T120200Z.json']


def test_corrupt_snapshot_falls_back(home, monkeypatch):
    """An unreadable snapshot is skipped: the next older good one is used."""
    for days, status in [(10, -1), (8, -1), (1, 1)]:
        store.put(ACCT, 'us-east-1', 's3', {'b1': {'BucketVersioning': [status, 'x']}}, now=NOW - days * DAY)
    (snapdir(home) / '20261222T120000Z.json').write_text('{not json')
    monkeypatch.setattr(store.time, 'time', lambda: NOW)
    d = diff({'since': '7d'})
    assert d['snapshots'][0]['snapshot_at'] == '2026-12-20T12:00:00Z'
    assert _ids(d, 'fixed') == ['b1']
