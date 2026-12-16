"""ApiGatewayRest._checkStage: ExecutionLogging and EncryptionAtRest.

Before the fix, `value != 'INFO' or 'ERROR'` was always true, so every
method setting raised ExecutionLogging, and every stage with caching on
raised EncryptionAtRest even when cacheDataEncrypted was true.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

from utils.Config import Config  # noqa: E402
from services.apigateway.drivers.ApiGatewayRest import ApiGatewayRest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_scan():
    Config.init()
    yield
    Config.init()


def _run(methodSettings):
    client = MagicMock()
    client.get_stages.return_value = {'item': [{
        'stageName': 'prod',
        'methodSettings': methodSettings,
        'tracingEnabled': True,
        'clientCertificateId': 'cert',
        'webAclArn': 'arn:aws:wafv2:us-east-1:111122223333:regional/webacl/a/b',
    }]}
    d = ApiGatewayRest({'id': 'abc123', 'name': 'api'}, client)
    d._checkStage()
    return d.results


@pytest.mark.parametrize('level', ['INFO', 'ERROR'])
def test_logging_info_or_error_not_flagged(level):
    r = _run({'*/*': {'loggingLevel': level, 'cachingEnabled': False}})
    assert 'ExecutionLogging' not in r


@pytest.mark.parametrize('settings', [
    {'*/*': {'loggingLevel': 'OFF'}},
    {'*/*': {'metricsEnabled': True}},  # no loggingLevel at all
    {},  # no method settings
])
def test_logging_off_flagged(settings):
    r = _run(settings)
    assert r['ExecutionLogging'][0] == -1


def test_one_method_off_flags_stage():
    r = _run({'*/*': {'loggingLevel': 'INFO'}, 'res/GET': {'loggingLevel': 'OFF'}})
    assert r['ExecutionLogging'][0] == -1


def test_cache_encrypted_not_flagged():
    r = _run({'*/*': {'loggingLevel': 'INFO', 'cachingEnabled': True, 'cacheDataEncrypted': True}})
    assert 'EncryptionAtRest' not in r
    assert r['CachingEnabled'][0] == 1


def test_cache_unencrypted_flagged():
    r = _run({'*/*': {'loggingLevel': 'INFO', 'cachingEnabled': True, 'cacheDataEncrypted': False}})
    assert r['EncryptionAtRest'][0] == -1


def test_cache_off_no_encryption_finding():
    r = _run({'*/*': {'loggingLevel': 'INFO', 'cachingEnabled': False, 'cacheDataEncrypted': False}})
    assert 'EncryptionAtRest' not in r
