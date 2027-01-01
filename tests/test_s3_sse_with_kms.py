"""S3 SSEWithKMS fails buckets that do not use SSE-KMS.

_checkEncrypted used to write SSEWithKMS = [1, 'On'] when the default
encryption was NOT KMS, so the rule never flagged a bucket (the report keeps
only status -1 rows). SSE-S3 or no default encryption now fails; SSE-KMS and
DSSE-KMS leave no SSEWithKMS row, as before.
"""
import os
import sys
from unittest.mock import MagicMock

import botocore.exceptions
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from services.s3.drivers.S3Bucket import S3Bucket  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")


def _bucket(algorithm):
    client = MagicMock()
    if algorithm is None:
        client.get_bucket_encryption.side_effect = botocore.exceptions.ClientError(
            {'Error': {'Code': 'ServerSideEncryptionConfigurationNotFoundError', 'Message': 'x'}},
            'GetBucketEncryption')
    else:
        client.get_bucket_encryption.return_value = {'ServerSideEncryptionConfiguration': {
            'Rules': [{'ApplyServerSideEncryptionByDefault': {'SSEAlgorithm': algorithm}}]}}
    b = S3Bucket('b', client)
    b._checkEncrypted()
    return b.results


def test_sse_s3_bucket_fails():
    r = _bucket('AES256')
    assert r['SSEWithKMS'] == [-1, 'Off']
    assert r['ServerSideEncrypted'] == [1, 'On']


def test_unencrypted_bucket_fails():
    r = _bucket(None)
    assert r['SSEWithKMS'] == [-1, 'Off']
    assert r['ServerSideEncrypted'] == [-1, 'Off']


@pytest.mark.parametrize('algorithm', ['aws:kms', 'aws:kms:dsse'])
def test_kms_bucket_passes(algorithm):
    r = _bucket(algorithm)
    assert 'SSEWithKMS' not in r
    assert r['ServerSideEncrypted'] == [1, 'On']
