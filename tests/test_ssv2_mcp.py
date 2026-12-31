"""ssv2_mcp (MCP stage 2) on real result files, with exact counts.

tests/fixtures/ssv2_mcp/ holds one AWS Emulator 1.0.1288 state (s3, iam,
guardduty seeded by their simulation scripts, account 000000000000):

  store/      the server's own store after scan s3,iam,guardduty in us-east-1
  api-full.json  main.py's full report of the same state (frameworks CIS, PBMY,
                 SSB kept), for the load_report and framework checks

Store: 419 failed rows (s3 371, iam 48). The full report has 420: the extra
row is iam scannerRoleOverPermissive, which only main.py's scan-role check makes.
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile

import botocore.exceptions
import pytest

pytest.importorskip('mcp')

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(REPO, 'tests', 'fixtures', 'ssv2_mcp')
ACCOUNT = '000000000000'
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from ssv2_mcp import catalog, engine, marker, reports, results, store, tools, validate  # noqa: E402

TOTAL = 419
BY_SERVICE = {'s3': 371, 'iam': 48}
BY_SEVERITY = {'Informational': 140, 'Low': 129, 'Medium': 115, 'High': 35}
BY_PILLAR = {'Security': 239, 'Operational Excellence': 67, 'Reliability': 56,
             'Cost Optimization': 30, 'Performance Efficiency': 27}
NEW_TOOLS = ['scan', 'triage_scan', 'scan_status', 'findings', 'summary', 'top_risks', 'explain_finding',
             'framework_status', 'ship_kpis', 'remediation_plan', 'load_report', 'diff_scans',
             'org_scan', 'org_summary']
OLD_TOOLS = ['list_rules', 'get_rule_detail', 'list_supported_services', 'list_supported_frameworks',
             'run_scan', 'get_scan_status', 'get_findings', 'get_summary', 'get_wa_score',
             'get_security_risks', 'get_reliability_risks', 'get_operational_gaps',
             'get_performance_opportunities', 'get_cost_waste']
MAY_SCAN = {'scan', 'triage_scan', 'findings', 'summary', 'top_risks', 'framework_status', 'ship_kpis',
            'remediation_plan', 'run_scan', 'get_wa_score', 'get_security_risks', 'get_reliability_risks',
            'get_operational_gaps', 'get_performance_opportunities', 'get_cost_waste', 'org_scan'}


def run(coro):
    return asyncio.run(coro)


def fixture_record(region, service):
    with open(os.path.join(FIX, 'store', ACCOUNT, region, f'{service}.json')) as f:
        return json.load(f)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / 'store'
    monkeypatch.setenv('SSV2_MCP_HOME', str(h))
    # Scans without regions use the default region; keep it fixed.
    monkeypatch.setenv('AWS_DEFAULT_REGION', 'us-east-1')
    monkeypatch.delenv('AWS_REGION', raising=False)
    monkeypatch.delenv('AWS_PROFILE', raising=False)
    return h


@pytest.fixture
def filled(home):
    shutil.copytree(os.path.join(FIX, 'store'), home)
    return home


@pytest.fixture(autouse=True)
def _no_reports():
    reports._loaded.clear()
    yield
    reports._loaded.clear()


# --- fakes for scans: no AWS, no CheckRunner ---------------------------------

class FakeSTS:
    def __init__(self, account):
        self.account = account

    def get_caller_identity(self):
        return {'Account': self.account}


class FakeSession:
    def __init__(self, account=ACCOUNT):
        self.account = account

    def client(self, name, **kw):
        assert name == 'sts'
        return FakeSTS(self.account)


class FakeWorld:
    """Session factory, runner and marker maker that record what they were asked."""

    def __init__(self, delay=0.0, marker_error=None):
        self.delay = delay
        self.marker_error = marker_error
        self.runs = []
        self.markers = []
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def session(self, profile, region):
        return FakeSession()

    def runner(self, service, check, region, session):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            print('noise from a driver')          # must not reach the MCP stream
            time.sleep(self.delay)
            self.runs.append((service, check, region))
            reg = 'GLOBAL' if service in catalog.GLOBAL_SERVICES else 'us-east-1'
            rec = fixture_record(reg, service)
            res = rec['results']
            if check:
                res = {rid: {k: v for k, v in r.items() if k.lower() == check.lower()} for rid, r in res.items()}
                res = {rid: r for rid, r in res.items() if r}
            return res, []
        finally:
            with self.lock:
                self.active -= 1

    def make_marker(self, session, region, used=()):
        if self.marker_error:
            raise marker.MarkerError(self.marker_error, 'denied')
        name = f'ssv2-mcp-{len(self.markers):012x}'
        self.markers.append((name, region))
        return name

    def engine(self):
        return engine.Engine(self.session, self.runner, self.make_marker)


# --- adapters: store and api-full give the same rows -------------------------

def test_store_view_exact_counts(filled):
    v = results.view_from_records(store.records(ACCOUNT))
    s = results.summary(v.rows)
    assert s == {'total_findings': TOTAL, 'by_service': BY_SERVICE, 'by_pillar': BY_PILLAR, 'by_severity': BY_SEVERITY}
    assert sorted((c['service'], c['region'], c['resources']) for c in v.coverage) == [
        ('guardduty', 'us-east-1', 0), ('iam', 'GLOBAL', 21), ('s3', 'us-east-1', 31)]


def test_report_view_matches_store_but_scan_role_row(filled):
    with open(os.path.join(FIX, 'api-full.json')) as f:
        rep = results.view_from_report(json.load(f), 'report')
    st = results.view_from_records(store.records(ACCOUNT))
    key = lambda v: {(r['region'], r['service'], r['resource'], r['rule']) for r in v.rows}  # noqa: E731
    assert len(rep.rows) == 420
    assert key(rep) - key(st) == {('GLOBAL', 'iam', 'Account::Config', 'scannerRoleOverPermissive')}
    assert key(st) - key(rep) == set()
    # Severity and pillar agree row by row.
    rows = {(r['region'], r['service'], r['resource'], r['rule']): (r['severity'], r['pillar']) for r in rep.rows}
    assert all(rows[(r['region'], r['service'], r['resource'], r['rule'])] == (r['severity'], r['pillar']) for r in st.rows)


@pytest.mark.parametrize('fw', ['CIS', 'PBMY', 'SSB'])
def test_framework_computed_from_store_equals_full_report(filled, fw):
    with open(os.path.join(FIX, 'api-full.json')) as f:
        rep = json.load(f)['framework_' + fw]
    got = results.compute_framework(results.view_from_records(store.records(ACCOUNT)), fw)
    assert got['controls'] == rep['controls']
    assert got['summary'] == rep['summary']
    assert got.get('kpi') == rep.get('kpi')


def test_report_only_frameworks_are_never_run(filled):
    v = results.view_from_records(store.records(ACCOUNT))
    for fw in ('WAFS', 'WAFS2027'):
        with pytest.raises(ValueError, match='full report'):
            results.compute_framework(v, fw)


def test_fail_rows_only_and_unknown_rules_dropped(home):
    store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::b': {
        'BucketVersioning': [-1, 'Off'], 'BucketLogging': [1, 'On'], 'NotARule': [-1, 'x'],
        'BucketReplication': [0, 'n/a']}})
    v = results.view_from_records(store.records(ACCOUNT))
    assert [(r['rule'], r['value']) for r in v.rows] == [('BucketVersioning', 'Off')]


# --- store: results add up ----------------------------------------------------

def test_store_adds_up_and_keeps_previous(home):
    s3 = fixture_record('us-east-1', 's3')['results']
    iam = fixture_record('GLOBAL', 'iam')['results']
    store.put(ACCOUNT, 'us-east-1', 's3', s3, now=1000)
    store.put(ACCOUNT, 'GLOBAL', 'iam', iam, now=1001)
    assert sorted(r['service'] for r in store.records(ACCOUNT)) == ['iam', 's3']
    one = {'Bucket::only': {'BucketVersioning': [-1, 'Off']}}
    store.put(ACCOUNT, 'us-east-1', 's3', one, now=2000)
    assert store.get(ACCOUNT, 'us-east-1', 's3')['results'] == one
    assert store.get(ACCOUNT, 'us-east-1', 's3', prev=True)['results'] == s3
    assert store.get(ACCOUNT, 'GLOBAL', 'iam')['results'] == iam
    mode = os.stat(home / ACCOUNT / 'us-east-1' / 's3.json').st_mode & 0o777
    assert mode == 0o600


def test_single_check_scan_merges(home):
    store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {'BucketVersioning': [-1, 'Off'], 'BucketLogging': [-1, 'Off']}}, now=1000)
    store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {'BucketVersioning': [1, 'On']}}, check='BucketVersioning', now=5000)
    rec = store.get(ACCOUNT, 'us-east-1', 's3')
    assert rec['results'] == {'Bucket::a': {'BucketLogging': [-1, 'Off'], 'BucketVersioning': [1, 'On']}}
    assert store.age_seconds(rec, now=6000) == 5000
    assert store.age_seconds(rec, 'bucketversioning', now=6000) == 1000


def test_corrupt_store_file_is_skipped(filled):
    (filled / ACCOUNT / 'us-east-1' / 's3.json').write_text('{"schema": 1, "results": ')
    v = results.view_from_records(store.records(ACCOUNT))
    assert results.summary(v.rows)['by_service'] == {'iam': 48}


# --- engine: on-demand scans, marker, one at a time ----------------------------

def test_scan_tool_stores_results_and_one_marker(home):
    w = FakeWorld()
    h = tools.Handlers(w.engine())
    out = run(h.call('scan', {'services': ['s3', 'iam', 'guardduty'], 'regions': ['us-east-1']}))
    assert out['scans']['complete'] is True
    assert out['summary']['total_findings'] == TOTAL
    assert sorted(w.runs) == [('guardduty', None, 'us-east-1'), ('iam', None, 'us-east-1'), ('s3', None, 'us-east-1')]
    assert [m[0] for m in w.markers] == ['ssv2-mcp-000000000000']
    # Fresh: reused, no new scan, no new marker.
    out = run(h.call('summary', {'services': ['s3'], 'regions': ['us-east-1']}))
    assert out['total_findings'] == 371
    assert out['scans']['items'][0]['state'] == 'cached'
    assert len(w.runs) == 3 and len(w.markers) == 1


def test_marker_once_per_account_per_server_start(home):
    w = FakeWorld()

    async def go():
        h = tools.Handlers(w.engine())
        await h.call('scan', {'services': ['s3'], 'regions': ['us-east-1']})
        await h.call('scan', {'services': ['s3'], 'regions': ['us-east-1'], 'force_rescan': True})
        await h.call('scan', {'services': ['iam']})
    run(go())
    assert len(w.runs) == 3 and len(w.markers) == 1
    run(go())                                    # a new server start: a new marker
    assert len(w.markers) == 2
    assert w.markers[0][0] != w.markers[1][0]


def test_marker_failure_refuses_scan_and_retries(home):
    w = FakeWorld(marker_error='AccessDenied')
    h = tools.Handlers(w.engine())
    out = run(h.call('scan', {'services': ['s3'], 'regions': ['us-east-1']}))
    item = out['scans']['items'][0]
    assert item['state'] == 'failed' and 'audit marker stack' in item['error'] and 'AccessDenied' in item['error']
    assert w.runs == [] and store.records(ACCOUNT) == []
    w.marker_error = None
    out = run(h.call('scan', {'services': ['s3'], 'regions': ['us-east-1']}))
    assert out['scans']['complete'] and len(w.markers) == 1 and len(w.runs) == 1


class FakeCfn:
    def __init__(self, fail_codes):
        self.fail = list(fail_codes)
        self.created = []

    def create_stack(self, StackName, TemplateBody):
        self.created.append(StackName)
        if self.fail:
            code = self.fail.pop(0)
            raise botocore.exceptions.ClientError({'Error': {'Code': code, 'Message': code}}, 'CreateStack')


class CfnSession:
    def __init__(self, cfn):
        self.cfn = cfn
        self.regions = []

    def client(self, name, config=None):
        assert name == 'cloudformation'
        self.regions.append(config.region_name)
        return self.cfn


def test_marker_name_clash_gets_new_name_never_exits():
    cfn = FakeCfn(['AlreadyExistsException', 'AlreadyExistsException'])
    name = marker.create(CfnSession(cfn), 'ap-southeast-1')
    assert len(cfn.created) == 3 and len(set(cfn.created)) == 3
    assert name == cfn.created[-1]
    assert all(n.startswith('ssv2-mcp-') and len(n) == len('ssv2-mcp-') + 12 for n in cfn.created)


def test_marker_errors_raise_not_exit():
    sess = CfnSession(FakeCfn(['AccessDenied']))
    with pytest.raises(marker.MarkerError) as e:
        marker.create(sess, 'us-east-1')
    assert e.value.code == 'AccessDenied' and sess.regions == ['us-east-1']
    with pytest.raises(marker.MarkerError):
        marker.create(CfnSession(FakeCfn(['AlreadyExistsException'] * 9)), 'us-east-1')


def test_marker_template_is_the_main_py_one():
    cfn = FakeCfn([])
    bodies = []
    cfn.create_stack = lambda StackName, TemplateBody: bodies.append(TemplateBody)
    marker.create(CfnSession(cfn), 'us-east-1')
    assert "Description: '[aws-gh-ss-v2] Service Screener V2'" in bodies[0]
    assert 'Custom::NullResource' in bodies[0]


def test_main_py_marker_still_exits_on_error(monkeypatch):
    from utils.CfnTrail import CfnTrail
    t = CfnTrail()
    t.cfClient = FakeCfn(['AccessDenied'])
    t.additionalDesc = None
    with pytest.raises(SystemExit):
        t.createStack()
    assert t.getStackName().startswith('ssv2-') and not t.getStackName().startswith('ssv2-mcp-')


def test_one_scan_at_a_time_and_loop_keeps_running(home):
    w = FakeWorld(delay=0.3)
    ticks = []

    async def ticker(stop):
        while not stop.is_set():
            ticks.append(time.time())
            await asyncio.sleep(0.02)

    async def go():
        h = tools.Handlers(w.engine())
        stop = asyncio.Event()
        t = asyncio.create_task(ticker(stop))
        a = h.call('scan', {'services': ['s3', 'guardduty'], 'regions': ['us-east-1']})
        b = h.call('scan', {'services': ['s3'], 'regions': ['us-east-1']})      # joins the running s3 scan
        ra, rb = await asyncio.gather(a, b)
        stop.set()
        await t
        return ra, rb
    ra, rb = run(go())
    assert w.max_active == 1
    assert sorted(w.runs) == [('guardduty', None, 'us-east-1'), ('s3', None, 'us-east-1')]
    assert ra['scans']['complete'] and rb['scans']['complete']
    assert len(ticks) >= 15


def test_partial_answer_while_scans_run(home):
    w = FakeWorld(delay=0.5)

    async def go():
        h = tools.Handlers(w.engine())
        first = await h.call('summary', {'services': ['s3', 'iam'], 'regions': ['us-east-1'], 'wait_seconds': 0})
        status = await h.call('scan_status', {})
        await asyncio.sleep(1.4)
        later = await h.call('summary', {'services': ['s3', 'iam'], 'regions': ['us-east-1'], 'wait_seconds': 0})
        return first, status, later
    first, status, later = run(go())
    assert first['scans']['complete'] is False
    assert sorted(i['state'] for i in first['scans']['items']) == ['queued', 'running']
    assert first['total_findings'] == 0 and first['coverage']['not_scanned'] == ['s3', 'iam']
    assert 'Partial' in first['note']
    assert status['status'] == 'running' and len(status['running']) == 1 and len(status['queued']) == 1
    assert later['scans']['complete'] is True and later['total_findings'] == TOTAL


def test_single_check_scan(home):
    w = FakeWorld()
    h = tools.Handlers(w.engine())
    out = run(h.call('scan', {'services': ['s3'], 'regions': ['us-east-1'], 'check': 'bucketversioning'}))
    assert w.runs == [('s3', 'BucketVersioning', 'us-east-1')]
    assert out['summary']['total_findings'] == 27
    assert out['coverage']['scanned'][0]['scope'] == 'checks'
    out = run(h.call('scan', {'services': ['s3', 'iam'], 'check': 'BucketVersioning'}))
    assert out == {'status': 'error', 'error': 'check needs exactly one service'}
    out = run(h.call('scan', {'services': ['s3'], 'check': 'NoSuchCheck'}))
    assert out['status'] == 'error' and 'Unknown check' in out['error']


def test_wrong_account_credentials_refused(home):
    w = FakeWorld()
    eng = w.engine()
    eng._identities[None] = ('111111111111', time.time())
    h = tools.Handlers(eng)
    out = run(h.call('scan', {'services': ['s3'], 'regions': ['us-east-1']}))
    assert out['scans']['items'][0]['state'] == 'failed'
    assert 'not 111111111111' in out['scans']['items'][0]['error'] and w.runs == []


# --- input validation ------------------------------------------------------------

@pytest.mark.parametrize('args', [
    {'services': ['s3'], 'profile': '--help'}, {'services': ['s3'], 'profile': '-r'},
    {'services': ['s3'], 'profile': 'a b'}, {'services': ['s3'], 'regions': ['-us-east-1']},
    {'services': ['s3'], 'regions': ['../../etc']}, {'services': ['../s3']}, {'services': ['-s3']},
    {'services': ['nosuchsvc']}, {'services': ['s3'], 'check': '-x'}, {'services': ['s3'], 'wait_seconds': 9999},
    {'services': ['s3'], 'regions': ['us-east-1\n']}, {'services': ['s3'], 'profile': 'default\n'},
    {'services': ['s3\n']},
])
def test_scan_inputs_refused_before_any_aws_call(home, args):
    w = FakeWorld()
    out = run(tools.Handlers(w.engine()).call('scan', args))
    assert out['status'] == 'error'
    assert w.runs == [] and w.markers == []


@pytest.mark.parametrize('acct', ['../../..', '123', '-000000000000', '0000000000001',
                                  '000000000000\n', '\uff10\uff10\uff10000000000'])
def test_bad_account_ids(filled, acct):
    out = run(tools.Handlers(FakeWorld().engine()).call('summary', {'account_id': acct}))
    assert out['status'] == 'error' and 'Invalid account ID' in out['error']


def test_store_paths_are_checked():
    for bad in (('..', 'us-east-1', 's3'), (ACCOUNT, '../x', 's3'), (ACCOUNT, 'us-east-1', '../s3'),
                (ACCOUNT, 'us-east-1\n', 's3'), (ACCOUNT + '\n', 'us-east-1', 's3'), (ACCOUNT, 'us-east-1', 's3\n')):
        with pytest.raises(validate.InputError):
            store.get(*bad)


def test_store_folders_are_owner_only_under_umask_022(tmp_path, monkeypatch):
    # mkdir(parents=True) would give the parent folders 0755 under umask 022.
    monkeypatch.setenv('SSV2_MCP_HOME', str(tmp_path / 'ssv2' / 'mcp'))
    old = os.umask(0o022)
    try:
        store.put(ACCOUNT, 'us-east-1', 's3', {'r': {'BucketVersioning': [-1, 'x']}})
    finally:
        os.umask(old)
    for d in (tmp_path / 'ssv2', tmp_path / 'ssv2' / 'mcp', tmp_path / 'ssv2' / 'mcp' / ACCOUNT,
              tmp_path / 'ssv2' / 'mcp' / ACCOUNT / 'us-east-1'):
        assert oct(d.stat().st_mode & 0o777) == '0o700', d
    assert oct((tmp_path / 'ssv2' / 'mcp' / ACCOUNT / 'us-east-1' / 's3.json').stat().st_mode & 0o777) == '0o600'


# --- answers -----------------------------------------------------------------

def handlers():
    return tools.Handlers(FakeWorld().engine())


def test_findings_paging_and_filters(filled):
    h = handlers()
    out = run(h.call('findings', {'severity': 'High', 'limit': 5}))
    assert out['total_findings'] == 35 and out['returned'] == 5
    assert out['findings'][0]['severity'] == 'High'
    page2 = run(h.call('findings', {'severity': 'High', 'limit': 5, 'offset': 5}))
    assert {f['resource'] + f['rule'] for f in page2['findings']}.isdisjoint(
        {f['resource'] + f['rule'] for f in out['findings']})
    assert run(h.call('findings', {'pillar': 'Security', 'limit': 0}))['total_findings'] == 239
    assert run(h.call('findings', {'rule': 'BucketVersioning', 'limit': 0}))['total_findings'] == 27


def test_summary_and_coverage(filled):
    out = run(handlers().call('summary', {}))
    assert out['total_findings'] == TOTAL and out['by_pillar'] == BY_PILLAR
    assert len(out['coverage']['scanned']) == 3 and 'scans' not in out


def test_top_risks(filled):
    out = run(handlers().call('top_risks', {'n': 5}))
    got = [(t['service'], t['rule'], t['severity'], t['resources']) for t in out['top_risks']]
    assert got == [('iam', 'roleConfusedDeputy', 'High', 3), ('s3', 'PublicAccessBlock', 'High', 3),
                   ('s3', 'PublicReadAccessBlock', 'High', 3), ('s3', 'WildcardPrincipalsActions', 'High', 3),
                   ('iam', 'FullAdminAccess', 'High', 2)]
    by_p = run(handlers().call('top_risks', {'n': 1, 'by': 'pillar'}))['top_risks']
    assert sorted(t['pillar'] for t in by_p) == sorted(BY_PILLAR)


class TriageWorld(FakeWorld):
    """Foundation services without a fixture scan clean."""

    def runner(self, service, check, region, session):
        reg = 'GLOBAL' if service in catalog.GLOBAL_SERVICES else 'us-east-1'
        if not os.path.exists(os.path.join(FIX, 'store', ACCOUNT, reg, f'{service}.json')):
            self.runs.append((service, check, region))
            return {}, []
        return super().runner(service, check, region, session)


def test_triage_scan_pillar(home):
    h = tools.Handlers(TriageWorld().engine())
    base = run(h.call('triage_scan', {'region': 'us-east-1', 'n': 50}))
    assert 'pillar' not in base and base['summary']['total_findings'] > 0
    # Empty pillar is the same as none: unchanged output shape.
    same = run(h.call('triage_scan', {'region': 'us-east-1', 'n': 50, 'pillar': ''}))
    assert same['summary'] == base['summary'] and same['top_risks'] == base['top_risks'] and 'pillar' not in same
    sec = run(h.call('triage_scan', {'region': 'us-east-1', 'n': 50, 'pillar': 'Security'}))
    assert sec['pillar'] == 'Security'
    assert sec['summary']['by_pillar'] == {'Security': base['summary']['by_pillar']['Security']}
    assert sec['summary']['total_findings'] == base['summary']['by_pillar']['Security']
    assert sec['top_risks'] and all(t['pillar'] == 'Security' for t in sec['top_risks'])
    assert sec['top_risks'] == [t for t in base['top_risks'] if t['pillar'] == 'Security'][:len(sec['top_risks'])]


@pytest.mark.parametrize('bad', ['Text', 'S', 'security', 'Nope', 5, ['Security'], 'Security\n'])
def test_triage_scan_bad_pillar_refused_before_any_aws_call(home, bad):
    w = TriageWorld()
    out = run(tools.Handlers(w.engine()).call('triage_scan', {'pillar': bad}))
    assert out['status'] == 'error' and out['error'].startswith('Invalid pillar')
    assert 'Security, Reliability' in out['error']
    assert w.runs == [] and w.markers == []


def test_triage_scan_pillar_schema_matches_other_tools():
    tri = next(t for t in tools.TOOLS if t.name == 'triage_scan').inputSchema['properties']['pillar']['enum']
    assert tri == [p for p in tools.P_FILTER['pillar']['enum'] if p != 'Text']
    # One list for the schema and the handler check, and it names the same pillars as catalog.
    assert tri is tools.TRIAGE_PILLARS
    assert sorted(tri) == sorted(p for p in catalog.PILLARS.values() if p != 'Text')
    assert [validate.pillar(p, tools.TRIAGE_PILLARS) for p in tri] == tri


def test_remediation_plan(filled):
    out = run(handlers().call('remediation_plan', {'min_severity': 'High', 'limit': 3}))
    assert out['total_rules'] == 24 and out['returned'] == 3
    assert [(s['service'], s['rule'], s['resources'], s['quick_win']) for s in out['steps']] == [
        ('iam', 'FullAdminAccess', 2, True), ('iam', 'InlinePolicyFullAdminAccess', 1, True),
        ('iam', 'enableCostBudget', 1, True)]
    assert out['markdown'].startswith('# Remediation plan')
    assert 'never runs' in out['markdown']


def test_remediation_command_resolved(filled):
    v = results.view_from_records(store.records(ACCOUNT))
    row = next(r for r in v.rows if r['rule'] == 'BucketVersioning')
    cmd, unresolved = results.remediation_command(v, row, catalog.rule_meta('s3', 'BucketVersioning'))
    assert cmd == f"aws s3api put-bucket-versioning --bucket {row['resource'].split('::')[1]} --versioning-configuration Status=Enabled"
    assert unresolved == []


def test_explain_finding(filled):
    out = run(handlers().call('explain_finding', {'rule': 'BucketVersioning', 'resource': 'ss-test-s3-bucket-001-1798602484'}))
    assert out['service'] == 's3' and out['pillar'] == 'Reliability' and out['severity'] == 'Low'
    assert out['findings']['total'] == 27
    assert out['frameworks'] and all(f['framework'] in catalog.frameworks() for f in out['frameworks'])
    unknown = run(handlers().call('explain_finding', {'rule': 'NoSuchRule'}))
    assert unknown['status'] == 'error'


# --- fix format: Terraform and CDK snippets (remediation_iac.json) ------------

IAC_DATA = os.path.join(REPO, 'ssv2_mcp', 'remediation_iac.json')
PLAN_ALL = {'min_severity': 'Medium', 'limit': 100}


@pytest.fixture
def filled_iac(filled):
    """The fixture store with one bucket failing SSEWithKMS: the emulator state
    has none, and the rule has Terraform and CDK snippets."""
    f = filled / ACCOUNT / 'us-east-1' / 's3.json'
    rec = json.loads(f.read_text())
    rid = next(k for k, r in sorted(rec['results'].items()) if 'SSEWithKMS' in r)
    rec['results'][rid]['SSEWithKMS'] = [-1, 'Off']
    f.write_text(json.dumps(rec))
    return filled


def _step(out, rule):
    return next(s for s in out['steps'] if s['rule'] == rule)


def _same(a, b):
    # coverage carries age_seconds, which moves between two calls
    return {k: v for k, v in a.items() if k != 'coverage'} == {k: v for k, v in b.items() if k != 'coverage'}


@pytest.mark.parametrize('fmt', [{}, {'format': 'cli'}, {'format': ''}])
def test_fix_format_default_output_unchanged(filled_iac, fmt):
    plan = run(handlers().call('remediation_plan', PLAN_ALL))
    assert _same(run(handlers().call('remediation_plan', {**PLAN_ALL, **fmt})), plan)
    assert 'format' not in plan and 'review_note' not in plan
    assert all('iac' not in s for s in plan['steps'])
    ex = {'rule': 'SSEWithKMS', 'service': 's3'}
    base = run(handlers().call('explain_finding', ex))
    assert _same(run(handlers().call('explain_finding', {**ex, **fmt})), base)
    assert not {'format', 'iac', 'review_note'} & set(base)


def test_remediation_plan_terraform(filled_iac):
    out = run(handlers().call('remediation_plan', {**PLAN_ALL, 'format': 'terraform'}))
    assert out['format'] == 'terraform' and out['review_note'] == results.IAC_REVIEW_NOTE
    data = json.load(open(IAC_DATA))['s3.SSEWithKMS']
    fix = _step(out, 'SSEWithKMS')['iac']
    assert fix['available'] is True and list(fix['snippets']) == ['terraform']
    tf = fix['snippets']['terraform']
    assert tf['resource'] == data['terraform']['resource'] and tf['set'] == data['terraform']['set']
    assert tf['snippet'].startswith(f'resource "{tf["resource"]}" "<name>" {{')
    assert 'sse_algorithm     = "aws:kms"' in tf['snippet'] and fix['note'] == data['note']
    none = _step(out, 'FullAdminAccess')['iac']
    assert none == {'available': False,
                    'message': 'No Terraform fix for iam FullAdminAccess yet. Use the CLI command or the docs.'}
    md = out['markdown']
    assert results.IAC_REVIEW_NOTE in md and '```hcl' in md and 'Terraform (`aws_s3_bucket_server_side' in md
    assert '```sh' not in md       # terraform only: no CLI commands in the markdown


def test_remediation_plan_all_keeps_cli(filled_iac):
    out = run(handlers().call('remediation_plan', {**PLAN_ALL, 'format': 'all'}))
    fix = _step(out, 'SSEWithKMS')['iac']
    assert list(fix['snippets']) == ['terraform', 'cdk-python', 'cdk-typescript']
    assert fix['snippets']['cdk-python']['snippet'] == 'encryption=s3.BucketEncryption.KMS_MANAGED, bucket_key_enabled=True'
    assert '```sh' in out['markdown'] and '```python' in out['markdown'] and '```typescript' in out['markdown']
    cli = run(handlers().call('remediation_plan', PLAN_ALL))
    assert [s['commands'] for s in out['steps']] == [s['commands'] for s in cli['steps']]
    assert 'No Terraform, CDK Python, CDK TypeScript fix for iam FullAdminAccess' in out['markdown']


def test_explain_finding_cdk(filled_iac):
    out = run(handlers().call('explain_finding', {'rule': 'SSEWithKMS', 'service': 's3', 'format': 'cdk-typescript'}))
    assert out['format'] == 'cdk-typescript' and out['review_note'] == results.IAC_REVIEW_NOTE
    ts = out['iac']['snippets']['cdk-typescript']
    assert ts == {'construct': 'aws_s3.Bucket', 'set': ts['snippet'], 'doc': ts['doc'],
                  'snippet': 'encryption: s3.BucketEncryption.KMS_MANAGED, bucketKeyEnabled: true'}
    no = run(handlers().call('explain_finding', {'rule': 'BucketVersioning', 'format': 'cdk-python'}))
    assert no['iac'] == {'available': False,
                         'message': 'No CDK Python fix for s3 BucketVersioning yet. Use the CLI command or the docs.'}
    assert no['remediation'] == run(handlers().call('explain_finding', {'rule': 'BucketVersioning'}))['remediation']


@pytest.mark.parametrize('bad', ['hcl', 'Terraform', 'cdk', 'cli\n', 5, ['terraform'], True])
@pytest.mark.parametrize('tool', ['remediation_plan', 'explain_finding'])
def test_fix_format_refused_before_any_aws_call(home, tool, bad):
    w = FakeWorld()
    out = run(tools.Handlers(w.engine()).call(tool, {'rule': 'SSEWithKMS', 'services': ['s3'], 'format': bad}
                                              if tool == 'explain_finding' else {'services': ['s3'], 'format': bad}))
    assert out['status'] == 'error' and out['error'].startswith('Invalid format')
    assert 'cli, terraform, cdk-python, cdk-typescript, all' in out['error']
    assert w.runs == [] and w.markers == []


def test_fix_format_schema_enum():
    for name in ('remediation_plan', 'explain_finding'):
        p = next(t for t in tools.TOOLS if t.name == name).inputSchema['properties']['format']
        assert p['enum'] == list(results.FIX_FORMATS) and p['default'] == 'cli'


def test_every_iac_entry_renders_its_own_text():
    data = json.load(open(IAC_DATA))
    assert results._iac() is results._iac()          # read once
    for key, e in data.items():
        svc, rule = key.split('.', 1)
        fix = results.iac_fix(svc, rule, 'all')
        s = fix['snippets']
        assert s['cdk-python']['snippet'] == e['cdk']['python'] and s['cdk-typescript']['snippet'] == e['cdk']['typescript']
        assert all('  ' + ln in s['terraform']['snippet'].splitlines() for ln in e['terraform']['set'].splitlines())


def test_framework_status_and_ship_kpis(filled):
    out = run(handlers().call('framework_status', {'framework': 'CIS', 'status': 'fail', 'limit': 100}))
    assert out['from'] == 'computed' and out['counts'] == {'manual': 0, 'compliant': 31, 'need_attention': 7}
    assert out['total_controls'] == 7 and all(c['status'] == -1 for c in out['controls'])
    k = run(handlers().call('ship_kpis', {}))
    assert {x['id']: x['value'] for x in k['kpi']} == {
        'openHighFindings': 35, 'failedHighControls': 6, 'unusedAccessKeys': 0, 'unusedRoles': 0,
        'unusedPasswords': 0, 'openExposureFindings': None}
    bad = run(handlers().call('framework_status', {'framework': 'WAFS'}))
    assert bad['status'] == 'error' and 'full report' in bad['error']


def test_load_report_file_folder_zip(tmp_path, home):
    h = handlers()
    out = run(h.call('load_report', {'path': os.path.join(FIX, 'api-full.json')}))
    assert out['report_id'] == 'report-1' and out['total_findings'] == 420
    assert out['frameworks'] == ['CIS', 'PBMY', 'SSB'] and out['account'] == ACCOUNT
    acct = tmp_path / 'r' / 'aws' / ACCOUNT
    acct.mkdir(parents=True)
    shutil.copy(os.path.join(FIX, 'api-full.json'), acct / 'api-full.json')
    assert run(h.call('load_report', {'path': str(tmp_path / 'r')}))['total_findings'] == 420
    z = tmp_path / 'output.zip'
    with zipfile.ZipFile(z, 'w') as zf:
        zf.write(acct / 'api-full.json', f'aws/{ACCOUNT}/api-full.json')
    rid = run(h.call('load_report', {'path': str(z)}))['report_id']
    fw = run(h.call('framework_status', {'framework': 'PBMY', 'source': rid}))
    assert fw['from'] == 'report' and fw['counts'] == {'manual': 11, 'compliant': 48, 'need_attention': 10}
    s = run(h.call('summary', {'source': rid}))
    assert s['total_findings'] == 420 and s['by_service'] == {'s3': 371, 'iam': 49}
    # remediation commands come from the report's own __remediationByResource
    plan = run(h.call('remediation_plan', {'source': rid, 'min_severity': 'High', 'limit': 1}))
    assert plan['steps'][0]['commands']
    for bad in ('-x', str(tmp_path / 'missing'), str(tmp_path)):
        assert run(h.call('load_report', {'path': bad}))['status'] == 'error'
    # any other file is refused, even a JSON file shaped like a report
    other = tmp_path / 'token-cache.json'
    shutil.copy(os.path.join(FIX, 'api-full.json'), other)
    out = run(h.call('load_report', {'path': str(other)}))
    assert out['status'] == 'error' and 'is not a report' in out['error']
    assert run(h.call('summary', {'source': 'report-99'}))['status'] == 'error'


def test_diff_scans(filled):
    h = handlers()
    rid = run(h.call('load_report', {'path': os.path.join(FIX, 'api-full.json')}))['report_id']
    d = run(h.call('diff_scans', {'a': rid, 'b': 'store'}))
    assert d['counts'] == {'new': 0, 'fixed': 1, 'removed': 0, 'unchanged': 419, 'not_compared_a': 0, 'not_compared_b': 0}
    assert d['fixed'][0]['rule'] == 'scannerRoleOverPermissive'
    # previous vs store after a rescan that fixed one bucket's versioning
    rec = store.get(ACCOUNT, 'us-east-1', 's3')
    res = json.loads(json.dumps(rec['results']))
    rid0 = next(r for r, v in res.items() if v.get('BucketVersioning', [0])[0] == -1)
    res[rid0]['BucketVersioning'] = [1, 'Enabled']
    store.put(ACCOUNT, 'us-east-1', 's3', res)
    d = run(h.call('diff_scans', {}))
    assert d['counts'] == {'new': 0, 'fixed': 1, 'removed': 0, 'unchanged': 370, 'not_compared_a': 0, 'not_compared_b': 48}
    assert d['only_in_b'] == [{'service': 'guardduty', 'region': 'us-east-1'}, {'service': 'iam', 'region': 'GLOBAL'}]


# --- deprecated aliases --------------------------------------------------------

def test_aliases_old_shapes(filled):
    h = handlers()
    f = run(h.call('get_findings', {'status': 'FAIL', 'limit': 2}))
    assert f['total_findings'] == TOTAL and f['returned'] == 2 and 'deprecated' in f
    assert set(f['findings'][0]) == {'service', 'region', 'resource_id', 'check', 'severity', 'pillar', 'status', 'description'}
    assert run(h.call('get_findings', {'status': 'Pass'}))['status'] == 'invalid_status'
    s = run(h.call('get_summary', {}))
    assert s['total_findings'] == TOTAL and s['by_service'] == BY_SERVICE
    wa = run(h.call('get_wa_score', {'auto_scan': False}))
    assert {p: v['total_findings'] for p, v in wa['pillars'].items()} == BY_PILLAR
    sec = run(h.call('get_security_risks', {'severity': 'High', 'limit': 3}))
    assert sec['pillar'] == 'Security' and sec['returned'] == 3
    assert run(h.call('list_rules', {'pillar': 'Unknown'}))['total_rules'] == 0
    assert run(h.call('get_rule_detail', {'rule_id': 'BucketVersioning'}))['service'] == 's3'
    st = run(h.call('get_scan_status', {}))
    assert st['status'] == 'idle' and st['has_cached_results'] is True
    # stage-1 keys of each alias are all there
    assert {'scanned_at', 'cache_age_seconds', 'total_findings', 'returned', 'findings'} <= set(f)
    assert {'scanned_at', 'cache_age_seconds', 'total_findings', 'by_service', 'by_pillar', 'by_severity'} <= set(s)
    assert {'scanned_at', 'total_findings', 'pillars'} <= set(wa)
    assert {'pillar', 'description', 'scanned_at', 'total_findings', 'returned', 'findings'} <= set(sec)
    assert {'status', 'has_cached_results', 'source', 'cache_age_seconds', 'cache_age_human', 'recommendation'} <= set(st)
    assert st['recommendation'] in ('Results are fresh.', 'Consider re-scanning — results are over 24 hours old.')


def test_alias_run_scan_starts_background_scans(home):
    w = FakeWorld()

    async def go():
        h = tools.Handlers(w.engine())
        out = await h.call('run_scan', {'services': ['s3', 'iam'], 'regions': ['us-east-1'], 'frameworks': ['CIS']})
        await asyncio.sleep(0.3)
        return out
    out = run(go())
    assert out['status'] == 'started' and out['scans'] == 2 and 'frameworks is ignored' in out['note']
    assert out['services_to_scan'] == ['s3', 'iam'] and 'estimated_seconds' in out and 'pid' in out
    assert sorted(r[0] for r in w.runs) == ['iam', 's3']


def test_alias_get_scan_status_running_then_completed(home):
    # A stage-1 client polls get_scan_status until 'completed' or 'failed'.
    w = FakeWorld(delay=0.3)

    async def go():
        h = tools.Handlers(w.engine())
        await h.call('run_scan', {'services': ['s3', 'iam'], 'regions': ['us-east-1']})
        await asyncio.sleep(0.1)
        first = await h.call('get_scan_status', {})
        while h.engine.busy():
            await asyncio.sleep(0.05)
        return first, await h.call('get_scan_status', {})
    first, last = run(go())
    assert first['status'] == 'running' and first['progress'] == '0/2 services'
    assert sorted(first['remaining_services']) == ['iam', 's3']
    assert last['status'] == 'completed' and last['services_scanned'] == 2 and 'deprecated' in last


def test_tool_list_and_annotations():
    names = [t.name for t in tools.ALL_TOOLS]
    assert names == NEW_TOOLS + OLD_TOOLS
    for t in tools.ALL_TOOLS:
        a = t.annotations
        assert a.destructiveHint is False
        assert a.readOnlyHint is (t.name not in MAY_SCAN), t.name
        assert a.openWorldHint is (t.name in MAY_SCAN), t.name
        assert t.description.startswith('[Deprecated: use ') is (t.name in OLD_TOOLS)


def test_cli_install_configs(capsys):
    from ssv2_mcp import cli
    cfg = cli.client_config('claude-code', 'ro-profile', 'ap-southeast-1')
    assert cfg['command'].startswith('claude mcp add --env AWS_PROFILE=ro-profile AWS_DEFAULT_REGION=ap-southeast-1 --transport stdio service-screener -- ')
    cur = json.loads(cli.client_config('cursor')['json'])['mcpServers']['service-screener']
    assert cur['type'] == 'stdio' and os.path.isabs(cur['command'])
    for c in ('kiro', 'claude-desktop', 'q-cli'):
        e = json.loads(cli.client_config(c)['json'])['mcpServers']['service-screener']
        assert 'type' not in e and os.path.isabs(e['command'])
    with pytest.raises(validate.InputError):
        cli.client_config('kiro', '--evil')


# --- over stdio ------------------------------------------------------------------

def test_stdio_server(filled, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {k: v for k, v in os.environ.items() if not k.startswith('AWS_')}
    env.update({'SSV2_MCP_HOME': str(filled), 'AWS_EC2_METADATA_DISABLED': 'true',
                'PYTHONPATH': REPO})

    async def go():
        p = StdioServerParameters(command=sys.executable, args=['-m', 'ssv2_mcp'], env=env, cwd=str(tmp_path))
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                # The 26 single-account tools; org_scan and org_summary: tests/test_ssv2_mcp_org.py.
                # shortcut: drop this filter and count 28 once #166 (same lines) is merged.
                listed = [t for t in (await s.list_tools()).tools if t.name not in ('org_scan', 'org_summary')]
                summ = await s.call_tool('summary', {})
                bad = await s.call_tool('summary', {'nope': 1})
                refused = await s.call_tool('scan', {'services': ['s3'], 'profile': '--help'})
                res = await s.read_resource(f'ssv2://scan/{ACCOUNT}/us-east-1/s3')
                rules = await s.read_resource('ssv2://rules/guardduty')
                tmpl = (await s.list_resource_templates()).resourceTemplates
                prompts = (await s.list_prompts()).prompts
                pr = await s.get_prompt('framework-gap', {'framework': 'CIS'})
                fix = await s.get_prompt('explain-and-fix', {'rule': 'EncryptionAtRest'})
                return listed, summ, bad, refused, res, rules, tmpl, prompts, pr, fix
    listed, summ, bad, refused, res, rules, tmpl, prompts, pr, fix = run(go())
    assert len(listed) == 26
    assert summ.structuredContent['total_findings'] == TOTAL
    assert bad.isError and 'Additional properties' in bad.content[0].text
    assert refused.isError and refused.structuredContent['error'] == "Invalid AWS profile name: '--help'"
    assert len(json.loads(res.contents[0].text)['findings']) == 371
    assert len(json.loads(rules.contents[0].text)) == len([1 for (s, _) in catalog.all_rules() if s == 'guardduty'])
    assert [t.uriTemplate for t in tmpl] == ['ssv2://rules/{service}', 'ssv2://framework/{framework}',
                                             'ssv2://scan/{account}/{region}/{service}']
    assert [p.name for p in prompts] == ['assess-account', 'ship-exposure-review', 'framework-gap', 'explain-and-fix']
    assert "framework 'CIS'" in pr.messages[0].content.text
    # The prompt tells the agent about explain_finding's format arg, with every IaC value.
    fix_text = fix.messages[0].content.text
    assert "rule 'EncryptionAtRest'" in fix_text and 'format' in fix_text
    assert all(f"'{f}'" in fix_text for f in results.FIX_FORMATS if f != 'cli')
    assert not (tmp_path / '.mcp_cache').exists()
