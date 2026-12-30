"""One finding row shape for every source, and the answers built on it.

Sources (one adapter each, each with a fixture test):
  store records    ssv2_mcp/store.py, from on-demand scans
  api-full.json    a full main.py report (load_report)

Row: {account, region, service, resource, rule, severity, pillar, short_desc,
      value, scanned_at, source}. Only failed checks (status -1) whose rule is
in the service's reporter.json become rows: the same rows services/Reporter.py
puts in api-full.json. Suppressions are applied only by a full run.
"""
import importlib
import time

from . import catalog, store
from .catalog import SEVERITY_RANK

FAIL = -1
_SEV_CODE = {v: k for k, v in catalog.SEVERITIES.items()}


class View:
    """Rows plus what they cover."""

    def __init__(self, kind, account=None):
        self.kind = kind                # 'store', 'previous' or 'report'
        self.account = account
        self.rows = []
        self.coverage = []              # {service, region, scanned_at, age_seconds, scope, errors}
        self.resources = {}             # service -> resources scanned (framework '$length')
        self.frameworks = {}            # report only: name -> framework_<name> entry
        self.meta = {}                  # report only: rule metadata from its summary
        # store only: (region, service) -> resources with any row (passes too).
        # A report lists failed rows only, so it has none and diff cannot tell
        # a deleted resource from a fixed one there.
        self.present = None
        self.source = kind

    def scanned(self):
        return {(c['service'], c['region']) for c in self.coverage}

    def services(self):
        return sorted({c['service'] for c in self.coverage})


def _row(account, region, service, resource, rule, meta, value, scanned_at, source):
    return {
        'account': account, 'region': region, 'service': service, 'resource': resource,
        'rule': rule, 'severity': catalog.severity(meta), 'pillar': catalog.pillar(meta),
        'short_desc': (meta or {}).get('shortDesc', ''), 'value': value,
        'scanned_at': scanned_at, 'source': source,
    }


def view_from_records(recs, kind='store', now=None):
    now = time.time() if now is None else now
    view = View(kind, recs[0]['account'] if recs else None)
    view.present = {}
    for rec in recs:
        svc, reg = rec['service'], rec['region']
        # A resource with no row left (its only finding was fixed) is still
        # there: the store keeps it as {} while the scan returns it.
        # 'gone': resources a later single-check scan no longer returned.
        gone = set(rec.get('gone') or [])
        view.present.setdefault((reg, svc), set()).update(
            rid for rid, rules in rec['results'].items() if isinstance(rules, dict) and rid not in gone)
        when = rec.get('scanned_at') or max((rec.get('check_times') or {}).values(), default=None)
        for rid, rules in rec['results'].items():
            if not isinstance(rules, dict):
                continue
            for rule, res in rules.items():
                if not isinstance(res, (list, tuple)) or not res or res[0] != FAIL:
                    continue
                meta = catalog.rule_meta(svc, rule)
                if meta is None:
                    continue
                view.rows.append(_row(rec['account'], reg, svc, rid, rule, meta,
                                      res[1] if len(res) > 1 else None, when, kind))
        view.coverage.append({
            'service': svc, 'region': reg, 'scanned_at': rec.get('scanned_at'),
            'age_seconds': store.age_seconds(rec, now=now),
            'scope': 'service' if rec.get('scanned_at') else 'checks',
            'checks': sorted((rec.get('check_times') or {}).keys()) or None,
            'resources': rec.get('resources', 0),
            'errors': len(rec.get('errors') or []),
        })
        view.resources[svc] = view.resources.get(svc, 0) + rec.get('resources', 0)
    return view


def view_from_report(data, source, scanned_at=None, age=None):
    """api-full.json -> View. data[svc].detail[region][resource][rule] holds the failed rows."""
    meta = data.get('__metadata') if isinstance(data.get('__metadata'), dict) else {}
    account = meta.get('accountId')
    view = View('report', account)
    view.source = source
    for svc, sd in data.items():
        if svc.startswith('__'):
            continue
        if svc.startswith('framework_'):
            if isinstance(sd, dict):
                view.frameworks[svc[len('framework_'):]] = sd
            continue
        if not isinstance(sd, dict) or not isinstance(sd.get('detail'), dict):
            continue
        summary = sd.get('summary') if isinstance(sd.get('summary'), dict) else {}
        regions = set()
        for reg, resources in sd['detail'].items():
            regions.add(reg)
            if not isinstance(resources, dict):
                continue
            for rid, rules in resources.items():
                if not isinstance(rules, dict):
                    continue
                for rule, d in rules.items():
                    if not isinstance(d, dict) or 'criticality' not in d:
                        continue
                    m = {'criticality': d.get('criticality'), '__categoryMain': d.get('__categoryMain'),
                         'shortDesc': d.get('shortDesc')}
                    view.rows.append(_row(account, reg, svc, rid, rule, m, d.get('value'),
                                          scanned_at, source))
        for rule, card in summary.items():
            if isinstance(card, dict):
                view.meta[(svc, rule)] = card
        stats = sd.get('stats') if isinstance(sd.get('stats'), dict) else {}
        view.resources[svc] = stats.get('resources', 0)
        for reg in sorted(regions or (meta.get('regions') or ['?'])):
            view.coverage.append({'service': svc, 'region': reg, 'scanned_at': scanned_at,
                                  'age_seconds': age, 'scope': 'service', 'checks': None,
                                  'resources': stats.get('resources', 0),
                                  'errors': stats.get('exceptions', 0)})
    return view


# --- filters and counts ----------------------------------------------------

def filter_rows(rows, services=None, regions=None, severity=None, pillar=None, rule=None):
    if services:
        rows = [r for r in rows if r['service'] in services]
    if regions:
        rows = [r for r in rows if r['region'] in regions or r['region'] == 'GLOBAL']
    if severity:
        rows = [r for r in rows if r['severity'].lower() == severity.lower()]
    if pillar:
        rows = [r for r in rows if r['pillar'].lower() == pillar.lower()]
    if rule:
        rows = [r for r in rows if r['rule'].lower() == rule.lower()]
    return rows


def _count(rows, key):
    out = {}
    for r in rows:
        out[r[key]] = out.get(r[key], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def summary(rows):
    pillared = [r for r in rows if r['pillar'] not in ('Text', 'Unknown')]
    return {
        'total_findings': len(rows),
        'by_service': _count(rows, 'service'),
        'by_pillar': _count(pillared, 'pillar'),
        'by_severity': _count(rows, 'severity'),
    }


def rule_info(view, service, rule):
    """Rule metadata: the report's own card when the view is a report, else reporter.json."""
    meta = dict(catalog.rule_meta(service, rule) or {})
    card = view.meta.get((service, rule)) if view else None
    if card:
        for k in ('criticality', 'shortDesc', 'downtime', 'additionalCost', 'needFullTest',
                  'remediation', 'remediation_risk', 'remediation_doc', '^description'):
            if k in card:
                meta[k] = card[k]
        if '__categoryMain' in card:
            meta['category'] = card['__categoryMain']
    return meta


def remediation_command(view, row, meta):
    """(command, unresolved placeholders) for one finding, as Reporter resolves it."""
    card = view.meta.get((row['service'], row['rule'])) if view else None
    by_res = (card or {}).get('__remediationByResource') or {}
    hit = (by_res.get(row['region']) or {}).get(row['resource'])
    if isinstance(hit, dict) and hit.get('command'):
        return hit['command'], list(hit.get('unresolved') or [])
    if not meta.get('remediation'):
        return None, []
    from utils.RemediationResolver import resolve
    return resolve(meta['remediation'], row['resource'], row['region'], row['account'], row['service'])


def groups(rows):
    """Rows grouped by (service, rule), in rank order: severity, then resources."""
    out = {}
    for r in rows:
        g = out.setdefault((r['service'], r['rule']), {
            'service': r['service'], 'rule': r['rule'], 'severity': r['severity'],
            'pillar': r['pillar'], 'short_desc': r['short_desc'], 'rows': []})
        g['rows'].append(r)
    return sorted(out.values(), key=lambda g: (SEVERITY_RANK.get(g['severity'], 9),
                                               -len(g['rows']), g['service'], g['rule']))


def top_risks(view, rows, n=10, by='severity', sample=5):
    gs = groups([r for r in rows if r['pillar'] != 'Text'])
    if by == 'resources':
        gs.sort(key=lambda g: (-len(g['rows']), SEVERITY_RANK.get(g['severity'], 9)))
    out = []
    picked = gs
    if by == 'pillar':
        per = {}
        for g in gs:
            per.setdefault(g['pillar'], []).append(g)
        picked = [g for p in sorted(per) for g in per[p][:n]]
    else:
        picked = gs[:n]
    for g in picked:
        meta = rule_info(view, g['service'], g['rule'])
        first = g['rows'][0]
        cmd, unresolved = remediation_command(view, first, meta)
        out.append({
            'service': g['service'], 'rule': g['rule'], 'severity': g['severity'],
            'pillar': g['pillar'], 'short_desc': g['short_desc'],
            'resources': len(g['rows']),
            'regions': sorted({r['region'] for r in g['rows']}),
            'sample_resources': [r['resource'] for r in g['rows'][:sample]],
            'remediation_example': cmd, 'unresolved_placeholders': unresolved,
            'remediation_risk': meta.get('remediation_risk'),
            'remediation_doc': meta.get('remediation_doc'),
            'references': catalog.references(catalog.rule_meta(g['service'], g['rule'])),
        })
    return out


_FLAG_ORDER = {0: 0, -1: 1, 1: 2}        # no, depends, yes


def remediation_plan(view, rows, min_severity='Medium', limit=20, per_rule=5):
    """Markdown plan: highest severity first, then no downtime, no extra cost,
    no full test. Text only; it never runs anything."""
    floor = SEVERITY_RANK.get(min_severity, 1)
    gs = [g for g in groups(rows) if SEVERITY_RANK.get(g['severity'], 9) <= floor and g['pillar'] != 'Text']
    for g in gs:
        g['meta'] = rule_info(view, g['service'], g['rule'])

    def key(g):
        m = g['meta']
        return (SEVERITY_RANK.get(g['severity'], 9), _FLAG_ORDER.get(m.get('downtime'), 1),
                _FLAG_ORDER.get(m.get('additionalCost'), 1), _FLAG_ORDER.get(m.get('needFullTest'), 1),
                -len(g['rows']))
    gs.sort(key=key)
    steps = []
    lines = ['# Remediation plan', '',
             'Review each command before you run it. This server never runs them.', '']
    for i, g in enumerate(gs[:limit], 1):
        m = g['meta']
        quick = m.get('downtime') == 0 and m.get('additionalCost') == 0 and m.get('needFullTest') == 0
        cmds = []
        for r in g['rows'][:per_rule]:
            cmd, unresolved = remediation_command(view, r, m)
            cmds.append({'region': r['region'], 'resource': r['resource'], 'command': cmd,
                         'unresolved': unresolved})
        steps.append({'step': i, 'service': g['service'], 'rule': g['rule'], 'severity': g['severity'],
                      'pillar': g['pillar'], 'resources': len(g['rows']), 'quick_win': quick,
                      'downtime': m.get('downtime'), 'additional_cost': m.get('additionalCost'),
                      'need_full_test': m.get('needFullTest'),
                      'remediation_risk': m.get('remediation_risk'),
                      'remediation_doc': m.get('remediation_doc'), 'commands': cmds})
        lines.append(f"## {i}. [{g['severity']}] {g['service']} {g['rule']}: {g['short_desc']}")
        lines.append(f"- Pillar: {g['pillar']}. Resources: {len(g['rows'])}."
                     f"{' Quick win.' if quick else ''}")
        lines.append(f"- Downtime: {_flag(m.get('downtime'))}. Extra cost: {_flag(m.get('additionalCost'))}."
                     f" Full test: {_flag(m.get('needFullTest'))}. Risk: {m.get('remediation_risk') or 'n/a'}.")
        if m.get('remediation_doc'):
            lines.append(f"- Docs: {m['remediation_doc']}")
        for c in cmds:
            if c['command']:
                lines.append(f"- `{c['resource']}` ({c['region']}):")
                lines.append('')
                lines.append('  ```sh')
                lines.append('  ' + c['command'])
                lines.append('  ```')
                if c['unresolved']:
                    lines.append(f"  Fill in: {', '.join(c['unresolved'])}.")
            else:
                lines.append(f"- `{c['resource']}` ({c['region']}): no command; see the docs.")
        if len(g['rows']) > per_rule:
            lines.append(f"- And {len(g['rows']) - per_rule} more resources.")
        lines.append('')
    return {'steps': steps, 'total_rules': len(gs), 'returned': min(limit, len(gs)),
            'markdown': '\n'.join(lines)}


def _flag(v):
    return {0: 'no', 1: 'yes', -1: 'depends'}.get(v, 'unknown')


# --- frameworks ------------------------------------------------------------

def _framework_data(view):
    """The api-full.json shape a Framework class reads: {svc: {'summary': {rule: card}}}.
    Every scanned service is present, so a check with no failure counts as passed
    and a service not scanned as notRun (frameworks/Framework.checkStatus)."""
    from utils.Tools import htmlLink
    data = {svc: {'summary': {}} for svc in view.services()}
    for g in groups(view.rows):
        meta = catalog.rule_meta(g['service'], g['rule']) or {}
        by_region = {}
        for r in g['rows']:
            by_region.setdefault(r['region'], []).append(r['resource'])
        links = [htmlLink(ref['url'], ref['title']) for ref in catalog.references(meta)]
        data[g['service']]['summary'][g['rule']] = {
            'shortDesc': g['short_desc'], 'criticality': _SEV_CODE.get(g['severity']),
            '__affectedResources': by_region, '__links': links}
    return data


def compute_framework(view, name):
    """framework_<name> for a store view, with the repo's own Framework class.
    Never for REPORT_ONLY_FRAMEWORKS (they call the Well-Architected Tool)."""
    if name in catalog.REPORT_ONLY_FRAMEWORKS:
        raise ValueError(f'{name} needs a full report: run main.py, then load_report.')
    cls = getattr(importlib.import_module(f'frameworks.{name}.{name}'), name)
    fw = cls(_framework_data(view))
    if fw.readFile() is False:
        raise ValueError(f'No map.json for {name}')
    counts = dict(view.resources)
    fw.getResourceCount = lambda serv: counts.get(serv, 0)
    fw.generateMappingInformation()
    entry = {'metadata': fw.getMetaData(), 'summary': fw.generateGraphInformation(),
             'controls': fw.controls}
    entry.update(fw.apiExtras())
    return entry


def framework_entry(view, name):
    """(entry, how): the report's own framework_<name>, else computed from the rows."""
    if view.kind == 'report':
        if name in view.frameworks:
            return view.frameworks[name], 'report'
        raise ValueError(f'This report has no framework_{name}. It holds: {sorted(view.frameworks)}')
    return compute_framework(view, name), 'computed'


# --- diff ------------------------------------------------------------------

def _keyed(view):
    return {(r['region'], r['service'], r['resource'], r['rule']): r for r in view.rows}


def diff(a, b, limit=50):
    """New, fixed, removed and unchanged findings from a to b, only where both scanned
    the same service and region. Rows outside that overlap are not compared."""
    both = a.scanned() & b.scanned()
    ka, kb = _keyed(a), _keyed(b)

    def inside(k):
        return (k[1], k[0]) in both

    new = [kb[k] for k in kb if inside(k) and k not in ka]
    gone = [k for k in ka if inside(k) and k not in kb]
    # removed: b has no row at all for the resource (it was deleted);
    # fixed: the resource is still there and the finding is not.
    def deleted(k):
        return b.present is not None and k[2] not in b.present.get((k[0], k[1]), ())

    removed = [ka[k] for k in gone if deleted(k)]
    fixed = [ka[k] for k in gone if not deleted(k)]
    same = [k for k in kb if inside(k) and k in ka]

    def slim(rows):
        rows = sorted(rows, key=lambda r: (SEVERITY_RANK.get(r['severity'], 9), r['service'], r['rule'], r['resource']))
        return [{k: r[k] for k in ('region', 'service', 'resource', 'rule', 'severity', 'pillar', 'short_desc')}
                for r in rows[:limit]]

    return {
        'compared': [{'service': s, 'region': r} for s, r in sorted(both)],
        'only_in_a': [{'service': s, 'region': r} for s, r in sorted(a.scanned() - both)],
        'only_in_b': [{'service': s, 'region': r} for s, r in sorted(b.scanned() - both)],
        'counts': {'new': len(new), 'fixed': len(fixed), 'removed': len(removed), 'unchanged': len(same),
                   'not_compared_a': sum(1 for k in ka if not inside(k)),
                   'not_compared_b': sum(1 for k in kb if not inside(k))},
        'new': slim(new), 'fixed': slim(fixed), 'removed': slim(removed),
    }
