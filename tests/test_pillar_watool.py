"""--pillar must never write to the Well-Architected Tool.

WAFS and WAFS2027 select WA Tool choices only for best practices that pass.
A --pillar run evaluates fewer checks, so it would send fewer selected choices
and could clear choices that an earlier full run selected. Under --pillar the
frameworks skip the WA Tool: no client, no workload, no answer, no milestone.
Without --pillar the WA Tool calls stay as they were. No real WA Tool: the
boto3 session is a mock."""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

import constants as _C  # noqa: E402
from utils.Config import Config  # noqa: E402
from utils import PillarFilter  # noqa: E402
from frameworks.WAFS.WAFS import WAFS  # noqa: E402
from frameworks.WAFS2027.WAFS2027 import WAFS2027  # noqa: E402

WRITE_CALLS = ('create_workload', 'update_answer', 'create_milestone', 'update_workload',
               'update_lens_review', 'upgrade_lens_review')


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    Config.init()
    fork = tmp_path / 'fork'
    fork.mkdir()
    monkeypatch.setattr(_C, 'FORK_DIR', str(fork))
    (tmp_path / 'api-raw.json').write_text(json.dumps(
        {'iam': {'results': {'GLOBAL': {'User::root': {'rootMfaActive': [1, '']}}}, 'charts': {}}}))
    Config.set('HTML_ACCOUNT_FOLDER_FULLPATH', str(tmp_path))
    Config.set('REGIONS_SELECTED', ['us-east-1'])
    Config.set('stsInfo', {'Account': '111111111111', 'Arn': 'arn:aws:iam::111111111111:user/t'})
    Config.set('cli_services', {'iam': 1})
    Config.set('_SS_PARAMS', {'others': json.dumps({'WA': {'region': 'us-east-1', 'reportName': 'ss-test'}})})
    yield
    Config.init()


def _session():
    wa = MagicMock(name='wellarchitected')
    wa.list_workloads.return_value = {'WorkloadSummaries': []}
    wa.create_workload.return_value = {'WorkloadId': 'wl-1'}
    wa.list_answers.return_value = {'AnswerSummaries': []}
    wa.get_lens_review.return_value = {'LensReview': {'PillarReviewSummaries': []}}
    # Plain dicts, so a paging loop sees no NextToken and stops.
    wa.list_milestones.return_value = {'MilestoneSummaries': []}
    wa.create_milestone.return_value = {'MilestoneNumber': 1}
    wa.get_lens_review_report.return_value = {'LensReviewReport': {}}
    session = MagicMock(name='ssBoto')
    session.client.return_value = wa
    Config.set('ssBoto', session)
    return session, wa


def _run(cls):
    data = {'iam': {'summary': {}}}
    fw = cls(data)
    fw.readFile()
    fw.generateMappingInformation()   # ends with _hookPostItemsLoop (answer writes)
    return fw


def _writes(wa):
    return [c for c in wa.method_calls if c[0] in WRITE_CALLS]


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
def test_pillar_never_touches_wa_tool(cls, capsys):
    session, wa = _session()
    Config.set(PillarFilter.CONFIG_KEY, ['S'])
    fw = _run(cls)
    fw._hookPostBuildContentDetail()  # milestone + review report
    assert fw.WATools is None
    session.client.assert_not_called()
    assert wa.method_calls == []
    out = capsys.readouterr().out
    assert 'WA Tool was not updated because --pillar is set' in out


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
def test_default_run_still_writes_wa_tool(cls):
    session, wa = _session()
    fw = _run(cls)
    assert fw.WATools is not None
    session.client.assert_called_once()
    assert session.client.call_args[0][0] == 'wellarchitected'
    assert any(c[0] == 'create_workload' for c in _writes(wa))


# --services subset: same rule as --pillar. A run over fewer than all services
# selects fewer choices, so it must not write to the WA Tool either.
def _setServices(value):
    params = dict(Config.get('_SS_PARAMS'))
    params['services'] = value
    Config.set('_SS_PARAMS', params)


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
@pytest.mark.parametrize('services', ['iam', 'iam,s3', 's3::SSEWithKMS'])
def test_services_subset_never_touches_wa_tool(cls, services, capsys):
    session, wa = _session()
    _setServices(services)
    fw = _run(cls)
    fw._hookPostBuildContentDetail()
    assert fw.WATools is None
    session.client.assert_not_called()
    assert wa.method_calls == []
    out = capsys.readouterr().out
    assert out.count('WA Tool was not updated because --services is a subset') == 1


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
@pytest.mark.parametrize('full', ['ALL', None])
def test_all_services_still_writes_wa_tool(cls, full):
    from utils.ArguParser import ArguParser
    session, wa = _session()
    _setServices(full or ArguParser.CLI_ARGUMENT_RULES['services']['default'])
    fw = _run(cls)
    assert fw.WATools is not None
    assert any(c[0] == 'create_workload' for c in _writes(wa))


def test_services_subset_helper():
    from utils.ArguParser import ArguParser
    full = ArguParser.CLI_ARGUMENT_RULES['services']['default']
    for value, expected in ((full, False), ('ALL', False), (' all ', False),
                            (full + ',extra', False), (full.upper(), False),
                            (full.rsplit(',', 1)[0], True), ('iam', True),
                            (full.replace('iam', 'iam::rootMfaActive'), True)):
        _setServices(value)
        assert PillarFilter.servicesSubset() is expected, value
    Config.set('_SS_PARAMS', {})
    assert PillarFilter.servicesSubset() is False
