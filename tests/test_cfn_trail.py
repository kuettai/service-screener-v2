"""CfnTrail.createStack: the audit trail marker stack main.py makes per account.
A name that already exists gets a new name; other errors exit as before."""
import os
import sys

import botocore.exceptions
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from utils.CfnTrail import CfnTrail  # noqa: E402


def _err(code):
    return botocore.exceptions.ClientError({'Error': {'Code': code, 'Message': code}}, 'CreateStack')


class FakeCfn:
    """Raises the queued errors in turn, then creates."""
    def __init__(self, errors=()):
        self.errors = list(errors)
        self.calls = []
        self.created = []

    def create_stack(self, StackName, TemplateBody):
        self.calls.append((StackName, TemplateBody))
        if self.errors:
            raise self.errors.pop(0)
        self.created.append(StackName)


def _trail(cfn, desc=None):
    t = CfnTrail()
    t.cfClient = cfn
    t.additionalDesc = desc
    return t


def test_name_clash_retries_with_a_new_name():
    cfn = FakeCfn([_err('AlreadyExistsException')])
    t = _trail(cfn)
    t.createStack()
    names = [n for n, _ in cfn.calls]
    assert len(names) == 2 and names[0] != names[1]
    assert cfn.created == [names[1]] == [t.getStackName()]
    assert all(n.startswith('ssv2-') and len(n) == 17 for n in names)
    # Same template every try.
    assert cfn.calls[0][1] == cfn.calls[1][1]
    assert "Description: '[aws-gh-ss-v2] Service Screener V2" in cfn.calls[0][1]


def test_mpeid_stays_in_the_description_after_a_retry():
    cfn = FakeCfn([_err('AlreadyExistsException')])
    _trail(cfn, ' --mpeid:abc').createStack()
    assert "Service Screener V2 --mpeid:abc'" in cfn.calls[1][1]


def test_no_free_name_after_max_tries_exits():
    cfn = FakeCfn([_err('AlreadyExistsException')] * CfnTrail.MAX_TRIES)
    with pytest.raises(SystemExit) as e:
        _trail(cfn).createStack()
    assert 'No free CloudFormation stack name' in str(e.value.code)
    assert len(cfn.calls) == CfnTrail.MAX_TRIES
    assert len({n for n, _ in cfn.calls}) == CfnTrail.MAX_TRIES


def test_other_errors_still_exit_with_the_permission_hint():
    cfn = FakeCfn([_err('AccessDenied')])
    with pytest.raises(SystemExit) as e:
        _trail(cfn).createStack()
    assert 'cloudformation:CreateStack' in str(e.value.code)
    assert len(cfn.calls) == 1
