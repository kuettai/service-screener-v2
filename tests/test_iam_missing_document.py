"""IamRole._adminLevelPolicies and IamAccount._getPolicyDocument must skip a
managed policy whose version has no Document (seen on the AWS Emulator),
instead of raising KeyError and losing the whole check. Same fix as
IamCommon.evaluateManagePolicy (tests/test_iam_prefetch_document.py)."""
from services.iam.drivers.IamAccount import IamAccount
from services.iam.drivers.IamRole import IamRole

_NODOC = 'arn:aws:iam::aws:policy/NoDoc'
_ADMIN = 'arn:aws:iam::000000000000:policy/StarStar'
_ADMIN_DOC = {'Version': '2012-10-17',
              'Statement': [{'Effect': 'Allow', 'Action': '*', 'Resource': '*'}]}
_VERSIONS = {_NODOC: {'VersionId': 'v1', 'IsDefaultVersion': True},
             _ADMIN: {'VersionId': 'v1', 'IsDefaultVersion': True, 'Document': _ADMIN_DOC}}


def _role():
    r = object.__new__(IamRole)
    r.results = {}
    r._policyDocumentMap = {}
    r.role = {'RoleName': 'app', 'RolePolicyList': [], 'AttachedManagedPolicies': [
        {'PolicyName': 'NoDoc', 'PolicyArn': _NODOC},
        {'PolicyName': 'StarStar', 'PolicyArn': _ADMIN}]}
    r._iamPolicy = lambda arn: {'Policy': {'DefaultVersionId': 'v1'}}
    r._iamPolicyVersion = lambda arn, ver: {'PolicyVersion': _VERSIONS[arn]}
    return r


def test_role_admin_level_policies_skips_policy_without_document():
    found, errors = _role()._adminLevelPolicies()
    assert found == ['StarStar']
    assert errors == []


def test_role_admin_level_policies_skips_missing_policy_version():
    r = _role()
    r._iamPolicyVersion = lambda arn, ver: {} if arn == _NODOC else {'PolicyVersion': _VERSIONS[arn]}
    assert r._adminLevelPolicies() == (['StarStar'], [])


_SENSITIVE = 'arn:aws:iam::000000000000:policy/MakeUsers'
_VERSIONS[_SENSITIVE] = {'VersionId': 'v1', 'IsDefaultVersion': True, 'Document': {
    'Version': '2012-10-17',
    'Statement': [{'Effect': 'Allow', 'Action': 'iam:CreateUser', 'Resource': '*'}]}}


def _account():
    a = object.__new__(IamAccount)
    a.results = {}
    a._policyDocumentMap = {}
    a._policyDocumentsCache = {}
    a._iamPolicyVersion = lambda arn, ver: {'PolicyVersion': _VERSIONS[arn]}
    return a


def test_account_get_policy_document_returns_none_and_does_not_cache():
    a = _account()
    assert a._getPolicyDocument(_NODOC, 'v1') is None
    assert a._policyDocumentsCache == {}
    assert a._getPolicyDocument(_ADMIN, 'v1') == _ADMIN_DOC
    assert a._policyDocumentsCache == {_ADMIN + ':v1': _ADMIN_DOC}


def test_account_missing_policy_conditions_skips_policy_without_document():
    a = _account()
    a._customerPoliciesCache = [
        {'PolicyName': 'NoDoc', 'Arn': _NODOC, 'DefaultVersionId': 'v1'},
        {'PolicyName': 'MakeUsers', 'Arn': _SENSITIVE, 'DefaultVersionId': 'v1'}]
    a._checkMissingPolicyConditions()
    assert a.results['missingPolicyConditions'][1].startswith('MakeUsers:')
    assert 'NoDoc' not in a.results['missingPolicyConditions'][1]
