"""ssv2_mcp org_scan and org_summary (ssv2_mcp/org.py) with fake AWS: many
accounts, AssumeRole failures, the account cap and the organization listing.
The AWS Emulator has one account, so these run on fakes only; the own-account
path is also run live in scripts/e2e (see BUILD notes)."""
import asyncio
import json
import os
import sys
import threading
import time

import botocore.exceptions
import pytest

pytest.importorskip('mcp')

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(REPO, 'tests', 'fixtures', 'ssv2_mcp', 'store', '000000000000')
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from ssv2_mcp import engine, org, store, tools  # noqa: E402
from utils.CrossAccountsValidator import CrossAccountsValidator  # noqa: E402

OWN = '111111111111'
B, C, D = '222222222222', '333333333333', '444444444444'
S3 = json.load(open(os.path.join(FIX, 'us-east-1', 's3.json')))['results']
S3_FAILS = sum(1 for r in S3.values() for v in r.values() if v[0] == -1)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('SSV2_MCP_HOME', str(tmp_path / 'store'))
    monkeypatch.setenv('AWS_DEFAULT_REGION', 'us-east-1')
    monkeypatch.delenv('AWS_REGION', raising=False)
    monkeypatch.delenv('AWS_PROFILE', raising=False)
    return tmp_path / 'store'


def denied(op='AssumeRole'):
    return botocore.exceptions.ClientError(
        {'Error': {'Code': 'AccessDenied', 'Message': 'not authorized to perform sts:AssumeRole'}}, op)


class FakeSTS:
    def __init__(self, world, account, region):
        self.world, self.account, self.region = world, account, region

    def get_caller_identity(self):
        return {'Account': self.account}

    def assume_role(self, **kw):
        self.world.assumed.append({**kw, '_region': self.region})
        acct = kw['RoleArn'].split(':')[4]
        if acct in self.world.deny:
            raise denied()
        return {'Credentials': {'AccessKeyId': 'AK' + acct, 'SecretAccessKey': 's', 'SessionToken': 't' * 800,
                                'Expiration': _Exp(time.time() + self.world.ttl)}}


class _Exp:
    def __init__(self, t):
        self.t = t

    def timestamp(self):
        return self.t


class FakeOrg:
    def __init__(self, world):
        self.world = world

    def get_paginator(self, name):
        assert name == 'list_accounts'
        return self

    def paginate(self):
        if self.world.org_error:
            raise denied('ListAccounts')
        accts = self.world.org_accounts
        return [{'Accounts': accts[:2]}, {'Accounts': accts[2:]}]   # two pages


class FakeSession:
    def __init__(self, world, account):
        self.world, self.account = world, account

    def client(self, name, region_name=None, **kw):
        self.world.calls.append(name)
        if name == 'sts':
            return FakeSTS(self.world, self.account, region_name)
        if name == 'organizations':
            return FakeOrg(self.world)
        raise AssertionError(name)


class World:
    def __init__(self, deny=(), ttl=3600):
        self.deny = set(deny)
        self.ttl = ttl
        self.calls, self.assumed, self.runs, self.markers = [], [], [], []
        self.org_error = False
        self.org_accounts = [{'Id': a, 'State': 'ACTIVE'} for a in (OWN, B, C)] + [
            {'Id': D, 'Status': 'SUSPENDED'}]
        self.lock = threading.Lock()

    def session(self, profile, region):
        return FakeSession(self, OWN)

    def cred_session(self, creds, region):
        return FakeSession(self, creds['aws_access_key_id'][2:])

    def runner(self, service, check, region, session):
        with self.lock:
            self.runs.append((session.account, service, region))
        # Account B has half the buckets, so the counts differ per account.
        res = dict(S3)
        if session.account == B:
            res = dict(list(res.items())[:len(res) // 2])
        return res, []

    def make_marker(self, session, region, used=()):
        name = f'ssv2-mcp-{len(self.markers):012x}'
        self.markers.append((session.account, name, region))
        return name

    def handlers(self):
        return tools.Handlers(engine.Engine(self.session, self.runner, self.make_marker,
                                            cred_session_factory=self.cred_session))


def fails(account):
    return sum(1 for r in store.records(account) for v in r['results'].values()
               for x in v.values() if x[0] == -1)


# --- the --crossAccounts arguments are reused, not copied -------------------------

def test_assume_role_args_match_cross_accounts():
    a = CrossAccountsValidator.assumeRoleArgs(B, {'RoleName': None, 'ExternalId': ''})
    assert a == {'RoleSessionName': 'ServiceScreenerCrossAcct',
                 'RoleArn': f'arn:aws:iam::{B}:role/ServiceScreenerAssumeRole', 'DurationSeconds': 3600}
    a = CrossAccountsValidator.assumeRoleArgs(B, {'RoleName': 'R', 'ExternalId': 'x1'})
    assert a['RoleArn'] == f'arn:aws:iam::{B}:role/R' and a['ExternalId'] == 'x1'
    with pytest.raises(ValueError, match='SessionToken'):
        CrossAccountsValidator.sessionCred({'AccessKeyId': 'a', 'SecretAccessKey': 'b'})


# --- inputs are refused before any AWS call --------------------------------------

@pytest.mark.parametrize('args, msg', [
    ({'services': ['s3']}, 'one of them'),
    ({'services': ['s3'], 'accounts': [B], 'all_org_accounts': True}, 'one of them'),
    ({'services': ['s3'], 'accounts': ['12345']}, 'Invalid account ID'),
    ({'services': ['s3'], 'accounts': [B, '-1']}, 'Invalid account ID'),
    ({'services': ['s3'], 'accounts': []}, 'list of 12-digit'),
    ({'services': ['s3'], 'accounts': [B], 'role_name': '-x'}, 'Invalid role_name'),
    ({'services': ['s3'], 'accounts': [B], 'role_name': 'path/Role'}, 'Invalid role_name'),
    ({'services': ['s3'], 'accounts': [B], 'external_id': 'a b'}, 'Invalid external_id'),
    ({'services': ['s3'], 'accounts': [B], 'include_this_account': 'yes'}, 'true or false'),
    ({'services': ['s3'], 'accounts': [B], 'regions': ['nowhere']}, 'Invalid region'),
    ({'services': ['nope'], 'accounts': [B]}, 'nope'),
    ({'services': ['s3'], 'accounts': [f'{i:012d}' for i in range(1, 22)]}, 'at most 20 per call'),
])
def test_org_scan_refuses_bad_input_before_aws(home, args, msg):
    w = World()
    out = run(w.handlers().call('org_scan', args))
    assert out['status'] == 'error' and msg in out['error'], out
    assert w.calls == [] and w.runs == []


def test_cap_counts_own_account(home):
    w = World()
    accts = [f'{i:012d}' for i in range(500, 520)]          # 20 others + own = 21
    out = run(w.handlers().call('org_scan', {'services': ['s3'], 'accounts': accts}))
    assert out['status'] == 'error' and '21 accounts asked; at most 20' in out['error']
    assert w.assumed == [] and w.runs == []
    out = run(w.handlers().call('org_scan', {'services': ['s3'], 'accounts': accts, 'include_this_account': False}))
    assert 'status' not in out and len(out['accounts']) == 20


# --- many accounts ------------------------------------------------------------------

def test_org_scan_accounts_and_assume_role_failure(home):
    w = World(deny={C})
    h = w.handlers()
    out = run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B, C],
                                  'role_name': 'Scan', 'external_id': 'ext-1'}))
    assert out['own_account'] == OWN and out['complete'] is False
    assert [(a['account'], a['via'], a['complete']) for a in out['accounts']] == [
        (OWN, 'own credentials', True), (B, 'role', True)]
    assert out['assume_role_failed'] == [{'account': C, 'role_arn': f'arn:aws:iam::{C}:role/Scan',
                                          'error': 'AccessDenied',
                                          'message': 'not authorized to perform sts:AssumeRole'}]
    # main.py's AssumeRole arguments, on the regional endpoint of the first region.
    assert w.assumed[0] == {'ExternalId': 'ext-1', 'RoleSessionName': 'ServiceScreenerCrossAcct',
                            'RoleArn': f'arn:aws:iam::{B}:role/Scan', 'DurationSeconds': 3600,
                            '_region': 'us-east-1'}
    # Each account scanned with its own session, into its own store folder.
    assert sorted(w.runs) == [(OWN, 's3', 'us-east-1'), (B, 's3', 'us-east-1')]
    assert fails(OWN) == S3_FAILS and 0 < fails(B) < S3_FAILS and store.records(C) == []
    # One marker per account, made with that account's session.
    assert [m[0] for m in w.markers] == [OWN, B]
    s = out['org_summary']
    assert {a['account']: a['total_findings'] for a in s['accounts']} == {OWN: S3_FAILS, B: fails(B)}
    assert s['total_findings'] == S3_FAILS + fails(B)
    assert all(set(t['accounts']) <= {OWN, B} for t in s['top_risks'])
    # Again: cached results, no new marker in this server start.
    out2 = run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B]}))
    assert [i['state'] for a in out2['accounts'] for i in a['items']] == ['cached', 'cached']
    assert len(w.markers) == 2 and len(w.runs) == 2


def test_per_account_tools_after_org_scan(home):
    w = World()
    h = w.handlers()
    run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B]}))
    summ = run(h.call('summary', {'account_id': B}))
    assert summ['account'] == B and summ['total_findings'] == fails(B)
    # Without account_id: the account of the server's own credentials, as before.
    assert run(h.call('summary', {}))['account'] == OWN
    # A rescan of account B goes through its role again, not the own credentials.
    f = run(h.call('findings', {'account_id': B, 'services': ['s3'], 'regions': ['us-east-1'],
                                'force_rescan': True, 'limit': 1}))
    assert f['account'] == B and f['total_findings'] == fails(B)
    assert w.runs[-1] == (B, 's3', 'us-east-1') and len(w.markers) == 2
    top = run(h.call('top_risks', {'account_id': B}))
    assert top['account'] == B and top['top_risks']


def test_expired_role_keys_are_renewed(home):
    w = World(ttl=60)                           # under REFRESH_MARGIN
    h = w.handlers()
    run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B]}))
    assert len(w.assumed) == 1
    run(h.call('findings', {'account_id': B, 'services': ['s3'], 'regions': ['us-east-1'], 'force_rescan': True}))
    assert len(w.assumed) == 2
    w.deny.add(B)
    out = run(h.call('findings', {'account_id': B, 'services': ['s3'], 'regions': ['us-east-1'], 'force_rescan': True}))
    assert out['status'] == 'error' and 'cannot assume' in out['error'] and 'AccessDenied' in out['error']


def test_all_org_accounts(home):
    w = World()
    out = run(w.handlers().call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'all_org_accounts': True}))
    # Own account with own credentials; SUSPENDED skipped; two pages read.
    assert [a['account'] for a in out['accounts']] == [OWN, B, C]
    assert [x['RoleArn'].split(':')[4] for x in w.assumed] == [B, C]
    out = run(World().handlers().call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'],
                                                   'all_org_accounts': True, 'include_this_account': False}))
    assert [a['account'] for a in out['accounts']] == [B, C]


def test_all_org_accounts_cap_and_errors(home):
    w = World()
    w.org_accounts = [{'Id': f'{i:012d}', 'State': 'ACTIVE'} for i in range(600, 625)]
    out = run(w.handlers().call('org_scan', {'services': ['s3'], 'all_org_accounts': True}))
    assert 'The organization has 26 active accounts; at most 20' in out['error']
    assert w.assumed == []
    w = World()
    w.org_error = True
    out = run(w.handlers().call('org_scan', {'services': ['s3'], 'all_org_accounts': True}))
    assert 'Cannot list the organization accounts (AccessDenied)' in out['error'] and w.assumed == []


def test_org_summary_from_store(home):
    w = World()
    h = w.handlers()
    assert run(h.call('org_summary', {}))['total_findings'] == 0
    run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B]}))
    s = run(h.call('org_summary', {'n': 3}))
    assert [a['account'] for a in s['accounts']] == [OWN, B]        # most findings first
    assert len(s['top_risks']) == 3
    t = s['top_risks'][0]
    assert sum(t['accounts'].values()) == t['resources']
    hi = run(h.call('org_summary', {'accounts': [B, D], 'severity': 'High'}))
    assert [a['account'] for a in hi['accounts']] == [B, D] and 'note' in hi['accounts'][1]
    assert set(hi['by_severity']) <= {'High'}
    assert run(h.call('org_summary', {'accounts': ['x']}))['status'] == 'error'


# --- separate test run: no keys anywhere, no role for an account org_scan did not assume ---

def test_role_keys_never_in_output_or_store(home):
    import stat
    w = World(deny={C})
    h = w.handlers()
    outs = [run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B, C]}))]
    outs += [run(h.call(n, a)) for n, a in [
        ('scan_status', {}), ('org_summary', {}), ('summary', {'account_id': B}),
        ('findings', {'account_id': B, 'services': ['s3'], 'regions': ['us-east-1'], 'force_rescan': True})]]
    texts = [json.dumps(outs)] + [p.read_text() for p in home.rglob('*') if p.is_file()]
    assert not any('AK' + B in t or 't' * 100 in t for t in texts)
    for p in [home, *home.rglob('*')]:
        assert stat.S_IMODE(p.stat().st_mode) == (0o700 if p.is_dir() else 0o600), p


def test_no_role_for_an_account_org_scan_did_not_assume(home):
    w = World(deny={C})
    h = w.handlers()
    run(h.call('org_scan', {'services': ['s3'], 'regions': ['us-east-1'], 'accounts': [B, C]}))
    assert set(h.engine.targets) == {B}
    for acct in (C, D):
        f = run(h.call('findings', {'account_id': acct, 'services': ['s3'], 'regions': ['us-east-1'],
                                    'force_rescan': True}))
        assert f['account'] == OWN and w.runs[-1][0] == OWN      # own credentials, as on main
    assert len(w.assumed) == 2 and store.records(C) == [] and store.records(D) == []
