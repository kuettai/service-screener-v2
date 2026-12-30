"""MCP findings tools on real result files: counts, not just "a file was read".

tests/fixtures/mcp/ holds one AWS Emulator scan (s3, iam, guardduty, us-east-1,
account 000000000000), trimmed to a few resources per service:

  fork/<svc>.json   __fork/ results, {region: {resource: {rule: [status, value]}}}
  api-full.json     the same rows as main.py wrote them in api-full.json

Both hold 97 failed rows: s3 64, iam 33, guardduty 0. iam's Account::Config
also holds rows with status 4, 5 and 8, which services/Reporter.py does not
report either.
"""
import asyncio
import importlib
import json
import os
import shutil
import sys
import time

import pytest

pytest.importorskip('mcp')

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO, 'usecases', 'mcp', 'mcp_server')
FIXTURES = os.path.join(REPO, 'tests', 'fixtures', 'mcp')
ACCOUNT = '000000000000'

TOTAL = 97
BY_SERVICE = {'s3': 64, 'iam': 33}
BY_SEVERITY = {'Low': 30, 'Medium': 26, 'Informational': 25, 'High': 16}
BY_PILLAR = {'Security': 59, 'Operational Excellence': 16, 'Reliability': 11,
             'Cost Optimization': 7, 'Performance Efficiency': 4}

# The server imports its modules by bare names (cache, scanner, tools.*).
_NAMES = ('cache', 'scanner', 'tools', 'tools.rules', 'tools.findings',
          'tools.scan', 'tools.wa_pillars')


@pytest.fixture
def server(tmp_path, monkeypatch):
    saved = {n: sys.modules.pop(n) for n in _NAMES if n in sys.modules}
    sys.path.insert(0, SERVER_DIR)
    try:
        mods = {n: importlib.import_module(n) for n in _NAMES}
        cache = mods['cache']
        fork = tmp_path / '__fork'
        adminlte = tmp_path / 'adminlte' / 'aws'
        fork.mkdir()
        adminlte.mkdir(parents=True)
        monkeypatch.setattr(cache, 'FORK_DIR', fork)
        monkeypatch.setattr(cache, 'ADMINLTE_DIR', adminlte)
        yield mods, fork, adminlte
    finally:
        sys.path.remove(SERVER_DIR)
        for n in _NAMES:
            sys.modules.pop(n, None)
        sys.modules.update(saved)


def _fork_fixture(fork):
    for name in os.listdir(os.path.join(FIXTURES, 'fork')):
        shutil.copy(os.path.join(FIXTURES, 'fork', name), fork / name)


def _api_fixture(adminlte, account=ACCOUNT):
    (adminlte / account).mkdir()
    shutil.copy(os.path.join(FIXTURES, 'api-full.json'), adminlte / account / 'api-full.json')


def _call(handler, name, args):
    out = asyncio.run(handler(name, args))
    return json.loads(out[0].text)


def _fixture_json(*parts):
    with open(os.path.join(FIXTURES, *parts)) as f:
        return json.load(f)


# --- B1: __fork fallback gives real findings ---

@pytest.mark.parametrize('svc', ['s3', 'iam', 'guardduty'])
def test_fork_rows_become_the_same_detail_as_api_full(server, svc):
    mods, _, _ = server
    detail = mods['cache'].fork_to_detail(svc, _fixture_json('fork', svc + '.json'))
    assert detail == _fixture_json('api-full.json')[svc]['detail']


@pytest.mark.parametrize('source', ['fork', 'api'])
def test_get_findings_counts(server, source):
    mods, fork, adminlte = server
    _fork_fixture(fork) if source == 'fork' else _api_fixture(adminlte)
    h = mods['tools.findings'].handle_tool

    out = _call(h, 'get_findings', {'limit': 1000})
    assert out['total_findings'] == TOTAL and out['returned'] == TOTAL
    assert {f['status'] for f in out['findings']} == {'FAIL'}
    assert _call(h, 'get_findings', {})['returned'] == 50
    for svc, n in BY_SERVICE.items():
        assert _call(h, 'get_findings', {'service': svc})['total_findings'] == n
    assert _call(h, 'get_findings', {'service': 'guardduty'})['total_findings'] == 0
    assert _call(h, 'get_findings', {'severity': 'High'})['total_findings'] == 16
    assert _call(h, 'get_findings', {'pillar': 'security'})['total_findings'] == 59


@pytest.mark.parametrize('source', ['fork', 'api'])
def test_get_summary_counts(server, source):
    mods, fork, adminlte = server
    _fork_fixture(fork) if source == 'fork' else _api_fixture(adminlte)
    out = _call(mods['tools.findings'].handle_tool, 'get_summary', {})
    assert out['total_findings'] == TOTAL
    assert out['by_service'] == BY_SERVICE
    assert out['by_severity'] == BY_SEVERITY
    assert out['by_pillar'] == BY_PILLAR


@pytest.mark.parametrize('source', ['fork', 'api'])
def test_wa_tools_count_from_cache_without_scanning(server, source, monkeypatch):
    mods, fork, adminlte = server
    _fork_fixture(fork) if source == 'fork' else _api_fixture(adminlte)
    wa = mods['tools.wa_pillars']
    monkeypatch.setattr(wa, 'run_scan', lambda **kw: pytest.fail('must not scan'))

    score = _call(wa.handle_tool, 'get_wa_score', {})
    assert score['total_findings'] == TOTAL
    assert {p: v['total_findings'] for p, v in score['pillars'].items()} == BY_PILLAR
    sec = _call(wa.handle_tool, 'get_security_risks', {'limit': 5})
    assert sec['total_findings'] == 59 and sec['returned'] == 5
    assert sec['findings'][0]['severity'] == 'High'
    assert _call(wa.handle_tool, 'get_cost_waste', {})['total_findings'] == 7


# --- B2: get_scan_status agrees with has_cached_results ---

@pytest.mark.parametrize('source', ['fork', 'api'])
def test_scan_status_with_cache_and_no_account_id(server, source):
    mods, fork, adminlte = server
    _fork_fixture(fork) if source == 'fork' else _api_fixture(adminlte)
    out = _call(mods['tools.scan'].handle_tool, 'get_scan_status', {})
    assert out['status'] == 'idle'
    assert out['has_cached_results'] is True
    assert out['cache_age_seconds'] is not None and out['cache_age_seconds'] >= 0
    assert out['recommendation'] == 'Results are fresh.'
    assert out['source'].endswith('__fork' if source == 'fork' else 'api-full.json')


def test_scan_status_old_and_missing_results(server):
    mods, fork, adminlte = server
    h = mods['tools.scan'].handle_tool
    out = _call(h, 'get_scan_status', {})
    assert out['has_cached_results'] is False and out['cache_age_seconds'] is None
    assert out['recommendation'].startswith('No scan results found')

    _api_fixture(adminlte)
    old = time.time() - 3 * 86400
    os.utime(adminlte / ACCOUNT / 'api-full.json', (old, old))
    out = _call(h, 'get_scan_status', {'account_id': ACCOUNT})
    assert out['has_cached_results'] is True
    assert out['cache_age_human'] == '3d ago'
    assert out['recommendation'].startswith('Consider re-scanning')


# --- B4: get_findings takes account_id ---

def test_get_findings_schema_has_account_id(server):
    mods, _, _ = server
    tool = next(t for t in mods['tools.findings'].TOOLS if t.name == 'get_findings')
    assert 'account_id' in tool.inputSchema['properties']


def test_get_findings_account_id_never_returns_another_account(server):
    mods, fork, adminlte = server
    _api_fixture(adminlte)
    _fork_fixture(fork)
    h = mods['tools.findings'].handle_tool
    assert _call(h, 'get_findings', {'account_id': ACCOUNT})['total_findings'] == TOTAL
    for other in ('111122223333', '../' + ACCOUNT, '0000', ''):
        out = _call(h, 'get_findings', {'account_id': other})
        if other:
            assert out['status'] == 'no_scan_results', other
        else:
            assert out['total_findings'] == TOTAL


# --- B5: status filter matches the data ---

def test_status_filter(server):
    mods, _, adminlte = server
    _api_fixture(adminlte)
    h = mods['tools.findings'].handle_tool
    assert _call(h, 'get_findings', {'status': 'Fail'})['total_findings'] == TOTAL
    assert _call(h, 'get_findings', {'status': 'FAIL'})['total_findings'] == TOTAL
    for bad in ('Pass', 'New'):
        assert _call(h, 'get_findings', {'status': bad})['status'] == 'invalid_status'


# --- B7: pillar T ---

def test_no_rule_has_unknown_pillar(server):
    mods, _, _ = server
    rules = mods['tools.rules']._load_all_rules()
    assert [r for r, v in rules.items() if v['pillar'] == 'Unknown'] == []
    assert rules['Findings']['pillar'] == 'Text'  # guardduty, category T


def test_text_rule_is_not_counted_in_a_pillar(server):
    mods, fork, _ = server
    (fork / 'guardduty.json').write_text(json.dumps(
        {'us-east-1': {'Detector::d1': {'Findings': [-1, 'Text row']}}}))
    findings = _call(mods['tools.findings'].handle_tool, 'get_findings', {})
    assert [(f['check'], f['pillar'], f['severity']) for f in findings['findings']] == [
        ('Findings', 'Text', 'High')]
    score = _call(mods['tools.wa_pillars'].handle_tool, 'get_wa_score', {'auto_scan': False})
    assert score['total_findings'] == 1
    assert sum(p['total_findings'] for p in score['pillars'].values()) == 0


# --- B3, B6, B8 and the blocking scan ---

def test_run_scan_passes_profile(server, monkeypatch):
    mods, _, _ = server
    scan = mods['tools.scan']
    seen = {}
    monkeypatch.setattr(scan, 'run_scan_async', lambda **kw: seen.update(kw) or {'status': 'started'})
    _call(scan.handle_tool, 'run_scan', {'regions': ['us-east-1'], 'profile': 'audit-ro'})
    assert seen['profile'] == 'audit-ro'
    tool = next(t for t in scan.TOOLS if t.name == 'run_scan')
    assert 'profile' in tool.inputSchema['properties']


@pytest.mark.parametrize('bad', ['--debug', '-x', 'a b', 'x;y', ''])
def test_bad_profile_is_refused(server, bad):
    mods, _, _ = server
    with pytest.raises(mods['scanner'].ScanError, match='Invalid AWS profile'):
        mods['scanner']._build_scan_cmd(regions=['us-east-1'], profile=bad)


def test_tools_that_may_scan_are_not_read_only(server):
    mods, _, _ = server
    hints = {}
    for m in ('tools.rules', 'tools.findings', 'tools.scan', 'tools.wa_pillars'):
        for t in mods[m].TOOLS:
            hints[t.name] = t.annotations.readOnlyHint
    may_scan = {'run_scan', 'get_wa_score', 'get_security_risks', 'get_reliability_risks',
                'get_operational_gaps', 'get_performance_opportunities', 'get_cost_waste'}
    assert len(hints) == 14
    assert {n for n, ro in hints.items() if ro is False} == may_scan
    assert all(hints[n] is True for n in hints if n not in may_scan)


def test_no_dead_mcp_cache_path(server):
    mods, _, _ = server
    assert not hasattr(mods['cache'], 'CACHE_DIR')
    assert not hasattr(mods['cache'].CacheManager, 'save_scan_results')


def test_auto_scan_runs_off_the_event_loop(server, monkeypatch):
    mods, _, adminlte = server
    wa = mods['tools.wa_pillars']

    def slow_scan(**kw):
        time.sleep(0.5)
        _api_fixture(adminlte)
        return {'status': 'completed'}

    monkeypatch.setattr(wa, 'run_scan', slow_scan)

    async def main():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1

        t = asyncio.create_task(ticker())
        out = await wa.handle_tool('get_wa_score', {'regions': ['us-east-1']})
        t.cancel()
        return json.loads(out[0].text), ticks

    score, ticks = asyncio.run(main())
    assert score['total_findings'] == TOTAL
    assert ticks >= 5  # the loop kept running while the scan slept


def test_auto_scan_refuses_while_run_scan_is_running(server, monkeypatch):
    mods, _, _ = server
    wa = mods['tools.wa_pillars']
    monkeypatch.setattr(wa, 'get_scan_progress', lambda: {'status': 'running'})
    monkeypatch.setattr(wa, 'run_scan', lambda **kw: pytest.fail('must not scan'))
    out = _call(wa.handle_tool, 'get_wa_score', {})
    assert out['status'] == 'scan_error' and 'still running' in out['message']


# --- One scan at a time, and no partial results while it runs ---

def test_run_scan_tool_refused_while_auto_scan_runs(server, monkeypatch):
    """A WA auto-scan (sync run_scan in a thread) and the run_scan tool share one lock."""
    import threading
    mods, _, _ = server
    scanner = mods['scanner']
    started, release = threading.Event(), threading.Event()

    def fake_run(cmd, **kw):
        started.set()
        release.wait(5)
        return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()

    monkeypatch.setattr(scanner.subprocess, 'run', fake_run)
    monkeypatch.setattr(scanner.subprocess, 'Popen', lambda *a, **k: pytest.fail('second scan started'))
    t = threading.Thread(target=scanner.run_scan, kwargs={'regions': ['us-east-1']})
    t.start()
    try:
        assert started.wait(5)
        assert scanner.get_scan_progress()['status'] == 'running'
        out = _call(mods['tools.scan'].handle_tool, 'run_scan', {'regions': ['us-east-1']})
        assert out['status'] == 'already_running'
        with pytest.raises(scanner.ScanError, match='already running'):
            scanner.run_scan(regions=['us-east-1'])
    finally:
        release.set()
        t.join(5)
    assert not scanner.scan_running()


def test_reads_refused_while_a_scan_runs(server, monkeypatch):
    mods, fork, _ = server
    _fork_fixture(fork)  # partial on-disk results a running scan would leave
    scanner = mods['scanner']
    assert scanner._busy.acquire(blocking=False)
    try:
        h = mods['tools.findings'].handle_tool
        assert _call(h, 'get_findings', {})['status'] == 'scan_running'
        assert _call(h, 'get_summary', {})['status'] == 'scan_running'
        out = _call(mods['tools.wa_pillars'].handle_tool, 'get_security_risks', {})
        assert 'still running' in json.dumps(out)
        assert _call(mods['tools.scan'].handle_tool, 'get_scan_status', {})['status'] == 'running'
    finally:
        scanner._busy.release()
    assert _call(mods['tools.findings'].handle_tool, 'get_findings', {})['total_findings'] == TOTAL


def test_half_written_api_full_falls_back_to_fork(server):
    mods, fork, adminlte = server
    _fork_fixture(fork)
    (adminlte / ACCOUNT).mkdir()
    (adminlte / ACCOUNT / 'api-full.json').write_text('{"s3": {"detail": {"us-east-1": ')
    cached = mods['cache'].cache_manager.get_scan_results()
    assert cached['source'] == str(fork)
    assert mods['cache'].cache_manager.get_scan_results(ACCOUNT) is None
    assert _call(mods['tools.findings'].handle_tool, 'get_findings', {})['total_findings'] == TOTAL
