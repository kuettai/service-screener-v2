"""_prefetchAll must not crash when a default policy version has no Document.

Seen on the AWS Emulator after the full e2e seed: GetAccountAuthorizationDetails
returned a default version without 'Document', and the whole scan died with
KeyError. Such ARNs are left out of the map so callers use get_policy_version.
"""
from services.iam.Iam import Iam


class _Paginator:
    def __init__(self, page):
        self._page = page

    def paginate(self):
        return [self._page]


class _Client:
    def __init__(self, page):
        self._page = page

    def get_paginator(self, name):
        assert name == 'get_account_authorization_details'
        return _Paginator(self._page)


def test_default_version_without_document_is_skipped():
    doc = {'Version': '2012-10-17', 'Statement': []}
    page = {'Policies': [
        {'Arn': 'arn:aws:iam::aws:policy/NoDoc',
         'PolicyVersionList': [{'VersionId': 'v1', 'IsDefaultVersion': True}]},
        {'Arn': 'arn:aws:iam::000000000000:policy/WithDoc',
         'PolicyVersionList': [{'VersionId': 'v1', 'IsDefaultVersion': False, 'Document': {}},
                               {'VersionId': 'v2', 'IsDefaultVersion': True, 'Document': doc}]},
    ]}
    iam = object.__new__(Iam)
    iam._authDetails = None
    iam.iamClient = _Client(page)

    iam._prefetchAll()

    assert iam._policyDocumentMap == {'arn:aws:iam::000000000000:policy/WithDoc': doc}
