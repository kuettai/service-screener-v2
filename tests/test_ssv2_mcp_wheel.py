"""The stand-alone ssv2-mcp wheel: what setup.py bundles, and where repo_root() looks.

scripts/check-wheel.sh builds the wheel and runs it with no clone (and one
scan on the AWS Emulator); these are the fast checks behind it.
"""
import os
import runpy
import sys
import types

import pytest

import ssv2_mcp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _setup(monkeypatch, dist=None):
    """Run setup.py with setup() captured instead of called. A stub setuptools:
    Python 3.12+ venvs have none, and setup.py only needs these names."""
    got = {}
    st = types.ModuleType('setuptools')
    st.setup = lambda **kw: got.update(kw)
    st.find_packages = lambda: ['ssv2_mcp']
    bp = types.ModuleType('setuptools.command.build_py')
    bp.build_py = type('build_py', (), {})
    monkeypatch.setitem(sys.modules, 'setuptools', st)
    monkeypatch.setitem(sys.modules, 'setuptools.command', types.ModuleType('setuptools.command'))
    monkeypatch.setitem(sys.modules, 'setuptools.command.build_py', bp)
    if dist is None:
        monkeypatch.delenv('SSV2_MCP_DIST', raising=False)
    else:
        monkeypatch.setenv('SSV2_MCP_DIST', dist)
    ns = runpy.run_path(os.path.join(ROOT, 'setup.py'))
    return ns, got


def test_bundle_has_the_scan_code_and_no_seeds_or_tests(monkeypatch):
    ns, _ = _setup(monkeypatch)
    rels = {str(rel) for _, rel in ns['bundle_files'](ROOT)}
    for need in ('Screener.py', 'constants.py', 'info.json', 'services/general.reporter.json',
                 'utils/scan_groups.json', 'utils/CheckRunner.py', 'frameworks/Framework.py'):
        assert need in rels
    reporters = {os.path.relpath(os.path.join(d, f), ROOT)
                 for d, _, fs in os.walk(os.path.join(ROOT, 'services')) for f in fs
                 if f.endswith('.reporter.json')}
    assert reporters <= rels
    parts = [r.split(os.sep) for r in rels]
    assert not [r for r, p in zip(rels, parts) if 'simulation' in p or 'tests' in p]
    assert all(r.endswith(('.py', '.json')) for r in rels)


def test_clone_build_keeps_its_name_and_mcp_as_extra(monkeypatch):
    _, got = _setup(monkeypatch)
    assert got['name'] == 'ServiceScreenerV2'
    assert 'boto3==1.45.5' in got['install_requires']
    assert not [r for r in got['install_requires'] if r.startswith(('mcp', 'hypothesis', 'beautifulsoup4', '-e'))]
    assert got['extras_require'] == {'mcp': ['mcp>=1.28.0,<2']}


def test_json_next_to_the_server_code_ships(monkeypatch):
    # setup.py has no include_package_data, so without this a new
    # ssv2_mcp/<name>.json would be left out of the wheel.
    _, got = _setup(monkeypatch, '1')
    assert '*.json' in got['package_data']['ssv2_mcp']


def test_build_starts_from_an_empty_build_lib(monkeypatch, tmp_path):
    ns, _ = _setup(monkeypatch, '1')
    stale = tmp_path / 'lib' / 'ssv2_mcp' / 'deleted_since.py'
    stale.parent.mkdir(parents=True)
    stale.write_text('')
    cmd = ns['BuildPyWithChecks'].__new__(ns['BuildPyWithChecks'])
    cmd.build_lib = str(tmp_path / 'lib')
    cmd.editable_mode = False
    monkeypatch.setattr(ns['build_py'], 'run', lambda self: None, raising=False)
    monkeypatch.setattr(ns['shutil'], 'copyfile', lambda *a: None)
    cmd.run()
    assert not stale.exists()


def test_version_line_names_the_wheel_version(monkeypatch):
    import importlib.metadata as md
    from ssv2_mcp import cli
    monkeypatch.setattr(md, 'version', lambda name: '9.9.9' if name == 'ssv2-mcp' else '0')
    assert cli.version_line() == f'ssv2-mcp {ssv2_mcp.__version__} (wheel 9.9.9)'

    def missing(name):
        raise md.PackageNotFoundError(name)
    monkeypatch.setattr(md, 'version', missing)
    assert cli.version_line() == f'ssv2-mcp {ssv2_mcp.__version__}'


def test_mcp_dist_build_needs_mcp(monkeypatch):
    ns, got = _setup(monkeypatch, '1')
    assert got['name'] == 'ssv2-mcp'
    assert ns['MCP_PIN'] in got['install_requires']
    assert 'botocore==1.45.5' in got['install_requires']


def _fake_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / 'Screener.py').write_text('')
    (path / 'services').mkdir(exist_ok=True)
    return path


@pytest.fixture
def no_clone(tmp_path, monkeypatch):
    """ssv2_mcp as if installed from a wheel: its parent is not a clone."""
    pkg = tmp_path / 'site-packages' / 'ssv2_mcp'
    pkg.mkdir(parents=True)
    monkeypatch.setattr(ssv2_mcp, '_PKG_DIR', pkg)
    monkeypatch.setattr(ssv2_mcp, 'BUNDLED', pkg / '_repo')
    monkeypatch.delenv('SSV2_HOME', raising=False)
    return pkg


def test_repo_root_in_a_clone_is_the_clone():
    assert ssv2_mcp.repo_root() == ssv2_mcp._PKG_DIR.parent


def test_repo_root_without_clone_or_bundle_fails(no_clone):
    with pytest.raises(RuntimeError, match='SSV2_HOME'):
        ssv2_mcp.repo_root()


def test_repo_root_uses_the_bundle(no_clone):
    bundled = _fake_repo(no_clone / '_repo')
    assert ssv2_mcp.repo_root() == bundled


def test_ssv2_home_wins_over_the_bundle(no_clone, tmp_path, monkeypatch):
    _fake_repo(no_clone / '_repo')
    home = _fake_repo(tmp_path / 'clone')
    monkeypatch.setenv('SSV2_HOME', str(home))
    assert ssv2_mcp.repo_root() == home.resolve()
