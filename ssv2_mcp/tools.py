"""Tool definitions and handlers.

New tools: scan, triage_scan, scan_status, findings, summary, top_risks,
explain_finding, framework_status, ship_kpis, remediation_plan, load_report,
diff_scans, and for many accounts org_scan and org_summary (org.py). The 14 stage-1 names still work for one release as deprecated
aliases (ALIASES), with their old inputs and output shapes.
"""
import asyncio
import json

from mcp.types import Tool, ToolAnnotations

from . import catalog, engine as engine_mod, org, reports, results, store, validate
from .validate import InputError

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                       openWorldHint=False)
# May scan AWS (read APIs) and, on the first scan of an account, create the
# audit marker stack. So not read-only, but never destructive.
MAY_SCAN = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                           openWorldHint=True)

FOUNDATION = 'foundation'           # utils/scan_groups.json
MAX_LIMIT = 500
DEPRECATED = '[Deprecated: use {new}. This name is removed in the next release.] '

PILLAR_DESCRIPTIONS = {
    'Security': 'Identity, access, data protection, network security, incident response',
    'Reliability': 'High availability, fault tolerance, backup, disaster recovery',
    'Operational Excellence': 'Monitoring, alerting, automation, runbooks, change management',
    'Performance Efficiency': 'Right-sizing, caching, modern architectures, scaling',
    'Cost Optimization': 'Waste elimination, reserved capacity, right-sizing, governance',
}

# --- schema parts -------------------------------------------------------

_STR_LIST = {'type': 'array', 'items': {'type': 'string'}}
P_ACCOUNT = {'account_id': {'type': 'string', 'description': '12-digit AWS account ID. Default: the only account in the store, or the current credentials.'}}
P_SOURCE = {'source': {'type': 'string', 'description': "Where results come from: 'store' (default, on-demand scans), 'previous' (the scan before the last of each service) or a report_id from load_report."}}
P_FILTER = {
    'services': {**_STR_LIST, 'description': "Services, e.g. ['s3','iam']. With source 'store', missing or stale ones are scanned first."},
    'regions': {**_STR_LIST, 'description': "Regions, e.g. ['us-east-1']. Default: the current AWS region. iam and cloudfront are global."},
    'severity': {'type': 'string', 'enum': ['High', 'Medium', 'Low', 'Informational']},
    'pillar': {'type': 'string', 'enum': ['Security', 'Reliability', 'Operational Excellence',
                                          'Performance Efficiency', 'Cost Optimization', 'Text']},
}
# triage_scan's pillars: the same enum minus 'Text'. Its schema and its handler check both use this.
TRIAGE_PILLARS = [p for p in P_FILTER['pillar']['enum'] if p != 'Text']
P_SCAN = {
    'profile': {'type': 'string', 'description': 'AWS profile name (optional). Default: the server\'s own AWS setup.'},
    'max_age_minutes': {'type': 'integer', 'minimum': 0, 'maximum': 43200, 'default': 60,
                        'description': 'Reuse stored results younger than this. Default 60.'},
    'force_rescan': {'type': 'boolean', 'default': False, 'description': 'Scan again even when fresh results exist.'},
    'scan_missing': {'type': 'boolean', 'default': True, 'description': 'Scan requested services that have no fresh results. Default true.'},
    'wait_seconds': {'type': 'integer', 'minimum': 0, 'maximum': 300, 'default': 50,
                     'description': 'How long to wait for scans before answering with what is ready. Scans go on in the background.'},
}
P_PAGE = {
    'limit': {'type': 'integer', 'minimum': 0, 'maximum': MAX_LIMIT, 'default': 50},
    'offset': {'type': 'integer', 'minimum': 0, 'default': 0},
}
# Fix format of remediation_plan and explain_finding. Schema enum and handler check share it.
P_FORMAT = {'format': {'type': 'string', 'enum': list(results.FIX_FORMATS), 'default': 'cli',
                       'description': ("Fix format: 'cli' (default, the CLI commands), 'terraform', 'cdk-python', "
                                       "'cdk-typescript' or 'all'. Snippets are text to review; a rule with none says so.")}}


def _humanize(seconds):
    """Stage-1 get_scan_status cache_age_human."""
    for size, unit in ((86400, 'd'), (3600, 'h'), (60, 'm')):
        if seconds >= size:
            return f'{int(seconds / size)}{unit} ago'
    return f'{int(seconds)}s ago'


def _schema(*parts, required=None, **extra):
    props = {}
    for p in parts:
        props.update(p)
    props.update(extra)
    s = {'type': 'object', 'properties': props, 'additionalProperties': False}
    if required:
        s['required'] = required
    return s


TOOLS = [
    Tool(name='scan', annotations=MAY_SCAN,
         description=('Scan services now, one at a time, and store the results (seconds per service, not a full '
                      'report). Results add up across calls. Fresh results are reused unless force_rescan. '
                      'Read APIs only; the first scan of an account per server start also creates one empty '
                      "'ssv2-mcp-' CloudFormation stack as an audit trail."),
         inputSchema=_schema({'services': {**_STR_LIST, 'minItems': 1, 'maxItems': 60}},
                             {'regions': P_FILTER['regions']}, P_SCAN,
                             {'check': {'type': 'string', 'description': 'One check (reporter key or driver method name); needs exactly one service.'}},
                             required=['services'])),
    Tool(name='triage_scan', annotations=MAY_SCAN,
         description=("Quick first look: scan the 'foundation' group (iam, accessanalyzer, cloudtrail, config, "
                      'guardduty, securityhub, inspector, kms, secretsmanager, acm, wafv2) in one region and '
                      'return the top risks. Optional pillar narrows the summary and top risks to one pillar.'),
         inputSchema=_schema({'region': {'type': 'string'}}, P_SCAN,
                             {'n': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 10}},
                             {'pillar': {**P_FILTER['pillar'], 'enum': TRIAGE_PILLARS,
                                         'description': 'Only this pillar.'}})),
    Tool(name='scan_status', annotations=READ,
         description='Running and queued scans, recent scan results, what the store covers and its age, the marker stacks made, and loaded reports.',
         inputSchema=_schema(P_ACCOUNT)),
    Tool(name='findings', annotations=MAY_SCAN,
         description='Failed checks, filtered and paged. Each row has service, region, resource, rule, severity, pillar, value and scan time.',
         inputSchema=_schema(P_ACCOUNT, P_SOURCE, P_FILTER, P_SCAN, P_PAGE,
                             {'rule': {'type': 'string', 'description': 'Only this rule.'}})),
    Tool(name='summary', annotations=MAY_SCAN,
         description='Finding counts by service, pillar and severity, with coverage (what was scanned and when).',
         inputSchema=_schema(P_ACCOUNT, P_SOURCE, P_FILTER, P_SCAN)),
    Tool(name='top_risks', annotations=MAY_SCAN,
         description='The top rules to fix, by severity then affected resources, with sample resources, an example remediation command and docs link.',
         inputSchema=_schema(P_ACCOUNT, P_SOURCE, P_FILTER, P_SCAN,
                             {'n': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 10},
                              'by': {'type': 'string', 'enum': ['severity', 'pillar', 'resources'], 'default': 'severity'}})),
    Tool(name='explain_finding', annotations=READ,
         description='Explain one rule: what it checks, why it matters, downtime and cost of the fix, remediation, references, framework controls, and its current findings.',
         inputSchema=_schema(P_ACCOUNT, P_SOURCE,
                             {'rule': {'type': 'string'}, 'service': {'type': 'string'},
                              'resource': {'type': 'string', 'description': 'Resource ID or name, to resolve the remediation command for it.'}},
                             P_FORMAT, required=['rule'])),
    Tool(name='framework_status', annotations=MAY_SCAN,
         description=('Compliance framework status (CIS, NIST, RMiT, PBMY, ...) from the scanned services: control '
                      'counts and each control with its checks. WAFS and WAFS2027 need a full report (load_report).'),
         inputSchema=_schema(P_ACCOUNT, P_SOURCE, {'services': P_FILTER['services'], 'regions': P_FILTER['regions']},
                             P_SCAN, P_PAGE,
                             {'framework': {'type': 'string'},
                              'control': {'type': 'string', 'description': 'One control id, e.g. CloudTrail.1'},
                              'status': {'type': 'string', 'enum': ['all', 'fail', 'pass', 'manual'], 'default': 'all'}},
                             required=['framework'])),
    Tool(name='ship_kpis', annotations=MAY_SCAN,
         description='SHIP (Security Health Improvement Program) KPI block from the PBMY framework: open high findings, failed high controls, unused keys, roles and passwords.',
         inputSchema=_schema(P_ACCOUNT, P_SOURCE, {'services': P_FILTER['services'], 'regions': P_FILTER['regions']}, P_SCAN)),
    Tool(name='remediation_plan', annotations=MAY_SCAN,
         description='An ordered fix plan as markdown and steps: highest severity first, then fixes with no downtime, no extra cost and no full test. Text only; it never runs a command.',
         inputSchema=_schema(P_ACCOUNT, P_SOURCE, P_FILTER, P_SCAN,
                             {'min_severity': {'type': 'string', 'enum': ['High', 'Medium', 'Low', 'Informational'], 'default': 'Medium'},
                              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 20}},
                             P_FORMAT)),
    Tool(name='load_report', annotations=READ,
         description='Load a full Service Screener report from local disk: an api-full.json, a report folder or an output.zip. Returns a report_id to pass as source. No AWS call.',
         inputSchema=_schema({'path': {'type': 'string', 'description': "Default: this clone's adminlte/aws/<account>/api-full.json"}})),
    Tool(name='diff_scans', annotations=READ,
         description=("New, fixed, removed (resource gone) and unchanged findings between two sources ('store', 'previous' or report ids), only where both scanned the same service and region. "
                      'since (e.g. 7d) compares b with the dated snapshot of each service at or before that time, in place of a.'),
         inputSchema=_schema(P_ACCOUNT, {'a': {'type': 'string', 'default': 'previous'}, 'b': {'type': 'string', 'default': 'store'},
                                         'limit': {'type': 'integer', 'minimum': 0, 'maximum': MAX_LIMIT, 'default': 50},
                                         'since': {'type': 'string', 'maxLength': 40,
                                                   'description': "Drift window: 30m, 24h, 7d, 2w, or an ISO date/time (UTC if no zone). Uses the newest snapshot at or before it as a."}})),
]

# --- deprecated aliases: the stage-1 tools, same inputs ------------------

_OLD_PILLAR = {'severity': {'type': 'string', 'description': 'Filter: High, Medium, Low (default: all)'},
               'limit': {'type': 'integer', 'default': 30}}
ALIAS_TOOLS = [
    Tool(name='list_rules', annotations=READ, description=DEPRECATED.format(new='resource ssv2://rules/{service}') + 'List checks; filter by service, pillar, criticality.',
         inputSchema={'type': 'object', 'properties': {'service': {'type': 'string'}, 'pillar': {'type': 'string'}, 'criticality': {'type': 'string'}}}),
    Tool(name='get_rule_detail', annotations=READ, description=DEPRECATED.format(new='explain_finding') + 'One rule in detail.',
         inputSchema={'type': 'object', 'properties': {'rule_id': {'type': 'string'}}, 'required': ['rule_id']}),
    Tool(name='list_supported_services', annotations=READ, description=DEPRECATED.format(new='resource ssv2://services') + 'Services it can scan.',
         inputSchema={'type': 'object', 'properties': {}}),
    Tool(name='list_supported_frameworks', annotations=READ, description=DEPRECATED.format(new='resource ssv2://frameworks') + 'Compliance frameworks.',
         inputSchema={'type': 'object', 'properties': {}}),
    Tool(name='run_scan', annotations=MAY_SCAN, description=DEPRECATED.format(new='scan') + 'Starts scans of the services (default: all) in the background; poll get_scan_status.',
         inputSchema={'type': 'object', 'properties': {'regions': _STR_LIST, 'services': _STR_LIST, 'frameworks': _STR_LIST, 'profile': {'type': 'string'}}}),
    Tool(name='get_scan_status', annotations=READ, description=DEPRECATED.format(new='scan_status') + 'Scan progress and cached results.',
         inputSchema={'type': 'object', 'properties': {'account_id': {'type': 'string'}}}),
    Tool(name='get_findings', annotations=READ, description=DEPRECATED.format(new='findings') + "Failed checks. Only status 'Fail' is supported.",
         inputSchema={'type': 'object', 'properties': {'account_id': {'type': 'string'}, 'service': {'type': 'string'}, 'severity': {'type': 'string'},
                                                       'pillar': {'type': 'string'}, 'status': {'type': 'string'}, 'limit': {'type': 'integer', 'default': 50}}}),
    Tool(name='get_summary', annotations=READ, description=DEPRECATED.format(new='summary') + 'Counts by service, pillar, severity.',
         inputSchema={'type': 'object', 'properties': {'account_id': {'type': 'string'}}}),
    Tool(name='get_wa_score', annotations=MAY_SCAN, description=DEPRECATED.format(new='summary') + 'Counts per pillar. With an empty store and auto_scan, scans the foundation group first.',
         inputSchema={'type': 'object', 'properties': {'auto_scan': {'type': 'boolean', 'default': True}, 'regions': _STR_LIST}}),
] + [
    Tool(name=n, annotations=MAY_SCAN, description=DEPRECATED.format(new=f"findings with pillar '{p}'") + f'{p} findings.',
         inputSchema={'type': 'object', 'properties': _OLD_PILLAR})
    for n, p in (('get_security_risks', 'Security'), ('get_reliability_risks', 'Reliability'),
                 ('get_operational_gaps', 'Operational Excellence'),
                 ('get_performance_opportunities', 'Performance Efficiency'),
                 ('get_cost_waste', 'Cost Optimization'))
]
ALIAS_OF = {'list_rules': 'ssv2://rules/{service}', 'get_rule_detail': 'explain_finding',
            'list_supported_services': 'ssv2://services', 'list_supported_frameworks': 'ssv2://frameworks',
            'run_scan': 'scan', 'get_scan_status': 'scan_status', 'get_findings': 'findings',
            'get_summary': 'summary', 'get_wa_score': 'summary', 'get_security_risks': 'findings',
            'get_reliability_risks': 'findings', 'get_operational_gaps': 'findings',
            'get_performance_opportunities': 'findings', 'get_cost_waste': 'findings'}
ORG_TOOLS = [
    Tool(name='org_scan', annotations=MAY_SCAN,
         description=('Scan the same services in many accounts of an AWS Organization: an account list or every '
                      f'active account (organizations:ListAccounts), at most {org.MAX_ACCOUNTS} per call. Assumes '
                      "role_name in each account as --crossAccounts does (sts:AssumeRole); your own account uses "
                      'your own credentials. Each account gets its own results (pass account_id to findings, '
                      "summary, top_risks, diff_scans) and, on its first scan per server start, one empty 'ssv2-mcp-' "
                      'CloudFormation stack as an audit trail. Accounts whose role cannot be assumed are listed in '
                      'assume_role_failed; the rest still scan. Returns the org_summary of the scanned accounts.'),
         inputSchema=_schema({'services': {**_STR_LIST, 'minItems': 1, 'maxItems': 60}},
                             {'regions': P_FILTER['regions']},
                             {'accounts': {**_STR_LIST, 'minItems': 1, 'maxItems': org.MAX_ACCOUNTS,
                                           'description': '12-digit account IDs. Or all_org_accounts.'},
                              'all_org_accounts': {'type': 'boolean', 'default': False,
                                                   'description': 'Every active account of the organization (management or delegated administrator account).'},
                              'role_name': {'type': 'string', 'description': 'Role to assume in each account. Default ServiceScreenerAssumeRole (usecases/crossAccounts/crossAccountRoleCF.yml).'},
                              'external_id': {'type': 'string', 'description': 'sts:AssumeRole ExternalId, if the role needs one.'},
                              'include_this_account': {'type': 'boolean', 'default': True,
                                                       'description': 'Also scan the account of your own credentials. Default true.'},
                              'n': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 10}},
                             P_SCAN, required=['services'])),
    Tool(name='org_summary', annotations=READ,
         description='Finding counts per account and the top risks across accounts (with how many findings each account has), from the store. No AWS call.',
         inputSchema=_schema({'accounts': {**_STR_LIST, 'description': 'Default: every account in the store.'}},
                             {k: P_FILTER[k] for k in ('services', 'regions', 'severity', 'pillar')},
                             {'n': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 10}})),
]
ALL_TOOLS = TOOLS + ORG_TOOLS + ALIAS_TOOLS


class Handlers:
    def __init__(self, eng=None):
        self.engine = eng or engine_mod.Engine()

    # --- shared helpers ---------------------------------------------------

    def _scan_args(self, args):
        return {
            'profile': validate.profile(args.get('profile')),
            'max_age': 60 * validate.int_range(args.get('max_age_minutes'), 60, 0, 43200, 'max_age_minutes'),
            'force': bool(args.get('force_rescan', False)),
            'wait': float(validate.int_range(args.get('wait_seconds'), 50, 0, 300, 'wait_seconds')),
        }

    def _account(self, args):
        acct = validate.account(args.get('account_id'))
        if acct:
            return acct
        accts = store.accounts()
        if len(accts) == 1:
            return accts[0]
        known = self.engine.known_account()
        if known:
            return known
        if accts:
            raise InputError(f'The store has results for several accounts: {accts}. Pass account_id.')
        return None

    async def _view(self, args, may_scan=True):
        """(view, scans, filters) for a read tool, scanning first when asked."""
        source = args.get('source') or 'store'
        if not isinstance(source, str):
            raise InputError('source must be a string')
        svcs = validate.services(args.get('services'), catalog.services())
        regs = validate.regions(args.get('regions'))
        scans = None
        account = None
        if source == 'store' and may_scan and svcs and args.get('scan_missing', True):
            sa = self._scan_args(args)
            # An account org_scan assumed a role into scans with that role again.
            target = await asyncio.to_thread(org.live_target, self.engine, validate.account(args.get('account_id')))
            scans = await self.engine.ensure(svcs, regs, sa['profile'], None, sa['max_age'],
                                             sa['force'], sa['wait'], target)
            account = scans['account']
        if source in ('store', 'previous'):
            account = account or validate.account(args.get('account_id')) or await asyncio.to_thread(self._account, args)
            if account is None:
                view = results.View(source)
            else:
                recs = await asyncio.to_thread(store.records if source == 'store' else store.previous_records, account)
                view = await asyncio.to_thread(results.view_from_records, recs, source)
                view.account = account
        else:
            try:
                view = reports.get(source)
            except reports.ReportError as e:
                raise InputError(str(e))
        return view, scans, {'services': svcs, 'regions': regs}

    def _envelope(self, view, scans, flt):
        cov = view.coverage
        if flt.get('services'):
            cov = [c for c in cov if c['service'] in flt['services']]
        if flt.get('regions'):
            cov = [c for c in cov if c['region'] in flt['regions'] or c['region'] == 'GLOBAL']
        have = {c['service'] for c in cov}
        out = {'source': view.source, 'account': view.account,
               'coverage': {'scanned': cov,
                            'not_scanned': [s for s in (flt.get('services') or []) if s not in have]}}
        busy = [{k: v for k, v in j.items() if k != 'key'} for j in self.engine.busy()]
        if scans is not None:
            out['scans'] = {'complete': scans['complete'], 'items': scans['items']}
        if busy:
            out['scans_in_progress'] = busy
        if (scans is not None and not scans['complete']) or not view.coverage:
            out['note'] = ('Partial: some scans are still running or failed. Ask again or poll scan_status.'
                           if view.coverage or scans else
                           'No results yet. Call scan or triage_scan, or load_report.')
        return out

    def _rows(self, view, args, flt):
        return results.filter_rows(view.rows, flt.get('services'), flt.get('regions'),
                                   args.get('severity'), args.get('pillar'), args.get('rule'))

    # --- new tools --------------------------------------------------------

    async def scan(self, args):
        svcs = validate.services(args.get('services'), catalog.services())
        if not svcs:
            raise InputError('services is required')
        regs = validate.regions(args.get('regions'))
        check = args.get('check')
        if check is not None:
            if len(svcs) != 1:
                raise InputError('check needs exactly one service')
            validate.name(check, 'check')
            names = await asyncio.to_thread(engine_mod.check_names, svcs[0])
            if check.lower() not in names:
                raise InputError(f'Unknown check {check!r} for {svcs[0]}. See ssv2://rules/{svcs[0]}.')
            check = names[check.lower()]
        sa = self._scan_args(args)
        scans = await self.engine.ensure(svcs, regs, sa['profile'], check, sa['max_age'], sa['force'], sa['wait'])
        recs = await asyncio.to_thread(store.records, scans['account'])
        view = results.view_from_records(recs)
        flt = {'services': svcs, 'regions': regs}
        out = self._envelope(view, scans, flt)
        out['summary'] = results.summary(results.filter_rows(view.rows, svcs, regs))
        return out

    async def triage_scan(self, args):
        groups = json.loads((catalog.repo_root() / 'utils' / 'scan_groups.json').read_text())
        svcs = [s for s in groups[FOUNDATION] if s in catalog.services()]
        reg = validate.region(args['region']) if args.get('region') else None
        sa = self._scan_args(args)
        n = validate.int_range(args.get('n'), 10, 1, 50, 'n')
        pillar = validate.pillar(args.get('pillar'), TRIAGE_PILLARS)
        scans = await self.engine.ensure(svcs, [reg] if reg else None, sa['profile'], None,
                                         sa['max_age'], sa['force'], sa['wait'])
        recs = await asyncio.to_thread(store.records, scans['account'])
        view = results.view_from_records(recs)
        regs = sorted({i['region'] for i in scans['items'] if i['region'] != 'GLOBAL'})
        flt = {'services': svcs, 'regions': regs}
        rows = results.filter_rows(view.rows, svcs, regs, pillar=pillar)
        out = self._envelope(view, scans, flt)
        out['group'] = FOUNDATION
        if pillar:
            out['pillar'] = pillar
        out['summary'] = results.summary(rows)
        out['top_risks'] = results.top_risks(view, rows, n)
        return out

    async def scan_status(self, args):
        acct = validate.account(args.get('account_id'))
        recs = await asyncio.to_thread(store.records, acct)
        st = self.engine.status()
        cov = [{'account': r['account'], 'service': r['service'], 'region': r['region'],
                'scanned_at': r.get('scanned_at'), 'age_seconds': store.age_seconds(r),
                'checks': sorted((r.get('check_times') or {})) or None, 'errors': len(r.get('errors') or [])}
               for r in recs]
        ages = [c['age_seconds'] for c in cov if c['age_seconds'] is not None]
        return {
            'status': 'running' if st['running'] or st['queued'] else 'idle',
            'has_cached_results': bool(cov),
            'store': str(store.home()),
            'oldest_result_age_seconds': round(max(ages)) if ages else None,
            'running': st['running'], 'queued': st['queued'], 'recent': st['recent'],
            'markers': st['markers'], 'coverage': cov, 'reports': reports.loaded(),
        }

    async def findings(self, args):
        view, scans, flt = await self._view(args)
        rows = self._rows(view, args, flt)
        limit = validate.int_range(args.get('limit'), 50, 0, MAX_LIMIT, 'limit')
        offset = validate.int_range(args.get('offset'), 0, 0, 10 ** 9, 'offset')
        rows.sort(key=lambda r: (catalog.SEVERITY_RANK.get(r['severity'], 9), r['service'], r['rule'], r['resource']))
        out = self._envelope(view, scans, flt)
        out.update({'total_findings': len(rows), 'offset': offset,
                    'returned': len(rows[offset:offset + limit]), 'findings': rows[offset:offset + limit]})
        return out

    async def summary(self, args):
        view, scans, flt = await self._view(args)
        out = self._envelope(view, scans, flt)
        out.update(results.summary(self._rows(view, args, flt)))
        return out

    async def top_risks(self, args):
        view, scans, flt = await self._view(args)
        n = validate.int_range(args.get('n'), 10, 1, 50, 'n')
        by = args.get('by') or 'severity'
        out = self._envelope(view, scans, flt)
        out['by'] = by
        out['top_risks'] = results.top_risks(view, self._rows(view, args, flt), n, by)
        return out

    def _format(self, args):
        return validate.choice(args.get('format'), results.FIX_FORMATS, 'cli', 'format')

    async def explain_finding(self, args):
        fmt = self._format(args)
        rule = validate.name(args.get('rule'), 'rule')
        svc = validate.service(args['service'], catalog.services()) if args.get('service') else None
        matches = [(s, r) for (s, r) in catalog.all_rules() if r.lower() == rule.lower() and (svc is None or s == svc)]
        if not matches:
            raise InputError(f'Unknown rule {rule!r}' + (f' for {svc}' if svc else ''))
        if len(matches) > 1:
            raise InputError(f'Rule {rule!r} is in several services: {sorted(s for s, _ in matches)}. Pass service.')
        svc, rule = matches[0]
        detail = catalog.rule_detail(svc, rule, catalog.all_rules()[(svc, rule)])
        detail['description'] = detail['description'].replace('{$COUNT}', 'some')
        try:
            view, _, _ = await self._view({**args, 'services': None}, may_scan=False)
        except InputError:
            view = results.View('store')
        rows = results.filter_rows(view.rows, [svc], rule=rule)
        res = args.get('resource')
        if res is not None and not isinstance(res, str):
            raise InputError('resource must be a string')
        from utils.CheckRunner import resourceIdMatches
        hits = [r for r in rows if res is None or resourceIdMatches(r['resource'], res)]
        meta = results.rule_info(view, svc, rule)
        detail['findings'] = {'total': len(rows), 'source': view.source, 'account': view.account, 'resources': [
            {'region': r['region'], 'resource': r['resource'], 'value': r['value'], 'scanned_at': r['scanned_at'],
             'remediation': results.remediation_command(view, r, meta)[0]} for r in hits[:20]]}
        if res is not None and not hits:
            detail['findings']['note'] = f'No current finding of {rule} for {res!r} in {view.source}.'
        if fmt != 'cli':
            detail.update({'format': fmt, 'iac': results.iac_fix(svc, rule, fmt),
                           'review_note': results.IAC_REVIEW_NOTE})
        return detail

    async def framework_status(self, args):
        fw = validate.name(args.get('framework'), 'framework')
        if fw not in catalog.frameworks():
            raise InputError(f'Unknown framework {fw!r}. Known: {list(catalog.frameworks())}')
        view, scans, flt = await self._view(args)
        try:
            entry, how = await asyncio.to_thread(results.framework_entry, view, fw)
        except ValueError as e:
            raise InputError(str(e))
        controls = entry.get('controls') or []
        want = {'fail': -1, 'pass': 1, 'manual': 0}.get(args.get('status') or 'all')
        if args.get('control'):
            controls = [c for c in controls if c.get('id') == args['control']]
        if want is not None:
            controls = [c for c in controls if c.get('status') == want]
        limit = validate.int_range(args.get('limit'), 50, 0, MAX_LIMIT, 'limit')
        offset = validate.int_range(args.get('offset'), 0, 0, 10 ** 9, 'offset')
        mcn = (entry.get('summary') or {}).get('mcn') or [0, 0, 0]
        out = self._envelope(view, scans, flt)
        not_run = sorted({c['service'] for ctl in entry.get('controls') or [] for c in ctl.get('checks', [])
                          if c.get('status') == 'notRun'})
        out.update({'framework': fw, 'from': how, 'metadata': entry.get('metadata'),
                    'counts': {'manual': mcn[0], 'compliant': mcn[1], 'need_attention': mcn[2]},
                    'services_not_scanned': not_run,
                    'total_controls': len(controls), 'offset': offset,
                    'controls': controls[offset:offset + limit]})
        if 'kpi' in entry:
            out['kpi'] = entry['kpi']
        return out

    async def ship_kpis(self, args):
        view, scans, flt = await self._view(args)
        try:
            entry, how = await asyncio.to_thread(results.framework_entry, view, 'PBMY')
        except ValueError as e:
            raise InputError(str(e))
        out = self._envelope(view, scans, flt)
        out.update({'framework': 'PBMY', 'from': how, 'kpi': entry.get('kpi', [])})
        return out

    async def remediation_plan(self, args):
        fmt = self._format(args)            # before _view: a bad format never scans
        view, scans, flt = await self._view(args)
        limit = validate.int_range(args.get('limit'), 20, 1, 100, 'limit')
        out = self._envelope(view, scans, flt)
        out.update(results.remediation_plan(view, self._rows(view, args, flt),
                                            args.get('min_severity') or 'Medium', limit, fmt=fmt))
        if fmt != 'cli':
            out.update({'format': fmt, 'review_note': results.IAC_REVIEW_NOTE})
        return out

    async def load_report(self, args):
        try:
            return await asyncio.to_thread(reports.load, args.get('path'))
        except (reports.ReportError, OSError) as e:
            raise InputError(str(e))

    async def diff_scans(self, args):
        limit = validate.int_range(args.get('limit'), 50, 0, MAX_LIMIT, 'limit')
        since = None
        if args.get('since') is not None:
            # Checked first: a bad since never reads the store.
            since = store.parse_since(args['since'])
            if args.get('a'):
                raise InputError('Pass a or since, not both: since picks a.')
        views = []
        for side in ('a', 'b'):
            if side == 'a' and since is not None:
                views.append(await self._snapshot_view(args, since))
                continue
            src = args.get(side) or ('previous' if side == 'a' else 'store')
            v, _, _ = await self._view({'account_id': args.get('account_id'), 'source': src}, may_scan=False)
            views.append(v)
        out = results.diff(views[0], views[1], limit)
        if since is not None:
            out['since'] = store.iso(since)
            out['snapshots'] = views[0].snapshots
        out.update({'a': views[0].source, 'b': views[1].source,
                    'account_a': views[0].account, 'account_b': views[1].account})
        if views[0].account and views[1].account and views[0].account != views[1].account:
            out['note'] = 'The two sources are different accounts.'
        return out

    async def _snapshot_view(self, args, since):
        """Side a of diff_scans since=: each service's newest snapshot at or before since."""
        account = validate.account(args.get('account_id')) or await asyncio.to_thread(self._account, args)
        if account is None:
            raise InputError('No results in the store yet, so no snapshots. Scan first.')
        recs, oldest = await asyncio.to_thread(store.snapshot_records, account, since)
        if not recs:
            raise InputError(
                f'No snapshot at or before {store.iso(since)} for account {account}. '
                + (f'The oldest is from {store.iso(oldest)}; pick a shorter since.' if oldest
                   else 'There are no snapshots yet: each scan saves one.'))
        view = await asyncio.to_thread(results.view_from_records, recs, 'snapshot')
        view.account = account
        view.source = f'snapshot<={store.iso(since)}'
        view.snapshots = [{'service': r['service'], 'region': r['region'], 'snapshot_at': r.get('snapshot_at')}
                          for r in recs]
        return view

    # --- deprecated aliases ----------------------------------------------

    @staticmethod
    def _old_times(view):
        """Stage-1 'scanned_at' and 'cache_age_seconds': the oldest result in the view."""
        times = [c['scanned_at'] for c in view.coverage if c.get('scanned_at')]
        ages = [c['age_seconds'] for c in view.coverage if c.get('age_seconds') is not None]
        return {'scanned_at': min(times, default=None),
                'cache_age_seconds': round(max(ages)) if ages else None}

    @staticmethod
    def _old_row(r):
        return {'service': r['service'], 'region': r['region'], 'resource_id': r['resource'], 'check': r['rule'],
                'severity': r['severity'], 'pillar': r['pillar'], 'status': 'FAIL', 'description': r['short_desc']}

    async def list_rules(self, args):
        rules = [catalog.rule_summary(s, r, m) for (s, r), m in sorted(catalog.all_rules().items())]
        if args.get('service'):
            rules = [x for x in rules if x['service'] == str(args['service']).lower()]
        if args.get('pillar'):
            rules = [x for x in rules if x['pillar'].lower() == str(args['pillar']).lower()]
        if args.get('criticality'):
            rules = [x for x in rules if x['severity'].lower() == str(args['criticality']).lower()]
        return {'total_rules': len(rules), 'rules': [
            {'rule_id': x['rule'], 'service': x['service'], 'pillar': x['pillar'],
             'criticality': x['severity'], 'short_description': x['short_desc']} for x in rules]}

    async def get_rule_detail(self, args):
        rule = args.get('rule_id')
        hits = [(s, r) for (s, r) in catalog.all_rules() if r == rule]
        if not hits:
            return {'status': 'not_found', 'message': f"Rule '{rule}' not found."}
        s, r = hits[0]
        m = catalog.all_rules()[(s, r)]
        return {'service': s, 'rule_id': r, 'pillar': catalog.pillar(m), 'criticality': catalog.severity(m),
                'short_description': m.get('shortDesc', ''), 'description': m.get('^description', ''),
                'references': m.get('ref', []), 'downtime_risk': bool(m.get('downtime', 0)),
                'additional_cost': bool(m.get('additionalCost', 0))}

    async def list_supported_services(self, args):
        return {'total': len(catalog.services()), 'services': list(catalog.services())}

    async def list_supported_frameworks(self, args):
        return {'total': len(catalog.frameworks()), 'frameworks': list(catalog.frameworks())}

    async def run_scan(self, args):
        svcs = validate.services(args.get('services'), catalog.services()) or list(catalog.services())
        regs = validate.regions(args.get('regions'))
        prof = validate.profile(args.get('profile'))
        res = await self.engine.ensure(svcs, regs, prof, None, 0, True, 0)
        # get_scan_status reports on this batch, as stage 1 did for its main.py run.
        self._last_run = [(res['account'], i['region'], i['service'], None) for i in res['items']]
        out = {'status': 'started', 'message': 'Scans run in the background, one service at a time. Poll get_scan_status.',
               'account': res['account'], 'services': svcs, 'scans': len(res['items']),
               # stage-1 keys; there is no main.py process now, so no pid
               'pid': None, 'services_to_scan': svcs, 'estimated_seconds': 5 * len(res['items'])}
        if args.get('frameworks'):
            out['note'] = 'frameworks is ignored: ask framework_status instead.'
        return out

    async def get_scan_status(self, args):
        """scan_status plus the stage-1 keys: 'running' (progress of the last
        run_scan), 'completed' / 'failed' once that batch is over, else 'idle'
        with the cache age and a recommendation."""
        out = await self.scan_status(args)
        batch = [self.engine.jobs[k] for k in getattr(self, '_last_run', []) if k in self.engine.jobs]
        done = [j['service'] for j in batch if j['state'] in ('done', 'failed')]
        if self.engine.busy():
            pending = [j['service'] for j in batch if j['state'] in ('queued', 'running')]
            pct = round(100 * len(done) / len(batch)) if batch else 0
            out.update(status='running', progress=f'{len(done)}/{len(batch)} services' if batch else None,
                       progress_percent=pct if batch else None, completed_services=done,
                       remaining_services=pending,
                       hint='Scans are still running. Check back in 10-30 seconds.')
            return out
        if batch:
            failed = [j for j in batch if j['state'] == 'failed']
            if len(failed) == len(batch):
                out.update(status='failed', error=failed[0].get('error'))
            else:
                out.update(status='completed', message='Scan completed successfully' if not failed else
                           f'Scan completed; {len(failed)} service(s) failed: see recent.',
                           services_scanned=len(batch) - len(failed),
                           failed_services=[j['service'] for j in failed])
            return out
        ages = [c['age_seconds'] for c in out['coverage'] if c['age_seconds'] is not None]
        age = round(max(ages)) if ages else None
        out.update(source=out['store'] if out['coverage'] else None, cache_age_seconds=age,
                   cache_age_human=_humanize(age) if age is not None else None,
                   recommendation=('No scan results found. Run a scan to get started.' if age is None else
                                   'Results are fresh.' if age < 86400 else
                                   'Consider re-scanning — results are over 24 hours old.'))
        return out

    async def get_findings(self, args):
        status = args.get('status')
        if status and str(status).lower() != 'fail':
            return {'status': 'invalid_status', 'message': "Only status 'Fail' is supported: scan results hold failed checks only."}
        try:
            view, _, _ = await self._view({'account_id': args.get('account_id')}, may_scan=False)
        except InputError as e:
            return {'status': 'no_scan_results', 'message': str(e)}
        if not view.coverage:
            return {'status': 'no_scan_results', 'message': 'No scan results found. Run a scan first using the scan tool.'}
        rows = [self._old_row(r) for r in view.rows]
        if args.get('service'):
            rows = [r for r in rows if r['service'] == str(args['service']).lower()]
        if args.get('severity'):
            rows = [r for r in rows if r['severity'].lower() == str(args['severity']).lower()]
        if args.get('pillar'):
            rows = [r for r in rows if r['pillar'].lower() == str(args['pillar']).lower()]
        limit = args.get('limit', 50)
        limit = limit if isinstance(limit, int) and 0 <= limit <= MAX_LIMIT else 50
        return {**self._old_times(view),
                'total_findings': len(rows), 'returned': len(rows[:limit]), 'findings': rows[:limit]}

    async def get_summary(self, args):
        try:
            view, _, _ = await self._view({'account_id': args.get('account_id')}, may_scan=False)
        except InputError as e:
            return {'status': 'no_scan_results', 'message': str(e)}
        if not view.coverage:
            return {'status': 'no_scan_results', 'message': 'No scan results found. Run a scan first using the scan tool.'}
        s = results.summary(view.rows)
        s['by_pillar'] = results._count(view.rows, 'pillar')
        return {**self._old_times(view), **s}

    async def _old_view(self, args):
        view, _, _ = await self._view({}, may_scan=False)
        scans = None
        if not view.coverage and args.get('auto_scan', True):
            groups = json.loads((catalog.repo_root() / 'utils' / 'scan_groups.json').read_text())
            svcs = [s for s in groups[FOUNDATION] if s in catalog.services()]
            scans = await self.engine.ensure(svcs, validate.regions(args.get('regions')), None, None, 3600, False, 50)
            view, _, _ = await self._view({'account_id': scans['account']}, may_scan=False)
        return view, scans

    async def get_wa_score(self, args):
        view, scans = await self._old_view(args)
        if not view.coverage:
            return {'status': 'no_results', 'message': 'No scan results and auto_scan is disabled. Call scan first.'}
        pillars = {}
        for p, desc in PILLAR_DESCRIPTIONS.items():
            rows = [r for r in view.rows if r['pillar'] == p]
            pillars[p] = {'description': desc, 'total_findings': len(rows),
                          'by_severity': results._count(rows, 'severity'),
                          'top_services': dict(list(results._count(rows, 'service').items())[:5])}
        out = {'scanned_at': self._old_times(view)['scanned_at'], 'total_findings': len(view.rows), 'pillars': pillars}
        if scans is not None:
            out['scans'] = {'complete': scans['complete'], 'items': scans['items']}
        return out

    async def _old_pillar(self, pillar, args):
        view, scans = await self._old_view({})
        if not view.coverage:
            return {'status': 'no_results', 'message': 'No scan results found. Call scan first.'}
        rows = [self._old_row(r) for r in view.rows if r['pillar'] == pillar]
        if args.get('severity'):
            rows = [r for r in rows if r['severity'].lower() == str(args['severity']).lower()]
        rows.sort(key=lambda r: catalog.SEVERITY_RANK.get(r['severity'], 9))
        limit = args.get('limit', 30)
        limit = limit if isinstance(limit, int) and 0 <= limit <= MAX_LIMIT else 30
        return {'pillar': pillar, 'description': PILLAR_DESCRIPTIONS[pillar],
                'scanned_at': self._old_times(view)['scanned_at'], 'total_findings': len(rows),
                'returned': min(limit, len(rows)), 'findings': rows[:limit]}

    async def get_security_risks(self, args):
        return await self._old_pillar('Security', args)

    async def get_reliability_risks(self, args):
        return await self._old_pillar('Reliability', args)

    async def get_operational_gaps(self, args):
        return await self._old_pillar('Operational Excellence', args)

    async def get_performance_opportunities(self, args):
        return await self._old_pillar('Performance Efficiency', args)

    async def get_cost_waste(self, args):
        return await self._old_pillar('Cost Optimization', args)

    # --- organization -----------------------------------------------------

    async def org_scan(self, args):
        return await org.org_scan(self, args)

    async def org_summary(self, args):
        return await org.org_summary(self, args)

    # --- dispatch ---------------------------------------------------------

    async def call(self, name, args):
        handler = getattr(self, name, None) if name in _NAMES else None
        if handler is None:
            return {'status': 'error', 'error': f'Unknown tool: {name}'}
        try:
            out = await handler(dict(args or {}))
        except (InputError, engine_mod.ScanRefused) as e:
            return {'status': 'error', 'error': str(e)}
        if name in ALIAS_OF:
            out = {**out, 'deprecated': f"'{name}' is deprecated; use {ALIAS_OF[name]}."}
        return out


_NAMES = {t.name for t in ALL_TOOLS}
