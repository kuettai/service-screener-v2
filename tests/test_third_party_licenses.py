"""scripts/third_party_licenses.py: picks one short licence name, reads requirement
lines, and lists every Cloudscape UI production dependency. No network."""
import importlib.util
import json
import os

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
SCRIPT = os.path.join(ROOT, 'scripts', 'third_party_licenses.py')
_spec = importlib.util.spec_from_file_location('third_party_licenses', SCRIPT)
tpl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tpl)


@pytest.mark.parametrize('expression, classifiers, text, want', [
    ('MIT', ['License :: OSI Approved :: BSD License'], 'x', 'MIT'),
    (None, ['License :: OSI Approved :: BSD License', 'Topic :: X'], 'x', 'BSD License'),
    (None, [], 'Apache 2.0', 'Apache 2.0'),
    (None, [], 'Copyright (c) 2020\n\nPermission is hereby granted ...', ''),
    (None, [], None, ''),
])
def test_licence_name(expression, classifiers, text, want):
    assert tpl.licence_name(expression, classifiers, text) == want


def test_read_requirements(tmp_path, monkeypatch):
    (tmp_path / 'r.txt').write_text(
        '# comment\nboto3==1.2.3\nbs4 == 4.1  # why\nmcp>=1.28.0,<2\n-e .\n\n')
    monkeypatch.setattr(tpl, 'ROOT', str(tmp_path))
    assert list(tpl.read_requirements('r.txt')) == [
        ('boto3', '==1.2.3'), ('bs4', '==4.1'), ('mcp', '>=1.28.0,<2')]


def test_js_rows_cover_every_production_dependency():
    with open(tpl.PACKAGE_JSON) as f:
        deps = json.load(f)['dependencies']
    rows = tpl.js_rows()
    assert [r[0] for r in rows] == sorted(deps)
    assert all(r[2] for r in rows), 'a locked package has no licence field'


def test_requirement_files_exist():
    for path, _ in tpl.REQUIREMENTS:
        assert os.path.isfile(os.path.join(ROOT, path)), path
