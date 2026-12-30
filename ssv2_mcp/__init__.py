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


def _is_repo(path):
    return (path / 'Screener.py').is_file() and (path / 'services').is_dir()


def repo_root() -> Path:
    """The Service Screener clone this server runs from.

    The parent of this package when it lives in a clone (editable install or a
    run from the repo), else $SSV2_HOME. A wheel built from git has no
    services/ folder, so it needs SSV2_HOME."""
    if _is_repo(_PKG_DIR.parent):
        return _PKG_DIR.parent
    home = os.environ.get('SSV2_HOME')
    if home and _is_repo(Path(home).expanduser().resolve()):
        return Path(home).expanduser().resolve()
    raise RuntimeError(
        'Cannot find the Service Screener code. Install ssv2-mcp from a clone '
        "(pip install -e '<clone>[mcp]'), or set SSV2_HOME to the clone.")


def bootstrap() -> Path:
    """Make the repo's modules importable. constants.ROOT_DIR is the working
    directory at import time, so the server works from the repo root, as
    main.py does."""
    root = repo_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    os.chdir(root)
    return root
