"""load_report: read a full main.py report from local disk (never from AWS).

Takes an api-full.json file, a report folder (aws/<account>/ or adminlte/aws/),
or an output.zip. Reports are held in memory for this server start, by id.
"""
import json
import os
import time
import zipfile
from pathlib import Path

from . import repo_root, results, validate

MAX_BYTES = 512 * 1024 * 1024
_loaded = {}            # id -> {'view', 'path', 'loaded_at'}


class ReportError(ValueError):
    pass


def _candidates(path: Path):
    if path.is_file():
        # Only report files: a client cannot make the server parse any JSON
        # file the user can read (token caches and the like).
        if path.name != 'api-full.json' and not (path.suffix.lower() == '.zip' and zipfile.is_zipfile(path)):
            raise ReportError(f'{path} is not a report: pass an api-full.json, a report folder or an output.zip.')
        return [path]
    found = []
    for pattern in ('api-full.json', '*/api-full.json', 'aws/*/api-full.json', 'adminlte/aws/*/api-full.json'):
        found += sorted(path.glob(pattern))
    return [p for p in dict.fromkeys(found) if p.is_file()]


def _read_json(raw):
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        raise ReportError(f'Not valid JSON: {e}')
    if not isinstance(data, dict):
        raise ReportError('Not an api-full.json report (top level is not an object).')
    return data


def _load_file(path: Path):
    if path.stat().st_size > MAX_BYTES:
        raise ReportError(f'{path} is larger than {MAX_BYTES // (1024 * 1024)} MB.')
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.endswith('/api-full.json') or n == 'api-full.json']
            if len(names) != 1:
                raise ReportError(f'{path} holds {len(names)} api-full.json files: {names[:10]}. '
                                  'Unzip it and pass one account folder.')
            info = z.getinfo(names[0])
            if info.file_size > MAX_BYTES:
                raise ReportError('api-full.json in the zip is too large.')
            return _read_json(z.read(info)), f'{path}!{names[0]}'
    with open(path, 'rb') as f:
        return _read_json(f.read()), str(path)


def load(path=None):
    """Load one report; return its summary. With no path, the clone's own
    adminlte/aws/<account>/api-full.json (when exactly one is there)."""
    base = Path(path).expanduser() if path else repo_root() / 'adminlte' / 'aws'
    if path is not None and (not isinstance(path, str) or path.startswith('-')):
        raise ReportError(f'Invalid path: {path!r}')
    if not base.exists():
        raise ReportError(f'Not found: {base}')
    cands = _candidates(base.resolve())
    if not cands:
        raise ReportError(f'No api-full.json under {base}.')
    if len(cands) > 1:
        raise ReportError(f'{len(cands)} reports under {base}; pass one of: '
                          + ', '.join(str(c) for c in cands[:20]))
    data, where = _load_file(cands[0])
    acct = (data.get('__metadata') or {}).get('accountId') if isinstance(data.get('__metadata'), dict) else None
    if acct is not None and not validate.ACCOUNT_RE.match(str(acct)):
        raise ReportError(f'Report has an invalid account ID: {acct!r}')
    mtime = os.path.getmtime(cands[0])
    from .store import iso
    view = results.view_from_report(data, source=None, scanned_at=iso(mtime), age=time.time() - mtime)
    rid = f'report-{len(_loaded) + 1}'
    view.source = rid
    for r in view.rows:
        r['source'] = rid
    _loaded[rid] = {'view': view, 'path': where, 'loaded_at': iso(time.time())}
    return describe(rid)


def describe(rid):
    entry = _loaded[rid]
    v = entry['view']
    return {'report_id': rid, 'path': entry['path'], 'account': v.account,
            'file_time': v.coverage[0]['scanned_at'] if v.coverage else None,
            'services': v.services(), 'frameworks': sorted(v.frameworks),
            'total_findings': len(v.rows)}


def get(rid):
    if rid not in _loaded:
        raise ReportError(f'Unknown report id {rid!r}. Loaded: {sorted(_loaded)}. Call load_report first.')
    return _loaded[rid]['view']


def loaded():
    return [describe(r) for r in sorted(_loaded)]
