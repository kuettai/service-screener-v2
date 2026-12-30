"""Results store: ~/.ssv2/mcp/<account>/<region>/<service>.json.

One file per account, region and service, so a scan of one service never
touches the others and results add up across calls. Global services (iam,
cloudfront) use region 'GLOBAL', as the full report does. main.py never reads
or deletes this folder. $SSV2_MCP_HOME moves it (tests use it).

Record:
  {"schema": 1, "account", "region", "service",
   "scanned_at": ISO time of the last full-service scan or null,
   "check_times": {check (lower case): ISO time} for scans of single checks,
   "check_rules": {check (lower case): [rule keys (lower case) it covered]},
   "gone": [resources a single-check scan no longer returned; a full scan clears it],
   "duration_s", "resources": count, "errors": [str],
   "results": {resource: {rule: [status, value]}}}   # every status, passes too

The previous full record is kept as <service>.prev.json for diff_scans.
"""
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import validate

SCHEMA = 1


def home() -> Path:
    return Path(os.environ.get('SSV2_MCP_HOME') or '~/.ssv2/mcp').expanduser()


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def epoch(isotime) -> float | None:
    if not isotime:
        return None
    try:
        return datetime.strptime(isotime, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _path(account, region, service, prev=False) -> Path:
    # Every part is checked again here: none of them may become '..' or a flag.
    validate.account(account)
    validate.region(region, allow_global=True)
    validate.name(service, 'service')
    return home() / account / region / (f'{service}.prev.json' if prev else f'{service}.json')


def _read(path: Path):
    try:
        with open(path) as f:
            rec = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(rec, dict) or rec.get('schema') != SCHEMA or not isinstance(rec.get('results'), dict):
        return None
    return rec


def get(account, region, service, prev=False):
    return _read(_path(account, region, service, prev))


def _mkdirs(path: Path):
    """mkdir -p with 0700 on every folder it makes. mkdir(parents=True) gives
    the parents the umask mode (often 0755), so the account and region folder
    names would be readable by other users. Existing folders are left alone."""
    missing = []
    while not path.exists():
        missing.append(path)
        path = path.parent
    for d in reversed(missing):
        d.mkdir(mode=0o700, exist_ok=True)


def _write(path: Path, rec: dict):
    _mkdirs(path.parent)
    # Findings name real resources: owner-only files, written whole or not at all.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(rec, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def put(account, region, service, results, check=None, errors=(), duration=0.0, now=None):
    """Save one scan. A full-service scan replaces the record (the old one
    becomes .prev.json). A single-check scan replaces only that check's slice:
    the rows of the rules it covered, on every resource. A resource the scan did
    not return loses those rows (it no longer exists); rows of other rules stay."""
    now = time.time() if now is None else now
    path = _path(account, region, service)
    old = _read(path)
    results = {str(rid): dict(rules) for rid, rules in (results or {}).items() if isinstance(rules, dict)}
    if check is None:
        if old is not None and old.get('scanned_at'):
            _write(_path(account, region, service, prev=True), old)
        rec = {'schema': SCHEMA, 'account': account, 'region': region, 'service': service,
               'scanned_at': iso(now), 'check_times': {}, 'duration_s': round(duration, 2),
               'resources': len(results), 'errors': list(errors), 'results': results}
    else:
        key = check.lower()
        rec = old or {'schema': SCHEMA, 'account': account, 'region': region, 'service': service,
                      'scanned_at': None, 'check_times': {}, 'duration_s': 0, 'resources': 0,
                      'errors': [], 'results': {}}
        # The slice this scan covers: the check's own key, every key it wrote
        # (a driver method name writes other keys) and the keys it wrote last
        # time (so a key no resource writes any more is still cleared).
        checkRules = rec.get('check_rules') or {}
        covered = {key} | {k.lower() for rules in results.values() for k in rules} | set(checkRules.get(key, []))
        merged = {}
        for rid, rules in rec['results'].items():
            kept = {k: v for k, v in rules.items() if k.lower() not in covered}
            # A resource this scan did not return is gone: drop its covered
            # rows, keep the rows of checks that did not run.
            if kept or rid in results:
                merged[rid] = kept
        for rid, rules in results.items():
            merged.setdefault(rid, {}).update(rules)
        rec['results'] = merged
        # CheckRunner returns every resource the service lists, so one this
        # scan did not return is gone. Its other rows stay until a full scan,
        # but diff_scans must not call its covered findings fixed.
        rec['gone'] = sorted(set(merged) - set(results))
        rec['check_times'] = {**rec.get('check_times', {}), key: iso(now)}
        rec['check_rules'] = {**checkRules, key: sorted(covered)}
        rec['errors'] = list(errors) or rec.get('errors', [])
        rec['resources'] = len(merged)
    _write(path, rec)
    return rec


def age_seconds(rec, check=None, now=None):
    """Age of what the record says about `check` (None = the whole service).
    None when the record does not cover it."""
    now = time.time() if now is None else now
    times = [epoch(rec.get('scanned_at'))]
    if check:
        times.append(epoch((rec.get('check_times') or {}).get(check.lower())))
    times = [t for t in times if t]
    return now - max(times) if times else None


def records(account=None):
    """Every current record, or one account's."""
    root = home()
    if not root.is_dir():
        return []
    out = []
    accounts = [account] if account else sorted(p.name for p in root.iterdir()
                                                if p.is_dir() and validate.ACCOUNT_RE.match(p.name))
    for acct in accounts:
        adir = root / acct
        if not adir.is_dir():
            continue
        for rdir in sorted(adir.iterdir()):
            if not rdir.is_dir():
                continue
            for f in sorted(rdir.glob('*.json')):
                if f.name.endswith('.prev.json'):
                    continue
                rec = _read(f)
                if rec and rec.get('account') == acct:
                    out.append(rec)
    return out


def previous_records(account):
    root = home() / account
    if not root.is_dir():
        return []
    return [r for f in sorted(root.glob('*/*.prev.json')) if (r := _read(f))]


def accounts():
    root = home()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and validate.ACCOUNT_RE.match(p.name))
