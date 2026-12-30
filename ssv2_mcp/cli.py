"""ssv2-mcp: run the server (default), print client configs, or check the setup.

  ssv2-mcp                         run the stdio server
  ssv2-mcp install <client>        print the config for kiro, claude-desktop,
                                   claude-code, q-cli or cursor (writes nothing)
  ssv2-mcp doctor                  check Python, mcp, the clone, the store
"""
import argparse
import json
import os
import shlex
import shutil
import sys
from pathlib import Path

from . import __version__, validate

SERVER_NAME = 'service-screener'


def version_line():
    """The server version, plus the wheel's own version (setup.py `version=`)
    when the stand-alone ssv2-mcp wheel is installed: the two differ."""
    import importlib.metadata as md
    try:
        return f'ssv2-mcp {__version__} (wheel {md.version("ssv2-mcp")})'
    except md.PackageNotFoundError:
        return f'ssv2-mcp {__version__}'

CLIENTS = {
    'kiro': ['~/.kiro/settings/mcp.json (all workspaces)', '.kiro/settings/mcp.json (one workspace)'],
    'claude-desktop': ['macOS: ~/Library/Application Support/Claude/claude_desktop_config.json',
                       'Windows: %APPDATA%\\Claude\\claude_desktop_config.json',
                       'Linux: ~/.config/Claude/claude_desktop_config.json'],
    'claude-code': ['run the command below, or put the JSON in .mcp.json in the project'],
    'q-cli': ['an agent file in ~/.aws/amazonq/cli-agents/<agent>.json (key mcpServers)'],
    'cursor': ['~/.cursor/mcp.json (global)', '.cursor/mcp.json (project)'],
}


def launch_command():
    """(command, args) that start this server from any folder, as absolute paths."""
    # abspath, not resolve: keep a tool manager's stable bin link (uv tool, pipx).
    script = Path(os.path.abspath(sys.argv[0])) if sys.argv and sys.argv[0] else None
    if script and script.name in ('ssv2-mcp', 'ssv2-mcp.exe') and script.is_file():
        return str(script), []
    found = shutil.which('ssv2-mcp', path=str(Path(sys.executable).parent))
    if found:
        return os.path.abspath(found), []
    return sys.executable, ['-m', 'ssv2_mcp']


def client_config(client, profile=None, region=None):
    cmd, args = launch_command()
    env = {}
    if profile:
        env['AWS_PROFILE'] = validate.profile(profile)
    if region:
        env['AWS_DEFAULT_REGION'] = validate.region(region)
    entry = {'command': cmd, 'args': args}
    if client == 'cursor':
        entry = {'type': 'stdio', **entry}
    if env:
        entry['env'] = env
    text = json.dumps({'mcpServers': {SERVER_NAME: entry}}, indent=2)
    out = {'client': client, 'where': CLIENTS[client], 'json': text}
    if client == 'claude-code':
        parts = ['claude', 'mcp', 'add']
        if env:
            parts += ['--env'] + [f'{k}={v}' for k, v in env.items()]
        parts += ['--transport', 'stdio', SERVER_NAME, '--', cmd] + args
        out['command'] = ' '.join(shlex.quote(p) for p in parts)
    return out


def doctor():
    ok = True
    print(version_line())
    print(f'python {sys.version.split()[0]}', '(ok)' if sys.version_info >= (3, 13) else '(needs 3.13+)')
    ok &= sys.version_info >= (3, 13)
    try:
        import importlib.metadata as md
        v = md.version('mcp')
        good = v.split('.')[0] == '1'
        print(f'mcp {v}', '(ok)' if good else '(needs mcp>=1.28,<2)')
        ok &= good
    except Exception:
        print('mcp not installed: pip install "mcp>=1.28.0,<2"')
        ok = False
    try:
        from . import BUNDLED, repo_root
        root = repo_root()
        print(f'checks {root} (bundled in the wheel, ok)' if root == BUNDLED else f'clone {root} (ok)')
    except RuntimeError as e:
        print(e)
        ok = False
    from . import store
    print(f'store {store.home()}')
    try:
        import boto3
        print(f"region {boto3.session.Session().region_name or 'not set (pass regions to scan)'}")
    except Exception as e:
        print(f'boto3: {e}')
        ok = False
    if os.environ.get('AWS_ENDPOINT_URL'):
        print(f"AWS_ENDPOINT_URL is set: {os.environ['AWS_ENDPOINT_URL']}")
    print('OK' if ok else 'PROBLEMS FOUND')
    return 0 if ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog='ssv2-mcp', description='Service Screener MCP server (stdio).')
    p.add_argument('--version', action='version', version=version_line())
    sub = p.add_subparsers(dest='cmd')
    sub.add_parser('serve', help='run the stdio server (default)')
    ins = sub.add_parser('install', help='print the config for an MCP client; writes nothing')
    ins.add_argument('client', choices=sorted(CLIENTS))
    ins.add_argument('--profile', help='AWS profile the server should use')
    ins.add_argument('--region', help='default AWS region')
    sub.add_parser('doctor', help='check the setup')
    a = p.parse_args(argv)

    if a.cmd == 'install':
        try:
            cfg = client_config(a.client, a.profile, a.region)
        except validate.InputError as e:
            p.error(str(e))
        print(f'# {a.client}: add this to')
        for w in cfg['where']:
            print(f'#   {w}')
        if 'command' in cfg:
            print(cfg['command'])
        print(cfg['json'])
        return 0
    if a.cmd == 'doctor':
        from . import bootstrap
        try:
            bootstrap()
        except RuntimeError:
            pass
        return doctor()

    from . import bootstrap
    bootstrap()
    import asyncio
    from .server import serve
    asyncio.run(serve())
    return 0


if __name__ == '__main__':
    sys.exit(main())
