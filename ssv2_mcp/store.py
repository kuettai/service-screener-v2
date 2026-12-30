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

Every put also writes a dated snapshot, <service>.snapshots/<YYYYmmddTHHMMSSZ>.json:
the same record with passing rows cut to {} (the resource stays, so diff can
tell fixed from deleted). The last $SSV2_MCP_SNAPSHOTS (default 30, 0 = off)
are kept per service; diff_scans since=7d compares against them.
"""
import json
import os
import re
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
    try:
        _snapshot(path, rec, now, check)
    except OSError:
        pass                    # the scan is saved; a missed snapshot only narrows since
    return rec


# --- dated snapshots -------------------------------------------------------

SNAPSHOT_KEEP = 30
_STAMP = '%Y%m%dT%H%M%SZ'
_STAMP_RE = re.compile(r'^\d{8}T\d{6}Z\.json$')
_SINCE_RE = re.compile(r'^(\d{1,6})([mhdw])$')
_UNIT_S = {'m': 60, 'h': 3600, 'd': 86400, 'w': 604800}
MAX_SINCE_S = 3650 * 86400


def snapshot_keep() -> int:
    """$SSV2_MCP_SNAPSHOTS: how many snapshots to keep per service, 0 to 1000.
    Anything else falls back to the default."""
    raw = os.environ.get('SSV2_MCP_SNAPSHOTS', '')
    if raw.strip().isdigit() and int(raw) <= 1000:
        return int(raw)
    return SNAPSHOT_KEEP


def _snapdir(path: Path) -> Path:
    return path.with_name(path.name[:-len('.json')] + '.snapshots')


def _snapshot(path: Path, rec: dict, now: float, check=None):
    keep = snapshot_keep()
    if keep == 0:
        return
    d = _snapdir(path)
    slim = dict(rec)
    # Only failed rows matter to diff; a resource with none stays as {} so it still counts as there.
    slim['results'] = {rid: {k: v for k, v in rules.items()
                             if isinstance(v, (list, tuple)) and v and v[0] == -1}
                       for rid, rules in rec['results'].items() if isinstance(rules, dict)}
    slim['snapshot_at'] = iso(now)
    slim['snapshot_kind'] = 'check' if check else 'service'
    # A check scan replaces the newest snapshot when that one is also from a
    # check scan of the same UTC day (the record is merged, so the new one holds
    # its state too). Many quick check scans then cannot push older full-scan
    # snapshots out of the last N. shortcut: within that day, since= sees only
    # the latest check scan; keep each if finer drift is ever needed.
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime(_STAMP)
    files = _snapfiles(d)
    replace = None
    if check and files and files[-1].name[:8] == stamp[:8] and files[-1].name != stamp + '.json':
        last = _read(files[-1])
        if last and last.get('snapshot_kind') == 'check':
            replace = files[-1]
    # Same second: the later scan wins, which is the newer state anyway.
    _write(d / (stamp + '.json'), slim)
    if replace is not None:
        try:
            replace.unlink()
        except OSError:
            pass
    for old in _snapfiles(d)[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass


def _snapfiles(d: Path):
    if not d.is_dir():
        return []
    return sorted(f for f in d.iterdir() if _STAMP_RE.match(f.name))


def _stamp_epoch(f: Path) -> float:
    return datetime.strptime(f.name[:-5], _STAMP).replace(tzinfo=timezone.utc).timestamp()


def parse_since(value, now=None) -> float:
    """'7d', '24h', '30m', '2w' or an ISO date/time -> epoch. A date means its
    00:00 UTC; a time with no zone is UTC. Refused: anything else, the future,
    over 10 years back."""
    now = time.time() if now is None else now
    if not isinstance(value, str) or not value or len(value) > 40 or value.startswith('-'):
        raise validate.InputError(f'Invalid since: {value!r}. Use e.g. 7d, 24h, 30m, 2w or 2026-12-01.')
    v = value.strip()
    m = _SINCE_RE.match(v)
    if m:
        secs = int(m.group(1)) * _UNIT_S[m.group(2)]
        if secs == 0 or secs > MAX_SINCE_S:
            raise validate.InputError(f'since must be from 1m to 3650d, got {value!r}')
        return now - secs
    try:
        when = datetime.fromisoformat(v.replace('z', 'Z'))
    except ValueError:
        raise validate.InputError(f'Invalid since: {value!r}. Use e.g. 7d, 24h, 30m, 2w or 2026-12-01.')
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    t = when.timestamp()
    if t > now:
        raise validate.InputError(f'since {value!r} is in the future')
    if now - t > MAX_SINCE_S:
        raise validate.InputError(f'since {value!r} is more than 3650 days ago')
    return t


def snapshot_records(account, cutoff):
    """(records, oldest): for each region and service of the account, its newest
    snapshot taken at or before cutoff; and the oldest snapshot time of all."""
    root = home() / validate.account(account)
    out, oldest = [], None
    if not root.is_dir():
        return out, oldest
    for d in sorted(root.glob('*/*.snapshots')):
        files = _snapfiles(d)
        if not files:
            continue
        t0 = _stamp_epoch(files[0])
        oldest = t0 if oldest is None else min(oldest, t0)
        # Newest readable one at or before cutoff; a corrupt file is skipped.
        for f in reversed([f for f in files if _stamp_epoch(f) <= cutoff]):
            rec = _read(f)
            if rec and rec.get('account') == account:
                out.append(rec)
                break
    return out, oldest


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
