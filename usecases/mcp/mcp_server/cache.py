"""
Cache manager for Service Screener scan results.

Reads from (first hit wins):
  - adminlte/aws/{account_id}/api-full.json  (final report of a full main.py run)
  - __fork/<service>.json                     (per-service results of the last run,
                                               written before the report is built)

Both are returned in the api-full.json shape:
  data[service]["detail"][region][resource][rule] =
      {criticality, shortDesc, __categoryMain, value}

Returns cache age metadata so the AI client can decide freshness.
"""

import json
import re
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

# Repo root of service-screener-v2 (this file is usecases/mcp/mcp_server/cache.py)
BASE_DIR = Path(__file__).resolve().parents[3]
FORK_DIR = BASE_DIR / "__fork"
ADMINLTE_DIR = BASE_DIR / "adminlte" / "aws"
SERVICES_DIR = BASE_DIR / "services"

# The repo root holds utils/ForkResults.py, the one reader of __fork/.
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
from utils import ForkResults  # noqa: E402

# Status of a rule row in __fork/<svc>.json: [status, value]. services/Reporter.py
# reports only -1 (failed) rows; api-full.json holds no other status.
FAIL = -1

ACCOUNT_ID_RE = re.compile(r"^\d{12}$")


def valid_account_id(account_id) -> bool:
    """A 12-digit AWS account ID. Anything else must never become a path."""
    return isinstance(account_id, str) and bool(ACCOUNT_ID_RE.match(account_id))


@lru_cache(maxsize=None)
def reporter_config(service: str) -> dict:
    """
    Rule metadata for one service, as services/Reporter.py loads it:
    services/<folder>/<service>.reporter.json merged with general.reporter.json.
    The folder is '<service>_' for Python keywords (lambda_). Missing or bad files give {}.
    """
    folder = SERVICES_DIR / f"{service}_"
    if not folder.is_dir():
        folder = SERVICES_DIR / service
    config = {}
    for path in (folder / f"{service}.reporter.json", SERVICES_DIR / "general.reporter.json"):
        try:
            with open(path) as f:
                loaded = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(loaded, dict):
            config = {**config, **loaded}
    return config


def fork_to_detail(service: str, fork_results: dict) -> dict:
    """
    Turn one __fork/<svc>.json ({region: {resource: {rule: [status, value]}}}) into
    the api-full.json "detail" shape, keeping failed rows only, with the same
    metadata services/Reporter.getDetailAttributeByKey adds. Suppressions are not
    applied: they are read only during a full run.
    """
    config = reporter_config(service)
    detail = {}
    if not isinstance(fork_results, dict):
        return detail
    for region, resources in fork_results.items():
        if not isinstance(resources, dict):
            continue
        for resource_id, rules in resources.items():
            if not isinstance(rules, dict):
                continue
            for rule, row in rules.items():
                if not isinstance(row, (list, tuple)) or not row or row[0] != FAIL:
                    continue
                meta = config.get(rule, {})
                category = meta.get("category") or meta.get("__categoryMain") or ""
                detail.setdefault(region, {}).setdefault(resource_id, {})[rule] = {
                    "criticality": meta.get("criticality"),
                    "shortDesc": meta.get("shortDesc"),
                    "__categoryMain": category[:1] or None,
                    "value": row[1] if len(row) > 1 else None,
                }
    return detail


class CacheManager:
    def get_scan_results(self, account_id: str = None) -> dict | None:
        """
        Get cached scan results.

        With account_id: only adminlte/aws/{account_id}/api-full.json. A missing
        file is None, never another account's results. An ID that is not 12
        digits is None.
        Without account_id: the first account folder's api-full.json, else the
        __fork/ results of the last run.

        Returns None if no cache exists.
        """
        if account_id:
            if not valid_account_id(account_id):
                return None
            native_path = ADMINLTE_DIR / account_id / "api-full.json"
            if native_path.exists():
                return self._load_with_metadata(native_path)
            return None

        if ADMINLTE_DIR.exists():
            for entry in sorted(ADMINLTE_DIR.iterdir()):
                # Account folders are 12-digit IDs; skip 'res' and other folders.
                if entry.is_dir() and valid_account_id(entry.name):
                    api_file = entry / "api-full.json"
                    loaded = self._load_with_metadata(api_file) if api_file.exists() else None
                    if loaded:
                        return loaded

        if FORK_DIR.exists():
            return self._load_from_fork()

        return None

    def get_cache_age_seconds(self, account_id: str = None) -> float | None:
        """Age of the results get_scan_results() would return, or None if none."""
        cached = self.get_scan_results(account_id)
        return cached["age_seconds"] if cached else None

    def _load_with_metadata(self, path: Path) -> dict | None:
        """Load JSON and attach cache metadata. A corrupt or half-written file is None."""
        try:
            with open(path) as f:
                data = json.load(f)
            mtime = path.stat().st_mtime
        except (OSError, json.JSONDecodeError):
            return None

        return {
            "source": str(path),
            "scanned_at": datetime.fromtimestamp(mtime, timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            "age_seconds": time.time() - mtime,
            "data": data
        }

    def _load_from_fork(self) -> dict | None:
        """Load the last run's per-service results from __fork/, as api-full.json detail."""
        results = {}
        mtimes = []
        for service in ForkResults.completedServices(FORK_DIR):
            path = Path(ForkResults.path(service, 'results', FORK_DIR))
            try:
                raw = ForkResults.load(service, 'results', FORK_DIR)
                mtimes.append(path.stat().st_mtime)
            except (json.JSONDecodeError, OSError):
                # A file still being written, or corrupt: leave it out.
                continue
            results[service] = {"detail": fork_to_detail(service, raw)}

        if not results:
            return None

        mtime = max(mtimes)
        return {
            "source": str(FORK_DIR),
            "scanned_at": datetime.fromtimestamp(mtime, timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            "age_seconds": time.time() - mtime,
            "data": results
        }

    def has_cache(self, account_id: str = None) -> bool:
        """Check if any scan results exist."""
        return self.get_scan_results(account_id) is not None


# Singleton
cache_manager = CacheManager()
