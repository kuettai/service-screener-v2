"""A --services subset run must not clear WA Tool answers a full run set.

WAFS and WAFS2027 write one WA Tool question at a time (update_answer
replaces that question's choices). A run over fewer than all services still
creates/reads the workload, so the WAFS page has its lens titles and the
review PDF is made, but it writes only the questions whose mapped rules were
all scanned. A question with a rule of an unscanned service gets no
update_answer call, so its existing choices stay. A full run writes every
question, as before. No real WA Tool: the boto3 session is a mock, and the
framework map is a small one made for the test."""
import base64
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

import constants as _C  # noqa: E402
from utils.ArguParser import ArguParser  # noqa: E402
from utils.Config import Config  # noqa: E402
from utils import PillarFilter  # noqa: E402
from frameworks.WAFS.WAFS import WAFS  # noqa: E402
from frameworks.WAFS2027.WAFS2027 import WAFS2027  # noqa: E402

FULL = ArguParser.CLI_ARGUMENT_RULES['services']['default']
PDF = b'%PDF-1.4 test'

# Question 1 maps only iam; question 2 maps iam and s3.
MAPS = {
    WAFS: {'SEC01': {'BP01': ['iam.rootMfaActive']},
           'SEC02': {'BP01': ['iam.rootMfaActive'], 'BP02': ['s3.SSEWithKMS']}},
    WAFS2027: {'SEC01 Operate': {'SEC01-BP01 One': ['iam.rootMfaActive']},
               'SEC02 Identity': {'SEC02-BP01 Two': ['iam.rootMfaActive'],
                                  'SEC02-BP02 Three': ['s3.SSEWithKMS']}},
}
ANSWERS = [
    {'QuestionId': 'q-iam', 'QuestionTitle': 'Question one',
     'Choices': [{'ChoiceId': 'c1', 'Title': 'SEC01-BP01 One'}], 'SelectedChoices': []},
    {'QuestionId': 'q-mixed', 'QuestionTitle': 'Question two',
     'Choices': [{'ChoiceId': 'c2', 'Title': 'SEC02-BP01 Two'},
                 {'ChoiceId': 'c3', 'Title': 'SEC02-BP02 Three'}],
     'SelectedChoices': ['c2', 'c3']},
]


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    Config.init()
    fork = tmp_path / 'fork'
    fork.mkdir()
    monkeypatch.setattr(_C, 'FORK_DIR', str(fork))
    # The PDF also goes to <ROOT>/usecases/wa-summarizer/wafr_report: keep it in tmp.
    monkeypatch.setattr(_C, 'ROOT_DIR', str(tmp_path))
    acct = tmp_path / 'acct'
    acct.mkdir()
    (acct / 'api-raw.json').write_text(json.dumps(
        {'iam': {'results': {'GLOBAL': {'User::root': {'rootMfaActive': [1, '']}}}, 'charts': {}}}))
    Config.set('HTML_ACCOUNT_FOLDER_FULLPATH', str(acct))
    Config.set('REGIONS_SELECTED', ['us-east-1'])
    Config.set('stsInfo', {'Account': '111111111111', 'Arn': 'arn:aws:iam::111111111111:user/t'})
    Config.set('cli_services', {'iam': 1})
    yield
    Config.init()


def _session():
    wa = MagicMock(name='wellarchitected')
    wa.list_workloads.return_value = {'WorkloadSummaries': [
        {'WorkloadName': 'ss-test', 'WorkloadId': 'wl-1'}]}
    wa.list_answers.return_value = {'AnswerSummaries': ANSWERS}
    wa.get_lens_review.return_value = {'LensReview': {
        'LensStatus': 'CURRENT', 'PillarReviewSummaries': [{'PillarId': 'security'}]}}
    wa.get_answer.side_effect = lambda **kw: {'Answer': {
        'SelectedChoices': next(a['SelectedChoices'] for a in ANSWERS if a['QuestionId'] == kw['QuestionId']),
        'Notes': ''}}
    wa.list_milestones.return_value = {'MilestoneSummaries': [
        {'MilestoneName': 'm1', 'MilestoneNumber': 1, 'RecordedAt': 1}]}
    wa.get_lens_review_report.return_value = {'LensReviewReport': {
        'Base64String': base64.b64encode(PDF).decode()}}
    session = MagicMock(name='ssBoto')
    session.client.return_value = wa
    Config.set('ssBoto', session)
    return wa


def _run(cls, services):
    params = {'others': json.dumps({'WA': {'region': 'us-east-1', 'reportName': 'ss-test'}})}
    if services is not None:
        params['services'] = services
    Config.set('_SS_PARAMS', params)
    wa = _session()
    fw = cls({'iam': {'summary': {}}})
    fw.readFile()
    fw.map['mapping'] = MAPS[cls]
    fw.generateMappingInformation()
    fw._hookPostBuildContentDetail()
    return fw, wa


def _updated(wa):
    return [c.kwargs['QuestionId'] for c in wa.update_answer.call_args_list]


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
@pytest.mark.parametrize('services', ['iam', 'iam,ec2', 'iam::rootMfaActive^passwordPolicy,s3::BucketVersioning'])
def test_subset_leaves_unscanned_service_question_untouched(cls, services, capsys):
    fw, wa = _run(cls, services)
    # The s3 rule of q-mixed was not scanned: no write, its choices stay.
    assert 'q-mixed' not in _updated(wa)
    assert _updated(wa) == ['q-iam']
    out = capsys.readouterr().out
    line = PillarFilter.WA_TOOL_PARTIAL.format(cls.__name__, 1, 2)
    assert out.count(line) == 1


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
def test_subset_still_has_titles_and_pdf(cls, tmp_path):
    fw, wa = _run(cls, 'iam')
    wa.create_workload.assert_not_called()   # the workload exists: read, not made again
    wa.list_answers.assert_called()
    titles = {c['id']: c['title'] for c in fw.controls}
    if cls is WAFS:
        assert titles['SEC01-BP01'] == 'SEC01-BP01 One'
    else:
        assert titles  # WAFS2027 titles come from its own map
    assert fw.reportFilename and fw.reportFilename.endswith('.pdf')
    pdfs = [tmp_path / 'acct' / fw.reportFilename,
            tmp_path / 'usecases' / 'wa-summarizer' / 'wafr_report' / fw.reportFilename]
    assert all(p.read_bytes() == PDF for p in pdfs)


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
@pytest.mark.parametrize('services', [None, 'ALL', FULL, FULL + ',extra'])
def test_full_run_writes_every_question(cls, services, capsys):
    fw, wa = _run(cls, services)
    assert sorted(_updated(wa)) == ['q-iam', 'q-mixed']
    assert 'question(s) left untouched' not in capsys.readouterr().out


def test_service_scope():
    def scope(value):
        Config.set('_SS_PARAMS', {'services': value})
        return PillarFilter.serviceScope()
    assert scope(FULL) is None
    assert scope('ALL') is None and scope(' all ') is None
    assert scope(FULL.upper()) is None
    assert scope(FULL + ',extra') is None
    assert scope('iam') == {'iam': None}
    assert scope(FULL.replace('iam', 'iam::rootMfaActive')) is not None
    assert scope('s3::A^b,iam') == {'s3': {'a', 'b'}, 'iam': None}
    assert scope('s3,s3::a') == {'s3': None}
    Config.set('_SS_PARAMS', {})
    assert PillarFilter.serviceScope() is None

    s = {'s3': {'ssewithkms'}, 'iam': None}
    assert PillarFilter.mapItemScanned(s, 'iam.anything')
    assert PillarFilter.mapItemScanned(s, 's3.SSEWithKMS')
    assert PillarFilter.mapItemScanned(s, 's3.$length')
    assert not PillarFilter.mapItemScanned(s, 's3.BucketVersioning')
    assert not PillarFilter.mapItemScanned(s, 'ec2.$length')
    assert PillarFilter.mapItemScanned(None, 'ec2.anything')


@pytest.mark.parametrize('cls', [WAFS, WAFS2027])
def test_subset_line_printed_once_when_mapping_runs_twice(cls, capsys):
    # The page builder and OutputGenerator both call generateMappingInformation.
    fw, wa = _run(cls, 'iam')
    fw.generateMappingInformation()
    assert capsys.readouterr().out.count('question(s) left untouched') == 1
    assert 'q-mixed' not in _updated(wa)
