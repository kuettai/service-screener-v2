"""--pillar: keep only the result rows of the chosen Well-Architected pillars.

Every check still runs (the drivers do not change). After the scan,
ScanRunner.summarizeScan() calls apply() on the results it read from __fork/,
before Reporter, PageBuilder, the frameworks, api-raw.json, api-full.json and
the Excel file are built. The __fork/ files and the checkpoint keep every row.

A rule's pillar is the first letter of `category` in
services/<svc>/<svc>.reporter.json (services/general.reporter.json wins, as in
services/Reporter.py). One pillar per rule.

- `T` is not a pillar: it marks text rows that feed service pages (GuardDuty
  findings, RDS engine notes) and no pillar count uses it. `--pillar T` is
  refused, and T rows are always kept.
- A row whose rule has no reporter.json entry has no known pillar. It is
  dropped (the report drops it anyway) and logged when --debug is on.
"""
import json
import os

import constants as _C
from utils.Config import Config
from utils.Tools import _warn

CONFIG_KEY = 'PILLAR_FILTER'
ROWS_KEY = 'PILLAR_FILTER_ROWS'

PILLARS = {
    'S': 'Security',
    'O': 'Operational Excellence',
    'R': 'Reliability',
    'C': 'Cost Optimization',
    'P': 'Performance Efficiency',
}
TEXT = 'T'

# WAFS / WAFS2027 print this and skip the WA Tool under --pillar.
WA_TOOL_SKIPPED = ("[{}] WA Tool was not updated because --pillar is set: a partial run "
                   "would clear choices that a full run selected. Run without --pillar to update it.")
# ...and when --services (or --scan-groups) scans fewer than all services.
WA_TOOL_SKIPPED_SERVICES = ("[{}] WA Tool was not updated because --services is a subset: a partial run "
                            "would clear choices that a full run selected. Run with all services to update it.")


def servicesSubset():
    """True when this run scans fewer than all services (--services, --scan-groups
    or a single-rule `svc::rule` scan). False when the services are unknown, as
    in tests and tools that do not go through main.py."""
    from utils.ArguParser import ArguParser
    services = (Config.get('_SS_PARAMS', {}) or {}).get('services')
    if not isinstance(services, str) or services.strip().upper() == 'ALL':
        return False
    items = [s.strip().lower() for s in services.split(',') if s.strip()]
    if any('::' in s for s in items):
        return True
    full = ArguParser.CLI_ARGUMENT_RULES['services']['default'].split(',')
    return not set(full) <= set(items)

_cache = {}


def parse(value):
    """'S,c' -> ['S', 'C'] (order of PILLARS). Raises ValueError with the text
    to show the user."""
    letters = [p.strip().upper() for p in str(value).split(',') if p.strip()]
    valid = ','.join(PILLARS)
    if not letters:
        raise ValueError("--pillar needs at least one pillar letter. Valid: {}".format(valid))
    if TEXT in letters:
        raise ValueError("--pillar T is not a pillar: T marks text rows for service pages, "
                         "and they are always kept. Valid: {}".format(valid))
    unknown = sorted({p for p in letters if p not in PILLARS})
    if unknown:
        raise ValueError("Unknown pillar(s): {}. Valid: {} ({})".format(
            ','.join(unknown), valid,
            ', '.join('{}={}'.format(k, v) for k, v in PILLARS.items())))
    return [p for p in PILLARS if p in letters]


def active():
    """The chosen pillars, or None when --pillar was not given."""
    return Config.get(CONFIG_KEY, None)


def _loadJson(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _serviceRules(service):
    """The service's own reporter.json, without services/general.reporter.json."""
    key = ('own', service)
    if key not in _cache:
        folder = service + '_' if service in Config.KEYWORD_SERVICES else service
        _cache[key] = _loadJson(os.path.join(_C.SERVICE_DIR, folder, service + '.reporter.json'))
    return _cache[key]


def _reporterConfig(service):
    if service not in _cache:
        _cache[service] = {**_serviceRules(service), **_loadJson(_C.GENERAL_CONF_PATH)}
    return _cache[service]


def rulePillar(service, rule):
    """First letter of the rule's category, or None when the rule is unknown."""
    entry = _reporterConfig(service).get(rule)
    if not isinstance(entry, dict):
        return None
    cat = entry.get('category') or entry.get('__categoryMain') or ''
    return cat[:1] or None


def inScope(service, rule, pillars=None):
    """True when the rule's row is kept. Always True without --pillar."""
    pillars = active() if pillars is None else pillars
    if not pillars:
        return True
    p = rulePillar(service, rule)
    return p == TEXT or p in pillars


def ruleCount(service, pillars):
    """Rules of the service's own reporter.json in the chosen pillars (T left
    out). general.reporter.json is not counted, as in info.json."""
    return sum(1 for k in _serviceRules(service) if rulePillar(service, k) in pillars)


def filterResults(service, regions, pillars):
    """({region: {resource: {rule: row}}} with only kept rows, kept row count).
    Resources keep their key even when no row is left, so the resource count
    and the service page stay as they were."""
    debug = Config.get('DEBUG', False)
    unknown = set()
    kept = 0
    out = {}
    for region, resources in (regions or {}).items():
        if not isinstance(resources, dict):
            out[region] = resources
            continue
        outRes = out[region] = {}
        for ident, results in resources.items():
            if not isinstance(results, dict):
                outRes[ident] = results
                continue
            rows = {}
            for rule, row in results.items():
                p = rulePillar(service, rule)
                if p is None:
                    unknown.add(rule)
                    continue
                if p == TEXT or p in pillars:
                    rows[rule] = row
            kept += len(rows)
            outRes[ident] = rows
    if unknown and debug:
        _warn("--pillar: [{}] dropped rows of rules missing from {}.reporter.json: {}".format(
            service, service, ', '.join(sorted(unknown))))
    return out, kept


def apply(contexts):
    """Drop the rows of other pillars from contexts, in place. No-op without
    --pillar. Returns the kept row count over all services, or None."""
    pillars = active()
    if not pillars:
        return None
    perService = {}
    for service, data in contexts.items():
        if isinstance(data, dict) and 'results' in data:
            data['results'], perService[service] = filterResults(service, data['results'], pillars)
    Config.set(ROWS_KEY, perService)
    return sum(perService.values())


def adjustStat(service, stat):
    """Under --pillar, a service's stat counts only kept rows: `rules` is the
    number of kept rule results, `checksCount` (when present) the rules of the
    chosen pillars. Unchanged without --pillar."""
    pillars = active()
    if not pillars or not isinstance(stat, dict):
        return stat
    rows = Config.get(ROWS_KEY, {}) or {}
    stat['rules'] = rows.get(service, 0)
    if 'checksCount' in stat:
        stat['checksCount'] = ruleCount(service, pillars)
    return stat


def label(pillars=None):
    """'S (Security), C (Cost Optimization)'."""
    pillars = active() if pillars is None else pillars
    return ', '.join('{} ({})'.format(p, PILLARS[p]) for p in pillars or [])
