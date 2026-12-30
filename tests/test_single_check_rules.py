"""Single-rule scans run every check of the service and keep only the rows of
the requested rules (services/Evaluator.py), as --pillar does.

A _check method's name often differs from the rule it writes
(_checkMfaDeleteAndVersioning writes BucketVersioning), several methods can
write one rule, and some build the rule name at run time. Filtering methods by
rule name ran the wrong checks. Also covers the ssv2_mcp store slice
(rows of a deleted resource are dropped) and diff_scans 'removed'.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import constants as _C  # noqa: E402
from services.Evaluator import Evaluator  # noqa: E402
from services.Service import Service  # noqa: E402
from utils.Checkpoint import Checkpoint  # noqa: E402
from utils.Config import Config  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")

ACCOUNT = '000000000000'


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(_C, 'FORK_DIR', str(tmp_path))
    monkeypatch.setattr(Checkpoint, 'CHECKPOINT_DIR', str(tmp_path / 'checkpoint'))
    monkeypatch.setattr(Checkpoint, 'MANIFEST_PATH', str(tmp_path / 'checkpoint' / 'manifest.json'))
    monkeypatch.setattr(Checkpoint, '_cache', {})
    Config.init()
    Config.set('stsInfo', {'Account': ACCOUNT})
    Config.set('scanned_fakesvc', {'resources': 0, 'rules': 0, 'exceptions': 0})
    Config.set('scanned_s3', {'resources': 0, 'rules': 0, 'exceptions': 0})
    yield
    Config.init()


# --- a fake service: method names that differ from their rules --------------

class FakeDriver(Evaluator):
    def __init__(self, name):
        super().__init__()
        self._resourceName = name

    def _checkAlpha(self):                 # writes its own name, r1 only
        if self._resourceName == 'r1':
            self.results['Alpha'] = [-1, 'from _checkAlpha']

    def _checkAlphaExtra(self):            # a second writer of Alpha, r2 only
        if self._resourceName == 'r2':
            self.results['Alpha'] = [-1, 'from _checkAlphaExtra']

    def _checkSomething(self):             # name differs from the rule
        self.results['Beta'] = [1, 'ok']

    def _checkDynamic(self):               # rule name built at run time
        self.results['Dyn_' + 'x'] = [-1, 'dynamic']


class Fakesvc(Service):
    def advise(self):
        out = {}
        for name in ('r1', 'r2'):
            d = FakeDriver(name)
            d.run(self.__class__)
            out[name] = d.getInfo()
        return out


def runDriver(name, rules=None):
    if rules is not None:
        Config.set('Fakesvc::rules', [r.lower() for r in rules])
    d = FakeDriver(name)
    d.run(Fakesvc)
    return d.results


def test_full_run_without_rules_keeps_every_row():
    assert runDriver('r1') == {'Alpha': [-1, 'from _checkAlpha'], 'Beta': [1, 'ok'], 'Dyn_x': [-1, 'dynamic']}


def test_rule_written_by_differently_named_method():
    assert runDriver('r1', ['Beta']) == {'Beta': [1, 'ok']}


def test_multi_writer_rule_keeps_every_writer():
    assert runDriver('r1', ['Alpha']) == {'Alpha': [-1, 'from _checkAlpha']}
    assert runDriver('r2', ['Alpha']) == {'Alpha': [-1, 'from _checkAlphaExtra']}


def test_run_time_named_rule():
    assert runDriver('r1', ['dyn_x']) == {'Dyn_x': [-1, 'dynamic']}


def test_several_rules_and_rule_count():
    assert set(runDriver('r1', ['Beta', 'Dyn_x'])) == {'Beta', 'Dyn_x'}
    assert Config.get('scanned_fakesvc')['rules'] == 2


# --- the real S3 driver: BucketVersioning comes from _checkMfaDeleteAndVersioning

def test_s3_bucket_versioning_single_rule():
    from services.s3.S3 import S3
    from services.s3.drivers.S3Bucket import S3Bucket
    Config.set('S3::rules', ['bucketversioning'])
    d = S3Bucket('b1', MagicMock())
    # Only the method under test talks to the (fake) API; the rest do nothing.
    for m in dir(d):
        if m.startswith('_check') and m != '_checkMfaDeleteAndVersioning':
            setattr(d, m, lambda: None)
    d.getBucketVersioning = lambda: {'Status': 'Enabled'}
    d.run(S3)
    assert d.results == {'BucketVersioning': [1, 'On']}


# --- CheckRunner (run_check.py, ssv2_mcp) -------------------------------------

@pytest.fixture
def fakeRunner(monkeypatch):
    import Screener as screenerModule
    from utils import PillarFilter
    from utils.CheckRunner import CheckRunner
    monkeypatch.setattr(screenerModule.Screener, 'getServiceModuleDynamically', staticmethod(lambda s: Fakesvc))
    monkeypatch.setattr(screenerModule, 'Cloudwatch', lambda region: MagicMock())
    monkeypatch.setattr(PillarFilter, '_reporterConfig',
                        lambda s: {'Alpha': {}, 'Beta': {}, 'Dyn_x': {}} if s == 'fakesvc' else {})
    session = MagicMock()
    session.client.return_value.get_caller_identity.return_value = {'Account': ACCOUNT}

    def run(check):
        return CheckRunner.run('fakesvc', check, region='us-east-1', session=session).results
    return run


def test_check_runner_rule_with_two_writers(fakeRunner):
    # 'Alpha' is also a method name; it must still run every writer.
    assert fakeRunner('Alpha') == {'r1': {'Alpha': [-1, 'from _checkAlpha']},
                                   'r2': {'Alpha': [-1, 'from _checkAlphaExtra']}}


def test_check_runner_rule_named_unlike_its_method(fakeRunner):
    assert fakeRunner('Beta') == {'r1': {'Beta': [1, 'ok']}, 'r2': {'Beta': [1, 'ok']}}
    assert fakeRunner('Dyn_x') == {'r1': {'Dyn_x': [-1, 'dynamic']}, 'r2': {'Dyn_x': [-1, 'dynamic']}}


def test_check_runner_method_name_still_runs_that_method(fakeRunner):
    # 'Something' is a method, not a rule: only _checkSomething runs, all its keys kept.
    assert fakeRunner('Something') == {'r1': {'Beta': [1, 'ok']}, 'r2': {'Beta': [1, 'ok']}}
    assert fakeRunner('AlphaExtra') == {'r1': {}, 'r2': {'Alpha': [-1, 'from _checkAlphaExtra']}}


# --- ssv2_mcp store slice and diff_scans --------------------------------------

@pytest.fixture
def mcpHome(tmp_path, monkeypatch):
    monkeypatch.setenv('SSV2_MCP_HOME', str(tmp_path / 'store'))
    from ssv2_mcp import results, store
    return store, results


def test_store_drops_rows_of_deleted_resource(mcpHome):
    store, _ = mcpHome
    store.put(ACCOUNT, 'us-east-1', 's3', {
        'Bucket::a': {'BucketVersioning': [-1, 'Off'], 'BucketLogging': [-1, 'Off']},
        'Bucket::b': {'BucketVersioning': [-1, 'Off'], 'BucketLogging': [-1, 'Off']},
        'Bucket::c': {'BucketVersioning': [-1, 'Off']},
    }, now=1000)
    # b and c were deleted; the single-check scan returns only a.
    rec = store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {'BucketVersioning': [1, 'On']}},
                    check='BucketVersioning', now=2000)
    assert rec['results'] == {'Bucket::a': {'BucketVersioning': [1, 'On'], 'BucketLogging': [-1, 'Off']},
                              'Bucket::b': {'BucketLogging': [-1, 'Off']}}   # rule not run: stays
    assert rec['resources'] == 2


def test_store_method_name_check_clears_every_rule_it_wrote(mcpHome):
    store, _ = mcpHome
    store.put(ACCOUNT, 'us-east-1', 's3', {
        'Bucket::a': {'BucketVersioning': [-1, 'Off'], 'MFADelete': [-1, 'Off']},
        'Bucket::b': {'BucketVersioning': [-1, 'Off'], 'MFADelete': [-1, 'Off'], 'BucketLogging': [1, 'On']},
    }, now=1000)
    rec = store.put(ACCOUNT, 'us-east-1', 's3',
                    {'Bucket::a': {'BucketVersioning': [1, 'On'], 'MFADelete': [-1, 'Off']}},
                    check='MfaDeleteAndVersioning', now=2000)
    assert rec['results']['Bucket::b'] == {'BucketLogging': [1, 'On']}
    # Next time no bucket is left: the keys it wrote last time are still cleared.
    rec = store.put(ACCOUNT, 'us-east-1', 's3', {}, check='MfaDeleteAndVersioning', now=3000)
    assert rec['results'] == {'Bucket::b': {'BucketLogging': [1, 'On']}}


def test_diff_reports_deleted_resource_as_removed(mcpHome):
    store, results = mcpHome
    store.put(ACCOUNT, 'us-east-1', 's3', {
        'Bucket::a': {'BucketVersioning': [-1, 'Off'], 'BucketLogging': [-1, 'Off']},
        'Bucket::gone': {'BucketVersioning': [-1, 'Off']},
    }, now=1000)
    store.put(ACCOUNT, 'us-east-1', 's3', {
        'Bucket::a': {'BucketVersioning': [-1, 'Off'], 'BucketLogging': [1, 'On']},
    }, now=2000)
    a = results.view_from_records(store.previous_records(ACCOUNT), 'previous')
    b = results.view_from_records(store.records(ACCOUNT), 'store')
    d = results.diff(a, b)
    assert d['counts'] == {'new': 0, 'fixed': 1, 'removed': 1, 'unchanged': 1,
                           'not_compared_a': 0, 'not_compared_b': 0}
    assert [(r['resource'], r['rule']) for r in d['fixed']] == [('Bucket::a', 'BucketLogging')]
    assert [(r['resource'], r['rule']) for r in d['removed']] == [('Bucket::gone', 'BucketVersioning')]


def test_diff_removed_after_single_check_scan(mcpHome):
    # Bucket b is deleted; only a single-check scan has run since. Its
    # BucketVersioning finding is removed, not fixed; its other row stays.
    store, results = mcpHome
    full = {'Bucket::a': {'BucketVersioning': [-1, 'Off']},
            'Bucket::b': {'BucketVersioning': [-1, 'Off'], 'BucketLogging': [-1, 'Off']}}
    store.put(ACCOUNT, 'us-east-1', 's3', full, now=1000)
    store.put(ACCOUNT, 'us-east-1', 's3', full, now=1500)
    rec = store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {}}, check='BucketVersioning', now=2000)
    assert rec['results']['Bucket::b'] == {'BucketLogging': [-1, 'Off']}
    a = results.view_from_records(store.previous_records(ACCOUNT), 'previous')
    b = results.view_from_records(store.records(ACCOUNT), 'store')
    d = results.diff(a, b)
    assert [(r['resource'], r['rule']) for r in d['fixed']] == [('Bucket::a', 'BucketVersioning')]
    assert [(r['resource'], r['rule']) for r in d['removed']] == [('Bucket::b', 'BucketVersioning')]
    # b comes back: no longer gone.
    rec = store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {}, 'Bucket::b': {}},
                    check='BucketVersioning', now=3000)
    assert rec['gone'] == []


@pytest.mark.parametrize('check', [None, 'BucketVersioning'])
def test_diff_fixed_when_resource_has_no_row_left(mcpHome, check):
    # The bucket's only finding is fixed: the scan still returns it, with no
    # rows. It is fixed, not removed (full scan and single-check scan).
    store, results = mcpHome
    store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {'BucketVersioning': [-1, 'Off']}}, now=1000)
    store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {'BucketVersioning': [-1, 'Off']}}, now=1500)
    store.put(ACCOUNT, 'us-east-1', 's3', {'Bucket::a': {}}, check=check, now=2000)
    a = results.view_from_records(store.previous_records(ACCOUNT), 'previous')
    b = results.view_from_records(store.records(ACCOUNT), 'store')
    d = results.diff(a, b)
    assert (d['counts']['fixed'], d['counts']['removed']) == (1, 0)


# --- main.py --services <svc>::<rule> names -----------------------------------

def _loadArgs(monkeypatch, services):
    from utils.ArguParser import ArguParser
    monkeypatch.setattr(sys, 'argv', ['main.py', '--regions', 'us-east-1', '--services', services])
    return ArguParser.Load()


@pytest.mark.parametrize('services', ['s3::BucketVersioning', 's3::bucketversioning',
                                      's3::BucketVersioning^BucketLogging,iam', 's3::DefineTag',
                                      's3,kms', 'lambda::lambdaURLInUsed'])
def test_cli_known_rules_are_accepted(monkeypatch, services):
    assert _loadArgs(monkeypatch, services)['services'] == services


@pytest.mark.parametrize('services, named', [
    ('s3::NoSuchRule', 's3::NoSuchRule'),
    ('s3::BucketVersioning^Typo,iam::Nope', 's3::Typo, iam::Nope'),
    ('s3::MfaDeleteAndVersioning', 's3::MfaDeleteAndVersioning'),   # a method, not a rule
])
def test_cli_unknown_rule_is_usage_error(monkeypatch, capsys, services, named):
    # It used to scan and write an empty report with no hint.
    with pytest.raises(SystemExit) as e:
        _loadArgs(monkeypatch, services)
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert 'Unknown rule(s): ' + named in err
