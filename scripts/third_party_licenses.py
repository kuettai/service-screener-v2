#!/usr/bin/env python3
"""Write docs/THIRD_PARTY_LICENSES.md: the licence of each direct dependency.

    python3 scripts/third_party_licenses.py            # write the file
    python3 scripts/third_party_licenses.py --check    # exit 1 when the file is out of date
    python3 scripts/third_party_licenses.py --offline  # no PyPI lookups

Python packages come from the requirement files in REQUIREMENTS. A package that is
installed at the same version is read from its installed metadata; any other is read
from the PyPI JSON API (https://pypi.org/pypi/<name>/<version>/json); a range such
as mcp>=1.28.0,<2 is read at the newest release it allows, so --check can report a
change when that package ships a release. The JavaScript
packages are the production "dependencies" of cloudscape-ui/package.json, read
offline from cloudscape-ui/package-lock.json at their locked versions.

Run it from the repo root after a dependency bump.
Exit codes: 0 ok, 1 --check found a difference, 2 a licence could not be read.
"""
import argparse
import importlib.metadata as md
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'docs', 'THIRD_PARTY_LICENSES.md')
PACKAGE_JSON = os.path.join(ROOT, 'cloudscape-ui', 'package.json')
PACKAGE_LOCK = os.path.join(ROOT, 'cloudscape-ui', 'package-lock.json')

# (requirement file, what installs it)
REQUIREMENTS = [
    ('requirements.txt', 'Scanner'),
    ('usecases/mcp/mcp_server/requirements.txt', 'MCP server'),
    ('usecases/scheduler/src/infra/requirements.txt', 'Scheduler (CDK)'),
    ('usecases/scheduler/src/lambda/ssv2_resultProcesser/requirements.txt', 'Scheduler (Lambda)'),
]

REQ_RE = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)$')
CLASSIFIER = 'License :: OSI Approved :: '


def read_requirements(path):
    """Yield (name, spec) for each package line; spec is '==1.2' or '>=1,<2'."""
    with open(os.path.join(ROOT, path)) as f:
        for line in f:
            line = line.split('#', 1)[0].strip()
            if not line or line.startswith('-'):
                continue
            m = REQ_RE.match(line)
            if m:
                yield m.group(1), m.group(2).replace(' ', '')


def licence_name(expression, classifiers, text):
    """One short licence name from the metadata fields, best source first."""
    if expression:
        return expression
    names = [c[len(CLASSIFIER):] for c in classifiers if c.startswith(CLASSIFIER)]
    if names:
        return '; '.join(names)
    text = (text or '').strip()
    if text and '\n' not in text and len(text) <= 60:
        return text
    return ''


def from_installed(name, version):
    try:
        dist = md.distribution(name)
    except md.PackageNotFoundError:
        return None
    if version and dist.version != version:
        return None
    meta = dist.metadata
    return dist.version, licence_name(meta.get('License-Expression'),
                                      meta.get_all('Classifier') or [], meta.get('License'))


def pypi_json(name, version=''):
    url = 'https://pypi.org/pypi/%s/%sjson' % (name, version + '/' if version else '')
    with urllib.request.urlopen(url, timeout=30) as r:  # nosec B310: fixed https URL
        return json.load(r)


def from_pypi(name, version, spec):
    if not version:
        # A range: read the newest release it allows.
        from packaging.specifiers import SpecifierSet
        from packaging.version import Version
        allowed = SpecifierSet(spec)
        version = str(max(v for v in map(Version, pypi_json(name)['releases'])
                          if not v.is_prerelease and v in allowed))
    info = pypi_json(name, version)['info']
    return info['version'], licence_name(info.get('license_expression'),
                                         info.get('classifiers') or [], info.get('license'))


def python_rows(offline):
    rows = []
    for path, used_by in REQUIREMENTS:
        for name, spec in read_requirements(path):
            pinned = spec[2:] if spec.startswith('==') else ''
            found = from_installed(name, pinned)
            if not found and not offline:
                found = from_pypi(name, pinned, spec)
            version, licence = found or (pinned, '')
            # A range is shown with the version the licence was read from.
            shown = pinned or '%s (%s)' % (spec, version)
            rows.append((name, shown, licence, 'https://pypi.org/project/%s/' % name, used_by))
    return rows


def js_rows():
    with open(PACKAGE_JSON) as f:
        deps = json.load(f).get('dependencies', {})
    with open(PACKAGE_LOCK) as f:
        locked = json.load(f)['packages']
    rows = []
    for name in sorted(deps):
        entry = locked.get('node_modules/' + name, {})
        rows.append((name, entry.get('version', deps[name]), entry.get('license', ''),
                     'https://www.npmjs.com/package/' + name, 'Report UI (bundled)'))
    return rows


def project_version():
    with open(os.path.join(ROOT, 'setup.py')) as f:
        return re.search(r"version='([^']+)'", f.read()).group(1)


def table(rows):
    out = ['| Package | Version | Licence | Used by |', '|---|---|---|---|']
    for name, version, licence, url, used_by in rows:
        out.append('| [%s](%s) | %s | %s | %s |' % (name, url, version, licence or 'unknown', used_by))
    return out


def render(py, js):
    lines = [
        '# Third-party licences',
        '',
        'Service Screener v2 %s is licensed under Apache-2.0 ([LICENSE](../LICENSE)).' % project_version(),
        'The AdminLTE notice is in [NOTICE](../NOTICE).',
        '',
        'This file lists the direct dependencies and their licences. Their own dependencies',
        'are not listed. Made by `scripts/third_party_licenses.py`; do not edit by hand.',
        '',
        '## Python',
        '',
        *table(py),
        '',
        '## JavaScript',
        '',
        'Production `dependencies` of `cloudscape-ui/package.json`, at the versions in',
        '`package-lock.json`. Build and test tools (`devDependencies`) are not shipped.',
        '',
        *table(js),
        '',
    ]
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    ap.add_argument('--check', action='store_true', help='compare with the file, write nothing')
    ap.add_argument('--offline', action='store_true', help='no PyPI lookups')
    args = ap.parse_args()

    py, js = python_rows(args.offline), js_rows()
    text = render(py, js)
    unknown = [r[0] for r in py + js if not r[2]]
    if args.check:
        with open(OUT) as f:
            same = f.read() == text
        print('up to date' if same else '%s is out of date' % os.path.relpath(OUT, ROOT))
        return 0 if same else 1
    with open(OUT, 'w') as f:
        f.write(text)
    print('wrote %s: %d Python, %d JavaScript' % (os.path.relpath(OUT, ROOT), len(py), len(js)))
    if unknown:
        print('licence unknown: ' + ', '.join(unknown), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
