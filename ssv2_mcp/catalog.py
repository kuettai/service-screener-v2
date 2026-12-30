"""Static repo data: services, rule metadata (reporter.json), frameworks.
Needs no AWS credentials."""
import json
from functools import lru_cache

from . import repo_root

PILLARS = {
    'S': 'Security',
    'R': 'Reliability',
    'O': 'Operational Excellence',
    'P': 'Performance Efficiency',
    'C': 'Cost Optimization',
    # Informational text, not a pillar (services/PageBuilder.py names it "Text").
    'T': 'Text',
}
SEVERITIES = {'H': 'High', 'M': 'Medium', 'L': 'Low', 'I': 'Informational'}
SEVERITY_RANK = {'High': 0, 'Medium': 1, 'Low': 2, 'Informational': 3, 'Unknown': 4}
GLOBAL_SERVICES = ('iam', 'cloudfront')        # utils/Config.GLOBAL_SERVICES
# Frameworks whose class calls the Well-Architected Tool (frameworks/helper/WATools.py,
# WAFS2027/WATools2027.py) or reads api-raw.json. The server never runs them; their
# status comes only from a full report (load_report).
REPORT_ONLY_FRAMEWORKS = ('WAFS', 'WAFS2027')


def _services_dir():
    return repo_root() / 'services'


@lru_cache(maxsize=1)
def services() -> tuple:
    """Service names main.py takes in --services: folder names, 'lambda_' -> 'lambda'."""
    out = []
    for d in sorted(_services_dir().iterdir()):
        if d.is_dir() and not d.name.startswith(('_', '.')):
            svc = d.name.rstrip('_')
            if (d / f'{svc}.reporter.json').is_file():
                out.append(svc)
    return tuple(out)


@lru_cache(maxsize=1)
def frameworks() -> tuple:
    root = repo_root() / 'frameworks'
    return tuple(sorted(d.name for d in root.iterdir()
                        if d.is_dir() and (d / 'map.json').is_file()))


def _load(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=None)
def reporter(service: str) -> dict:
    """services/<folder>/<svc>.reporter.json merged with general.reporter.json,
    as services/Reporter.py loads it."""
    folder = _services_dir() / f'{service}_'
    if not folder.is_dir():
        folder = _services_dir() / service
    return {**_load(folder / f'{service}.reporter.json'),
            **_load(_services_dir() / 'general.reporter.json')}


def rule_meta(service: str, rule: str) -> dict | None:
    """One rule's reporter entry (exact key), or None when the report would drop it."""
    meta = reporter(service).get(rule)
    return meta if isinstance(meta, dict) else None


def pillar(meta) -> str:
    cat = (meta or {}).get('category') or (meta or {}).get('__categoryMain') or ''
    return PILLARS.get(cat[:1], 'Unknown')


def severity(meta) -> str:
    return SEVERITIES.get((meta or {}).get('criticality') or '', 'Unknown')


def references(meta):
    """'[Text]<https://...>' entries as {title, url}; bad entries dropped, as Reporter does."""
    import re
    out = []
    for ref in (meta or {}).get('ref') or []:
        m = re.search(r'\[(.*)\]<(.*)>', ref) if isinstance(ref, str) else None
        if m and m.group(2).startswith('https://'):
            out.append({'title': m.group(1), 'url': m.group(2)})
    return out


@lru_cache(maxsize=1)
def all_rules() -> dict:
    """{(service, rule): reporter entry} for every service's own rules."""
    out = {}
    for svc in services():
        folder = _services_dir() / (f'{svc}_' if (_services_dir() / f'{svc}_').is_dir() else svc)
        for rule, meta in _load(folder / f'{svc}.reporter.json').items():
            if isinstance(meta, dict):
                out[(svc, rule)] = meta
    return out


def rule_summary(service, rule, meta) -> dict:
    return {
        'service': service,
        'rule': rule,
        'pillar': pillar(meta),
        'severity': severity(meta),
        'short_desc': meta.get('shortDesc', ''),
    }


def rule_detail(service, rule, meta) -> dict:
    out = rule_summary(service, rule, meta)
    out.update({
        'description': meta.get('^description', ''),
        'references': references(meta),
        'downtime': meta.get('downtime'),
        'slowness': meta.get('slowness'),
        'additional_cost': meta.get('additionalCost'),
        'need_full_test': meta.get('needFullTest'),
        'remediation': meta.get('remediation'),
        'remediation_risk': meta.get('remediation_risk'),
        'remediation_doc': meta.get('remediation_doc'),
        'frameworks': framework_controls(service, rule),
    })
    return out


@lru_cache(maxsize=None)
def framework_map(name: str) -> dict:
    return _load(repo_root() / 'frameworks' / name / 'map.json')


@lru_cache(maxsize=1)
def _rule_index() -> dict:
    """{'svc.rule': [(framework, category, section)]} over every map.json."""
    idx = {}
    for fw in frameworks():
        for category, sections in (framework_map(fw).get('mapping') or {}).items():
            if not isinstance(sections, dict):
                continue
            for section, checks in sections.items():
                for chk in checks or []:
                    idx.setdefault(chk, []).append((fw, category, section))
    return idx


def framework_controls(service, rule) -> list:
    """Framework controls that list this rule, as {framework, control}."""
    from frameworks.Framework import Framework
    out = []
    for fw, category, section in _rule_index().get(f'{service}.{rule}', []):
        cid, _ = Framework.splitControlId(category, section)
        out.append({'framework': fw, 'control': cid})
    return out
