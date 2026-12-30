"""--pillar (utils/PillarFilter.py): parse, filter, counts, framework honesty,
and no change at all without the flag."""
import copy
import json
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

from utils.ArguParser import ArguParser  # noqa: E402
from utils.Config import Config  # noqa: E402
from utils import PillarFilter  # noqa: E402
from utils import ScanRunner, ForkResults, RunOptions  # noqa: E402
from frameworks.Framework import Framework  # noqa: E402
from frameworks.PBMY.PBMY import PBMY  # noqa: E402

# Real s3 rules, one per pillar (services/s3/s3.reporter.json).
S, R, O, C, P = 'ServerSideEncrypted', 'BucketVersioning', 'EventNotification', 'BucketLifecycle', 'TransferAcceleration'
# Real T rows (services/guardduty/guardduty.reporter.json, category T).
GD_T, GD_S = 'Findings', 'S3ProtectionDisabled'


@pytest.fixture(autouse=True)
def _config():
    Config.init()
    yield
    Config.init()


def _pillars(*p):
    Config.set(PillarFilter.CONFIG_KEY, list(p))


def _contexts():
    return {
        's3': {'results': {'us-east-1': {
            'bucket-a': {S: [-1, 'x'], R: [-1, 'x'], O: [1, ''], C: [-1, 'x'], P: [0, ''],
                         'noSuchRule': [-1, 'x']},
            'bucket-b': {R: [-1, 'x']},
        }}, 'charts': {}},
        'guardduty': {'results': {'us-east-1': {
            'det-1': {GD_T: [-1, {'value': {}}], GD_S: [-1, 'x']},
        }}, 'charts': {}},
    }


# ---- parse -------------------------------------------------------------------

@pytest.mark.parametrize('value, want', [
    ('S', ['S']),
    ('s,c', ['S', 'C']),
    ('C,S,S', ['S', 'C']),
    (' p , r ', ['R', 'P']),
    ('S,O,R,C,P', ['S', 'O', 'R', 'C', 'P']),
])
def test_parse_valid(value, want):
    assert PillarFilter.parse(value) == want


@pytest.mark.parametrize('value, text', [
    ('X', 'Unknown pillar(s): X'),
    ('S,Q,Z', 'Unknown pillar(s): Q,Z'),
    ('', 'needs at least one'),
    (',', 'needs at least one'),
    ('T', 'T is not a pillar'),
    ('S,T', 'T is not a pillar'),
])
def test_parse_invalid(value, text):
    with pytest.raises(ValueError, match=text.replace('(', r'\(').replace(')', r'\)')):
        PillarFilter.parse(value)


def _load(monkeypatch, *argv):
    monkeypatch.setattr(sys, 'argv', ['main.py', *argv])
    return ArguParser.Load()


def test_no_flag_leaves_no_key(monkeypatch):
    # _SS_PARAMS (and the Excel params line) stay as they were on main.
    args = _load(monkeypatch, '--regions', 'us-east-1')
    assert 'pillar' not in args
    opts = RunOptions.parseOptions({**args, 'resume': None})
    assert opts['pillars'] is None


def test_flag_is_normalised(monkeypatch):
    args = _load(monkeypatch, '--pillar', 'c,s')
    assert args['pillar'] == 'S,C'
    assert RunOptions.parseOptions(args)['pillars'] == ['S', 'C']


@pytest.mark.parametrize('bad', ['X', 'T', ''])
def test_bad_flag_is_usage_error(monkeypatch, capsys, bad):
    with pytest.raises(SystemExit) as e:
        _load(monkeypatch, '--pillar', bad)
    assert e.value.code == 2
    assert 'Screener: error:' in capsys.readouterr().err


def test_bad_flag_stops_before_any_aws_call(monkeypatch):
    import boto3
    import main

    def _boom(*a, **k):
        raise AssertionError('AWS session made before --pillar was checked')
    monkeypatch.setattr(boto3, 'Session', _boom)
    monkeypatch.setattr(boto3.session, 'Session', _boom)
    monkeypatch.setattr(sys, 'argv', ['main.py', '--pillar', 'Z', '--regions', 'us-east-1'])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert e.value.code == 2


def test_init_config_sets_key_only_with_flag():
    base = {'resume': None, 'debug': False, 'ztestmode': False, 'tags': False, 'crossAccounts': False,
            'workerCounts': 4, 'suppress_file': None, 'sequential': False, 'disable_custom_pages': False,
            'disable_content_enrichment': False}
    RunOptions.initConfig(RunOptions.parseOptions(dict(base)), dict(base))
    assert PillarFilter.active() is None
    opts = RunOptions.parseOptions({**base, 'pillar': 'S'})
    RunOptions.initConfig(opts, {**base, 'pillar': 'S'})
    assert PillarFilter.active() == ['S']


# ---- filter ------------------------------------------------------------------

def test_rule_pillar_reads_reporter_json():
    assert [PillarFilter.rulePillar('s3', r) for r in (S, R, O, C, P)] == ['S', 'R', 'O', 'C', 'P']
    assert PillarFilter.rulePillar('guardduty', GD_T) == 'T'
    assert PillarFilter.rulePillar('s3', 'noSuchRule') is None
    # services/general.reporter.json applies to every service.
    assert PillarFilter.rulePillar('s3', 'DefineTag') == 'O'
    # lambda lives in services/lambda_/.
    assert PillarFilter.rulePillar('lambda', next(iter(json.load(open(
        os.path.join(ROOT, 'services', 'lambda_', 'lambda.reporter.json')))))) is not None


def test_default_is_a_no_op():
    ctx = _contexts()
    before = copy.deepcopy(ctx)
    assert PillarFilter.apply(ctx) is None
    assert ctx == before
    assert PillarFilter.inScope('s3', C) is True
    stat = {'resources': 2, 'rules': 99, 'checksCount': 7}
    assert PillarFilter.adjustStat('s3', dict(stat)) == stat


def test_filter_keeps_chosen_pillars_and_text_rows():
    _pillars('S')
    ctx = _contexts()
    kept = PillarFilter.apply(ctx)
    s3 = ctx['s3']['results']['us-east-1']
    assert s3['bucket-a'] == {S: [-1, 'x']}       # R, O, C, P and the unknown rule dropped
    assert s3['bucket-b'] == {}                   # resource kept, its rows gone
    assert ctx['guardduty']['results']['us-east-1']['det-1'].keys() == {GD_T, GD_S}  # T always kept
    assert kept == 3
    assert Config.get(PillarFilter.ROWS_KEY) == {'s3': 1, 'guardduty': 2}


def test_filter_two_pillars():
    _pillars('R', 'C')
    ctx = _contexts()
    assert PillarFilter.apply(ctx) == 4  # R, C on bucket-a, R on bucket-b, T on det-1
    assert ctx['s3']['results']['us-east-1']['bucket-a'].keys() == {R, C}


def test_unknown_rule_warns_in_debug(capsys):
    _pillars('S')
    Config.set('DEBUG', True)
    PillarFilter.apply(_contexts())
    assert 'noSuchRule' in capsys.readouterr().out


# ---- counts ------------------------------------------------------------------

def _fork(tmp_path, monkeypatch):
    import constants as _C
    monkeypatch.setattr(_C, 'FORK_DIR', str(tmp_path))
    for svc, data in _contexts().items():
        ForkResults.write(svc, data['results'], {'resources': 2, 'rules': 50, 'exceptions': 0, 'timespent': 1}, {})


def test_summary_counts_only_kept_rows(tmp_path, monkeypatch, capsys):
    _fork(tmp_path, monkeypatch)
    _pillars('S')
    contexts, serviceStat, _ = ScanRunner.summarizeScan(0)
    assert Config.get('SCREENER-SUMMARY')['rules'] == 3
    assert serviceStat == {'guardduty': 2, 's3': 2}      # resources unchanged
    out = capsys.readouterr().out
    assert 'No. Rules executed: 100' in out              # every check still ran
    assert '--pillar S (Security): kept 3 rule results' in out
    # __fork/ keeps every row (resume, MCP).
    assert C in ForkResults.load('s3', 'results')['us-east-1']['bucket-a']
    assert PillarFilter.adjustStat('s3', {'rules': 50, 'checksCount': 0}) == {
        'rules': 1, 'checksCount': PillarFilter.ruleCount('s3', ['S'])}


def test_summary_default_unchanged(tmp_path, monkeypatch, capsys):
    _fork(tmp_path, monkeypatch)
    contexts, _, _ = ScanRunner.summarizeScan(0)
    assert Config.get('SCREENER-SUMMARY')['rules'] == 100
    assert contexts['s3']['results'] == _contexts()['s3']['results']
    assert '--pillar' not in capsys.readouterr().out


def test_reporter_counts_only_kept_rows(tmp_path, monkeypatch):
    from services.Reporter import Reporter
    _fork(tmp_path, monkeypatch)
    _pillars('C')
    ctx = _contexts()
    PillarFilter.apply(ctx)
    rep = Reporter('s3')
    rep.process(ctx['s3']['results']).getSummary()
    assert set(rep.cardSummary) == {C}
    assert rep.stats['rules'] == 1
    assert rep.stats['checksCount'] == PillarFilter.ruleCount('s3', ['C'])
    s3 = json.load(open(os.path.join(ROOT, 'services', 's3', 's3.reporter.json')))
    assert rep.stats['checksCount'] == sum(1 for v in s3.values() if v['category'][0] == 'C')


# ---- frameworks ----------------------------------------------------------------

def _fw(mapping, data):
    fw = Framework(data)
    fw.framework = 'TEST'
    fw.map = {'metadata': {}, 'mapping': {'Cat': mapping}}
    fw.generateMappingInformation()
    return {c['section']: c for c in fw.controls}


DATA = {'s3': {'summary': {R: {'shortDesc': 'v', '__affectedResources': {'us-east-1': ['b']}, '__links': []}}}}
MAPPING = {
    'onlyDropped': ['s3.' + C],               # passes today (no failure)
    'mixedPass': ['s3.' + S, 's3.' + C],
    'mixedFail': ['s3.' + R, 's3.' + C],
    'inScope': ['s3.' + S],
}


def test_framework_default_unchanged():
    got = _fw(MAPPING, DATA)
    assert {k: v['status'] for k, v in got.items()} == {
        'onlyDropped': 1, 'mixedPass': 1, 'mixedFail': -1, 'inScope': 1}


def test_framework_never_compliant_on_dropped_checks():
    _pillars('S', 'R')
    got = _fw(MAPPING, DATA)
    assert {k: v['status'] for k, v in got.items()} == {
        'onlyDropped': 0, 'mixedPass': 0, 'mixedFail': -1, 'inScope': 1}
    assert [c['status'] for c in got['onlyDropped']['checks']] == ['notRun']
    assert [c['status'] for c in got['mixedFail']['checks']] == ['fail', 'notRun']


def test_framework_html_names_the_pillar_scope():
    _pillars('S')
    fw = Framework(DATA)
    fw.map = {'metadata': {}, 'mapping': {'Cat': {'x': ['s3.' + C]}}}
    rows = fw.generateMappingInformation()
    assert 'Not in --pillar scope' in rows[0][3]
    assert rows[0][2] == 0
    assert fw.generateGraphInformation()['mcn'] == [1, 0, 0]


def test_wafs2027_dropped_check_is_never_met():
    from frameworks.WAFS2027.WAFS2027 import WAFS2027
    _pillars('S')
    fw = WAFS2027.__new__(WAFS2027)
    fw.data = {}
    packed = [fw.getContent('s3.' + C)]
    assert packed[0]['o'] == 'notRun'
    html, _, comp = fw.formatCheckAndLinks(packed + [{'c': S, 'o': 'pass'}])
    assert comp == 0
    assert 'Not in --pillar scope' in html


def test_pbmy_kpi_left_out_by_pillar():
    _pillars('S')
    fw = PBMY({'iam': {'summary': {}}})
    fw.readFile()
    fw.generateMappingInformation()
    kpi = {k['id']: k for k in fw.kpi()}
    # unusedRole is O: not evaluated, not "0 unused roles".
    assert kpi['unusedRoles']['status'] == 'notEvaluated'
    assert kpi['unusedRoles']['note'] == 'Left out by --pillar.'
    assert kpi['unusedAccessKeys']['status'] == 'evaluated'
    assert 'Only pillars S' in kpi['openHighFindings']['note']


@pytest.mark.parametrize('service', ['s3', 'iam', 'ec2', 'rds', 'lambda'])
def test_rule_count_is_the_service_reporter_slice(service):
    # checksCount counts the service's own reporter.json rules (info.json does the
    # same). services/general.reporter.json (DefineTag, category O) is not a rule
    # of every service, so --pillar O must not add 1 to each service.
    folder = service + '_' if service == 'lambda' else service
    own = json.load(open(os.path.join(ROOT, 'services', folder, service + '.reporter.json')))
    for p in 'SORCP':
        want = sum(1 for k in own if PillarFilter.rulePillar(service, k) == p)
        assert PillarFilter.ruleCount(service, [p]) == want, p
