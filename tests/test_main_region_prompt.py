"""main.py calls AwsRegionSelector methods with arguments they accept.

Without --regions, main.py called prompt_for_region(flag), but
prompt_for_region() takes no arguments, so the CLI raised TypeError
instead of asking for regions.
"""
import ast
import inspect
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from utils.AwsRegionSelector import AwsRegionSelector  # noqa: E402


def _selector_calls():
    with open(os.path.join(REPO, 'utils', 'ScanRunner.py'), encoding='utf-8') as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == 'AwsRegionSelector'):
            yield node


def test_main_calls_region_selector_with_valid_arguments():
    calls = list(_selector_calls())
    assert any(c.func.attr == 'prompt_for_region' for c in calls)
    for call in calls:
        sig = inspect.signature(getattr(AwsRegionSelector, call.func.attr))
        args = [None] * len(call.args)
        kwargs = {k.arg: None for k in call.keywords}
        sig.bind(*args, **kwargs)  # TypeError here is the bug


def test_prompt_for_region_returns_the_chosen_regions(monkeypatch):
    monkeypatch.setattr(AwsRegionSelector, 'get_all_enabled_regions',
                        staticmethod(lambda minimal=False: ['us-east-1', 'eu-west-1']))
    monkeypatch.setattr('builtins.input', lambda prompt='': 'us-east-1, eu-west-1')
    assert AwsRegionSelector.prompt_for_region() == 'us-east-1,eu-west-1'


# --regions ALL with no input (closed stdin: cron, CI, `< /dev/null`) used to
# end in an EOFError traceback at the confirm prompt. It now exits 2 with one
# clear error line, like an ArguParser usage error, before any AWS call.
def _noInput(prompt=''):
    raise EOFError


def test_regions_all_without_input_exits_2(monkeypatch, capsys):
    from unittest.mock import MagicMock
    from utils.Config import Config
    from utils import ScanRunner
    Config.init()
    session = MagicMock(name='ssBoto')
    Config.set('ssBoto', session)
    monkeypatch.setattr('builtins.input', _noInput)
    try:
        with pytest.raises(SystemExit) as e:
            ScanRunner.resolveScope({'regions': 'ALL', 'services': 'iam'}, False, False)
    finally:
        Config.init()
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert 'error: no input for the prompt above' in err and '--regions' in err
    session.client.assert_not_called()


def test_region_prompt_without_input_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(AwsRegionSelector, 'get_all_enabled_regions',
                        staticmethod(lambda minimal=False: ['us-east-1']))
    monkeypatch.setattr('builtins.input', _noInput)
    with pytest.raises(SystemExit) as e:
        AwsRegionSelector.prompt_for_region()
    assert e.value.code == 2
    assert 'error: no input for the prompt above' in capsys.readouterr().err


def test_regions_all_confirm_yes_still_lists_regions(monkeypatch):
    from unittest.mock import MagicMock
    from utils.Config import Config
    Config.init()
    session = MagicMock(name='ssBoto')
    session.client.return_value.list_regions.return_value = {'Regions': [{'RegionName': 'us-east-1'}]}
    Config.set('ssBoto', session)
    monkeypatch.setattr('builtins.input', lambda prompt='': 'y')
    try:
        assert AwsRegionSelector.get_all_enabled_regions() == ['us-east-1']
    finally:
        Config.init()
