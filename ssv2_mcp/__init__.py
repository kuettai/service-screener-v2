"""Service Screener MCP server, stage 2 (``ssv2-mcp``).

Scans one service at a time in-process (utils/CheckRunner), keeps the results
in ~/.ssv2/mcp/<account>/<region>/<service>.json and answers from them. The old
server in usecases/mcp/mcp_server/ still works; see README.md here.
"""
import os
import sys
from pathlib import Path

__version__ = '2.0.0'

_PKG_DIR = Path(__file__).resolve().parent
BUNDLED = _PKG_DIR / '_repo'


def _is_repo(path):
    return (path / 'Screener.py').is_file() and (path / 'services').is_dir()


def repo_root() -> Path:
    """The Service Screener code this server runs.

    The parent of this package when it lives in a clone (editable install or a
    run from the repo), else $SSV2_HOME, else the copy a wheel carries in
    ssv2_mcp/_repo/ (setup.py bundles it; `uvx ssv2-mcp` needs no clone)."""
    if _is_repo(_PKG_DIR.parent):
        return _PKG_DIR.parent
    home = os.environ.get('SSV2_HOME')
    if home and _is_repo(Path(home).expanduser().resolve()):
        return Path(home).expanduser().resolve()
    if _is_repo(BUNDLED):
        return BUNDLED
    raise RuntimeError(
        'Cannot find the Service Screener code. Install ssv2-mcp from a clone '
        "(pip install -e '<clone>[mcp]'), or set SSV2_HOME to the clone.")


def bootstrap() -> Path:
    """Make the repo's modules importable. constants.ROOT_DIR is the working
    directory at import time, so the server works from the repo root, as
    main.py does. The bundled copy sits in site-packages, which may be read
    only, so its caches go under the store home instead."""
    root = repo_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    os.chdir(root)
    if root == BUNDLED:
        import constants as _C
        from . import store
        work = store.home() / '_work'
        _C.CACHE_DIR = str(work / '.cache')
        _C.TA_CACHE_DIR = _C.CACHE_DIR + '/ta'
        _C.COH_CACHE_DIR = _C.CACHE_DIR + '/coh'
        _C.IAM_ROLE_CACHE_DIR = _C.CACHE_DIR + '/iam_role'
        _C.FORK_DIR = str(work / '__fork')
        _C.API_JSON = _C.FORK_DIR + '/api.json'
    return root
