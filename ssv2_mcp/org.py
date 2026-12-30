"""Scans of many accounts of an AWS Organization in one call (org_scan) and
the counts across them (org_summary).

It reuses the --crossAccounts path of main.py: the same role ARN, session
name and duration (utils/CrossAccountsValidator.assumeRoleArgs, default role
ServiceScreenerAssumeRole), and the same credential keys (sessionCred). Each
account then scans like a single-account call: its own results in the store
(~/.ssv2/mcp/<account>/...), so findings, summary, top_risks and diff_scans
take account_id, and one audit marker stack per account per server start.

Read-only AWS calls only: sts:AssumeRole and organizations:ListAccounts. It
never changes the IAM GlobalEndpointTokenVersion as main.py may; AssumeRole
goes to the regional STS endpoint of the first region instead.
An account whose role cannot be assumed is reported in assume_role_failed;
the other accounts still scan.
"""
import asyncio
import re
import time

from . import catalog, results, store, validate
from .engine import ScanRefused, default_region
from .validate import InputError

MAX_ACCOUNTS = 20
# Re-assume when the keys have less than this left (seconds).
REFRESH_MARGIN = 300
# IAM role names and STS external IDs; never a leading '-'.
ROLE_RE = re.compile(r'^[A-Za-z0-9_+=,.@][A-Za-z0-9_+=,.@-]{0,63}\Z')
EXTERNAL_ID_RE = re.compile(r'^[A-Za-z0-9_+=,.@:/][A-Za-z0-9_+=,.@:/-]{1,1223}\Z')


class OrgError(Exception):
    pass


def role_name(value):
    if value is None or value == '':
        from utils.CrossAccountsValidator import CrossAccountsValidator
        return CrossAccountsValidator.DEFAULT_ROLENAME
    if not isinstance(value, str) or not ROLE_RE.match(value):
        raise InputError(f'Invalid role_name: {value!r} (an IAM role name, no path)')
    return value


def external_id(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not EXTERNAL_ID_RE.match(value):
        raise InputError('Invalid external_id (2 to 1224 of A-Z a-z 0-9 _+=,.@:/-)')
    return value


def account_list(values):
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        raise InputError('accounts must be a list of 12-digit account IDs')
    out = [validate.account(v) for v in dict.fromkeys(values)]
    if not out or None in out:
        raise InputError('accounts must be a list of 12-digit account IDs')
    return out


def too_many(n, listed=False):
    where = f'The organization has {n} active accounts' if listed else f'{n} accounts asked'
    return InputError(f'{where}; at most {MAX_ACCOUNTS} per call (your own account counts). '
                      f'Pass accounts=[...] in batches of {MAX_ACCOUNTS} or fewer; '
                      'org_summary adds up the results of every batch.')


def list_accounts(session):
    """Active accounts of the organization (organizations:ListAccounts)."""
    try:
        pages = session.client('organizations').get_paginator('list_accounts').paginate()
        accts = [a for p in pages for a in p.get('Accounts', [])]
    except Exception as e:
        code = ((getattr(e, 'response', None) or {}).get('Error') or {}).get('Code') or type(e).__name__
        raise OrgError(f'Cannot list the organization accounts ({code}): {e}. all_org_accounts needs '
                       'organizations:ListAccounts in the management or a delegated administrator '
                       'account; or pass accounts=[...].')
    # 'State' replaces the older 'Status'; read either.
    return sorted(a['Id'] for a in accts
                  if (a.get('State') or a.get('Status')) == 'ACTIVE' and validate.ACCOUNT_RE.match(a.get('Id', '')))


def assume(session, account, role, ext_id, region):
    """One AssumeRole, with main.py's arguments. Returns a target dict."""
    from utils.CrossAccountsValidator import CrossAccountsValidator as CAV
    args = CAV.assumeRoleArgs(account, {'RoleName': role, 'ExternalId': ext_id})
    resp = session.client('sts', region_name=region).assume_role(**args)
    cred = resp.get('Credentials')
    if not cred:
        raise ValueError('No credentials returned from assume_role')
    exp = cred.get('Expiration')
    expires = exp.timestamp() if hasattr(exp, 'timestamp') else time.time() + CAV.DEFAULT_DURATIONSECONDS
    return {'account': account, 'creds': CAV.sessionCred(cred), 'expires': expires,
            'role_arn': args['RoleArn'], 'role_name': role, 'external_id': ext_id}


def role_arn(account, role):
    from utils.CrossAccountsValidator import CrossAccountsValidator as CAV
    return CAV.ROLEARN_PREFIX.format(accountId=account, roleName=role)


def _assume_error(e):
    err = (getattr(e, 'response', None) or {}).get('Error') or {}
    code = err.get('Code') or type(e).__name__
    return {'error': code, 'message': str(err.get('Message') or e)[:300]}


def live_target(eng, account, profile=None):
    """The org_scan role target of an account, its keys renewed when near expiry;
    None when org_scan has not assumed a role into it in this server."""
    t = eng.targets.get(account) if account else None
    if t is None or t['expires'] - time.time() > REFRESH_MARGIN:
        return t
    region = t.get('region') or 'us-east-1'
    try:
        t = assume(eng._session(t.get('profile'), region), account, t['role_name'], t['external_id'], region)
    except Exception as e:
        err = _assume_error(e)
        raise ScanRefused(f"Scan not started: cannot assume {role_arn(account, t['role_name'])} again "
                          f"({err['error']}): {err['message']}")
    eng.targets[account] = {**eng.targets[account], **t}
    return eng.targets[account]


def org_view(accounts, services=None, regions=None, severity=None, pillar=None, n=10):
    """Per-account counts and the top risks across the accounts, from the store."""
    per, recs_all = [], []
    for acct in accounts:
        recs = store.records(acct)
        if services:
            recs = [r for r in recs if r['service'] in services]
        if regions:
            recs = [r for r in recs if r['region'] in regions or r['region'] == validate.GLOBAL]
        recs_all += recs
        v = results.view_from_records(recs)
        rows = results.filter_rows(v.rows, services, regions, severity, pillar)
        s = results.summary(rows)
        per.append({'account': acct, 'total_findings': s['total_findings'], 'by_severity': s['by_severity'],
                    'by_pillar': s['by_pillar'], 'scanned': len(v.coverage),
                    'last_scanned_at': max((c['scanned_at'] for c in v.coverage if c.get('scanned_at')), default=None),
                    **({} if v.coverage else {'note': 'No results in the store for this account.'})})
    view = results.view_from_records(recs_all)
    rows = results.filter_rows(view.rows, services, regions, severity, pillar)
    top = results.top_risks(view, rows, n)
    for t in top:
        hits = [r['account'] for r in rows if r['service'] == t['service'] and r['rule'] == t['rule']]
        t['accounts'] = {a: hits.count(a) for a in sorted(set(hits))}
    total = results.summary(rows)
    per.sort(key=lambda p: (-p['total_findings'], p['account']))
    return {'accounts': per, 'total_findings': total['total_findings'],
            'by_severity': total['by_severity'], 'by_pillar': total['by_pillar'], 'top_risks': top}


async def org_scan(h, args):
    """org_scan: every input is checked before the first AWS call."""
    eng = h.engine
    svcs = validate.services(args.get('services'), catalog.services())
    if not svcs:
        raise InputError('services is required')
    regs = validate.regions(args.get('regions'))
    asked = account_list(args.get('accounts'))
    every = args.get('all_org_accounts', False)
    if not isinstance(every, bool):
        raise InputError('all_org_accounts must be true or false')
    if (asked is None) == (not every):
        raise InputError('Pass accounts=[...] or all_org_accounts=true (one of them).')
    include_me = args.get('include_this_account', True)
    if not isinstance(include_me, bool):
        raise InputError('include_this_account must be true or false')
    role = role_name(args.get('role_name'))
    ext_id = external_id(args.get('external_id'))
    n = validate.int_range(args.get('n'), 10, 1, 50, 'n')
    sa = h._scan_args(args)
    if asked is not None and len(asked) > MAX_ACCOUNTS:
        raise too_many(len(asked))

    if not regs:
        regs = [await asyncio.to_thread(default_region, sa['profile'])]
    me = await asyncio.to_thread(eng.identity, sa['profile'], regs[0])
    base = eng._session(sa['profile'], regs[0])
    if every:
        try:
            asked = await asyncio.to_thread(list_accounts, base)
        except OrgError as e:
            raise InputError(str(e))
    others = [a for a in asked if a != me]
    # Your own account scans with your own credentials, as main.py's 'default'.
    mine = include_me or (not every and me in asked)
    count = len(others) + (1 if mine else 0)
    if count > MAX_ACCOUNTS:
        raise too_many(count, listed=every)
    if count == 0:
        raise InputError('No account to scan: the list holds only your own account and include_this_account is false.')

    failed, targets = [], {}
    for acct in others:
        try:
            t = await asyncio.to_thread(assume, base, acct, role, ext_id, regs[0])
        except Exception as e:          # reported, never fatal for the other accounts
            failed.append({'account': acct, 'role_arn': role_arn(acct, role), **_assume_error(e)})
            continue
        targets[acct] = {**t, 'profile': sa['profile'], 'region': regs[0]}
    eng.targets.update(targets)

    # Queue every account's scans, then wait once for all of them.
    started = []
    if mine:
        started.append(('own credentials', await eng.start(svcs, regs, sa['profile'], None, sa['max_age'], sa['force'])))
    for acct, t in targets.items():
        started.append(('role', await eng.start(svcs, regs, sa['profile'], None, sa['max_age'], sa['force'], t)))
    tasks = [t for _, (_, _, ts) in started for t in ts]
    if tasks and sa['wait'] > 0:
        await asyncio.wait(tasks, timeout=sa['wait'])
    accounts = []
    for via, (acct, items, _) in started:
        res = eng.collect(acct, items)
        accounts.append({'account': acct, 'via': via, 'complete': res['complete'], 'items': res['items']})
    scanned = [a['account'] for a in accounts]
    out = {'own_account': me, 'role_name': role, 'services': svcs, 'regions': regs,
           'complete': all(a['complete'] for a in accounts) and not failed,
           'accounts': accounts, 'assume_role_failed': failed,
           'org_summary': await asyncio.to_thread(org_view, scanned, svcs, regs, None, None, n)}
    if not all(a['complete'] for a in accounts):
        out['note'] = 'Some scans are still running or failed. Poll scan_status, then call org_summary.'
    return out


async def org_summary(h, args):
    """org_summary: from the store only, no AWS call."""
    asked = account_list(args.get('accounts'))
    svcs = validate.services(args.get('services'), catalog.services())
    regs = validate.regions(args.get('regions'))
    n = validate.int_range(args.get('n'), 10, 1, 50, 'n')
    accts = asked if asked is not None else await asyncio.to_thread(store.accounts)
    out = await asyncio.to_thread(org_view, accts, svcs, regs, args.get('severity'), args.get('pillar'), n)
    if not accts:
        out['note'] = 'No results in the store yet. Call org_scan or scan.'
    return out
