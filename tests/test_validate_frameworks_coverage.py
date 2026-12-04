"""scripts/validate_frameworks.py coverage check: a check that no framework maps
and frameworks/not_mappable.json does not explain is a warning, never a failure."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    'validate_frameworks', ROOT / 'scripts' / 'validate_frameworks.py')
vf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vf)


def test_repo_has_no_unexplained_unmapped_checks():
    assert vf.unmappedRuleWarnings(vf.loadCheckUniverse()) == []


def test_new_unmapped_check_warns_and_does_not_fail(monkeypatch, capsys):
    real = vf.loadCheckUniverse
    monkeypatch.setattr(vf, 'loadCheckUniverse',
                        lambda: {**real(), 'demo': {'brandNewRule'}})
    monkeypatch.setattr('sys.argv', ['validate_frameworks.py'])
    assert vf.main() == 0
    assert "'demo.brandNewRule' is not mapped in any framework" in capsys.readouterr().out


def test_stale_not_mappable_entries_warn(tmp_path, monkeypatch):
    path = tmp_path / 'not_mappable.json'
    path.write_text(json.dumps({'demo.gone': 'r', 'demo.mapped': 'r'}))
    monkeypatch.setattr(vf, 'NOT_MAPPABLE_PATH', path)
    monkeypatch.setattr(vf, 'collectMappedEntries', lambda: {'demo.mapped'})
    warnings = vf.unmappedRuleWarnings({'demo': {'mapped'}})
    assert any("'demo.gone'" in w and 'not a check any more' in w for w in warnings)
    assert any("'demo.mapped' is mapped now" in w for w in warnings)
