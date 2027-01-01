"""IAM account checks report their findings with status -1.

Five IamAccount checks (unusedCustomerManagedPolicy,
iamUsersWithFederationAvailable, unnecessaryCustomPolicies,
missingPolicyConditions, missingPermissionsBoundaries) stored the number of
affected items as the status, e.g. [4, 'Role: a<br>...']. services/Reporter.py
reports only status -1, so those rows never reached the report, and with one
affected item the status was 1, which reads as a pass. They now store -1; the
value still lists the items.
"""
import os
import re
import sys
from unittest.mock import MagicMock

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

from services.iam.drivers.IamAccount import IamAccount  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")


def _account(policies):
    acc = IamAccount.__new__(IamAccount)
    acc.results = {}
    acc._customerPoliciesCache = policies
    acc.iamClient = MagicMock()
    acc._pages = lambda client, op, **kw: [{'Policies': policies}]
    return acc


@pytest.mark.parametrize('names', [['p1'], ['p1', 'p2', 'p3', 'p4']])
def test_unused_customer_managed_policy_fails(names):
    acc = _account([{'PolicyName': n, 'AttachmentCount': 0} for n in names])
    acc._checkUnusedCustomerManagedPolicy()
    assert acc.results['unusedCustomerManagedPolicy'] == [-1, '<br>'.join(names)]


@pytest.mark.parametrize('names', [['MyReadOnly'], ['a-readonly', 'b-poweruser', 'c-viewonly',
                                                    'd-securityaudit', 'e-read-only']])
def test_unnecessary_custom_policies_fails(names):
    acc = _account([{'PolicyName': n} for n in names])
    acc._checkUnnecessaryCustomPolicies()
    assert acc.results['unnecessaryCustomPolicies'] == [-1, '<br>'.join(names)]


def test_no_check_stores_a_count_as_status():
    """Guard: no driver writes self.results[...] = [len(...), ...]."""
    pattern = re.compile(r"self\.results\[[^\]]+\]\s*=\s*\[\s*len\(")
    bad = []
    for base, _, files in os.walk(os.path.join(ROOT, 'services')):
        for f in files:
            if f.endswith('.py'):
                path = os.path.join(base, f)
                with open(path, encoding='utf-8') as fh:
                    if pattern.search(fh.read()):
                        bad.append(os.path.relpath(path, ROOT))
    assert bad == []
