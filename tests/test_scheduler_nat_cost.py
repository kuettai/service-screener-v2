"""Scheduler NAT mode cost: deploy.sh asks before adding a config, and stops with no
terminal unless SSV2_CONFIRM_NAT_COST=yes. Default and SUBNET_IDS modes never ask.

deploy.sh runs against the stub `aws` from test_scheduler_config_lists.py. No AWS calls.
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))

from test_scheduler_config_lists import DEPLOY, STUB_AWS  # noqa: E402

PROMPT = 'Continue? (y/N)'
WARNING = 'NAT mode (SSV2_NETWORK=nat) costs about $36/month in us-east-1'


def _env(tmp_path, **env):
    (tmp_path / 'aws').write_text(STUB_AWS)
    (tmp_path / 'aws').chmod(0o755)
    run_env = {'PATH': '%s:%s' % (tmp_path, os.environ['PATH']),
               'PUT_ITEM_OUT': str(tmp_path / 'item.json'),
               'NAME': 'cfg', 'FREQUENCY': 'cron(1 9 * * ? *)', 'CROSSACCOUNTS': '',
               'REGIONS': 'us-east-1', 'SERVICES': 'ec2', 'EMAIL_LIST': 'a@example.com'}
    run_env.update(env)
    return run_env


def _run_no_tty(tmp_path, **env):
    if shutil.which('bash') is None:
        pytest.skip('needs bash')
    proc = subprocess.run(['bash', DEPLOY], env=_env(tmp_path, **env), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60, cwd=tmp_path)
    return proc.returncode, proc.stdout + proc.stderr


def _run_tty(tmp_path, answer, **env):
    """Run deploy.sh with a pseudo-terminal on stdin and type `answer`."""
    pty = pytest.importorskip('pty')
    if shutil.which('bash') is None:
        pytest.skip('needs bash')
    primary, secondary = pty.openpty()
    try:
        os.write(primary, answer.encode())
        proc = subprocess.run(['bash', DEPLOY], env=_env(tmp_path, **env), stdin=secondary,
                              capture_output=True, text=True, timeout=60, cwd=tmp_path)
    finally:
        os.close(secondary)
        os.close(primary)
    return proc.returncode, proc.stdout + proc.stderr


def _inserted(tmp_path):
    return (tmp_path / 'item.json').exists()


# `read` drops spaces around the answer, so " y " counts as y
@pytest.mark.parametrize('answer', ['y\n', 'Y\n', ' y \n'])
def test_nat_yes_continues(tmp_path, answer):
    rc, out = _run_tty(tmp_path, answer, SSV2_NETWORK='nat')
    assert rc == 0, out
    assert WARNING in out and PROMPT in out
    assert _inserted(tmp_path)


@pytest.mark.parametrize('answer', ['n\n', 'N\n', '\n', 'yes\n', 'yy\n', 'x\n'])
def test_nat_anything_else_stops_with_no_changes(tmp_path, answer):
    rc, out = _run_tty(tmp_path, answer, SSV2_NETWORK='nat')
    assert rc != 0
    assert PROMPT in out and 'Stopped. No changes made.' in out
    assert not _inserted(tmp_path)


def test_nat_no_tty_stops(tmp_path):
    rc, out = _run_no_tty(tmp_path, SSV2_NETWORK='nat')
    assert rc != 0
    assert WARNING in out
    assert 'Set SSV2_CONFIRM_NAT_COST=yes to continue' in out
    assert PROMPT not in out
    assert not _inserted(tmp_path)


@pytest.mark.parametrize('mode', ['NAT', ' nat '])
def test_nat_read_like_the_stack(tmp_path, mode):
    # The stack trims and lowercases SSV2_NETWORK, so deploy.sh must too
    rc, out = _run_no_tty(tmp_path, SSV2_NETWORK=mode)
    assert rc != 0 and WARNING in out
    assert not _inserted(tmp_path)


def test_nat_opt_in_skips_prompt(tmp_path):
    rc, out = _run_no_tty(tmp_path, SSV2_NETWORK='nat', SSV2_CONFIRM_NAT_COST='yes')
    assert rc == 0, out
    assert WARNING in out and 'SSV2_CONFIRM_NAT_COST=yes: continuing.' in out
    assert PROMPT not in out
    assert _inserted(tmp_path)


@pytest.mark.parametrize('value', ['YES', 'y', '1', 'true'])
def test_nat_opt_in_needs_exact_yes(tmp_path, value):
    rc, out = _run_no_tty(tmp_path, SSV2_NETWORK='nat', SSV2_CONFIRM_NAT_COST=value)
    assert rc != 0
    assert not _inserted(tmp_path)


@pytest.mark.parametrize('env', [{}, {'SSV2_NETWORK': 'public'},
                                 {'SUBNET_IDS': 'subnet-0123456789abcdef0', 'VPC_ID': 'vpc-0123'}])
def test_other_modes_never_prompt(tmp_path, env):
    rc, out = _run_no_tty(tmp_path, **env)
    assert rc == 0, out
    assert PROMPT not in out and 'NAT mode' not in out
    assert _inserted(tmp_path)
