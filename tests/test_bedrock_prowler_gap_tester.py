"""Tester additions for lane L4 (Bedrock / SageMaker Prowler gaps):
- get_prompt / get_flow responses keep metadata only, no prompt template text;
- list calls in regions where the API is missing are skipped quietly;
- no lane code calls an API that reads object, log or model content.
Stubber only; no network calls.
"""
import os
import re
import sys
from datetime import datetime, timezone

import boto3
import botocore.exceptions
import pytest
from botocore.stub import Stubber

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

from services.bedrock.Bedrock import Bedrock  # noqa: E402
from services.bedrock.drivers.BedrockFlow import BedrockFlow  # noqa: E402
from services.bedrock.drivers.BedrockPrompt import BedrockPrompt  # noqa: E402

ACCT = '111122223333'
REGION = 'us-east-1'
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
P1ARN = f'arn:aws:bedrock:{REGION}:{ACCT}:prompt/PROMPT0001'
F1ARN = f'arn:aws:bedrock:{REGION}:{ACCT}:flow/FLOW000001'
ROLE = f'arn:aws:iam::{ACCT}:role/flow-role'
KEY = f'arn:aws:kms:{REGION}:{ACCT}:key/1234abcd-12ab-34cd-56ef-1234567890ab'
SECRET_TEXT = 'TOP-SECRET-PROMPT-TEXT {{question}}'


class _NoDel(Bedrock):
    def __del__(self):   # Service.__del__ writes scan output; not wanted in unit tests
        pass


def _svc():
    s = _NoDel.__new__(_NoDel)
    s.region = REGION
    kw = dict(region_name=REGION, aws_access_key_id='x', aws_secret_access_key='x')
    s.bedrockClient = boto3.client('bedrock', **kw)
    s.agentClient = boto3.client('bedrock-agent', **kw)
    return s


def _inlinePromptNode(name, guardrail=None):
    prompt = {'sourceConfiguration': {'inline': {
        'templateType': 'TEXT', 'modelId': 'anthropic.claude-3-haiku-20240307-v1:0',
        'templateConfiguration': {'text': {'text': SECRET_TEXT}}}}}
    if guardrail:
        prompt['guardrailConfiguration'] = {'guardrailIdentifier': guardrail, 'guardrailVersion': '1'}
    return {'name': name, 'type': 'Prompt', 'configuration': {'prompt': prompt}}


def _collect(flowNodes):
    s = _svc()
    st = Stubber(s.agentClient)
    st.add_response('list_prompts', {'promptSummaries': [
        {'name': 'p1', 'id': 'PROMPT0001', 'arn': P1ARN, 'version': 'DRAFT',
         'createdAt': NOW, 'updatedAt': NOW}]}, {})
    st.add_response('get_prompt', {
        'name': 'p1', 'id': 'PROMPT0001', 'arn': P1ARN, 'version': 'DRAFT',
        'customerEncryptionKeyArn': KEY, 'createdAt': NOW, 'updatedAt': NOW,
        'variants': [{'name': 'v1', 'templateType': 'TEXT',
                      'templateConfiguration': {'text': {'text': SECRET_TEXT}}}]},
        {'promptIdentifier': 'PROMPT0001'})
    st.add_response('list_flows', {'flowSummaries': [
        {'name': 'f1', 'id': 'FLOW000001', 'arn': F1ARN, 'status': 'Prepared',
         'createdAt': NOW, 'updatedAt': NOW, 'version': 'DRAFT'}]}, {})
    st.add_response('get_flow', {
        'name': 'f1', 'id': 'FLOW000001', 'arn': F1ARN, 'status': 'Prepared',
        'executionRoleArn': ROLE, 'createdAt': NOW, 'updatedAt': NOW, 'version': 'DRAFT',
        'definition': {'nodes': flowNodes}}, {'flowIdentifier': 'FLOW000001'})
    res = {'prompts': None, 'flows': []}
    with st:
        s._collectPromptsAndFlows(res)
        st.assert_no_pending_responses()
    return res


def test_prompt_detail_keeps_no_template_text():
    res = _collect([_inlinePromptNode('ask', 'gr1abc2def3')])
    p = res['prompts'][0]
    assert 'variants' not in p and SECRET_TEXT not in repr(p)
    assert p['customerEncryptionKeyArn'] == KEY
    assert BedrockPrompt(p).results == {} and _run(BedrockPrompt(p), '_checkBedrockPromptNoCMK')[0] == 1


def test_flow_detail_keeps_no_template_text_and_rule_still_works():
    loop = {'name': 'loop', 'type': 'Loop',
            'configuration': {'loop': {'definition': {'nodes': [_inlinePromptNode('inner')]}}}}
    res = _collect([_inlinePromptNode('ask', 'gr1abc2def3'), loop])
    flow = res['flows'][0]
    assert SECRET_TEXT not in repr(flow) and 'executionRoleArn' not in flow
    status, msg = _run(BedrockFlow(flow), '_checkBedrockFlowNodeNoGuardrail')
    assert status == -1 and 'inner (Prompt)' in msg and 'ask (Prompt)' not in msg


def test_flow_with_inline_guardrailed_prompt_is_clean_after_stripping():
    res = _collect([_inlinePromptNode('ask', 'gr1abc2def3')])
    assert _run(BedrockFlow(res['flows'][0]), '_checkBedrockFlowNodeNoGuardrail')[0] == 1


def _run(driver, method):
    getattr(driver, method)()
    key = method[len('_check'):]
    return driver.results.get(key[0].lower() + key[1:])


# ---------------------------------------------------------------------- #
# Region / API not available: skipped quietly
# ---------------------------------------------------------------------- #
class _Paginator:
    def __init__(self, exc):
        self.exc = exc

    def paginate(self, **_):
        raise self.exc


class _FailingClient:
    def __init__(self, exc):
        self.exc = exc

    def get_paginator(self, _op):
        return _Paginator(self.exc)


@pytest.mark.parametrize('exc', [
    botocore.exceptions.EndpointConnectionError(endpoint_url='https://bedrock-agent.ap-east-2.amazonaws.com'),
    botocore.exceptions.ClientError({'Error': {'Code': 'ValidationException', 'Message': 'x'}}, 'ListFlows'),
    botocore.exceptions.ClientError({'Error': {'Code': 'UnknownOperationException', 'Message': 'x'}}, 'ListFlows'),
    botocore.exceptions.ClientError({'Error': {'Code': 'AccessDeniedException', 'Message': 'x'}}, 'ListFlows'),
])
def test_list_unavailable_is_quiet(exc, capsys):
    s = _svc()
    s.agentClient = s.bedrockClient = _FailingClient(exc)
    res = {'prompts': None, 'flows': [], 'customModels': [], 'importedModels': [], 'invocationJobs': []}
    s._collectPromptsAndFlows(res)
    s._collectModelsAndJobs(res)
    assert res['prompts'] is None and res['flows'] == [] and res['customModels'] == []
    assert res['invocationJobs'] == []
    assert capsys.readouterr().out == ''


# ---------------------------------------------------------------------- #
# Static guard: lane code never calls content-reading APIs
# ---------------------------------------------------------------------- #
CONTENT_OPS = {
    'get_object', 'select_object_content', 'get_log_events', 'filter_log_events', 'start_query',
    'get_query_results', 'start_live_tail', 'invoke_model', 'invoke_model_with_response_stream',
    'converse', 'converse_stream', 'invoke_agent', 'invoke_flow', 'retrieve', 'retrieve_and_generate',
    'get_model_invocation_job_output', 'get_secret_value', 'get_parameter', 'get_parameters',
}


def _laneSources():
    for svc in ('bedrock', 'sagemaker'):
        base = os.path.join(ROOT, 'services', svc)
        for dirpath, _, files in os.walk(base):
            for f in files:
                if f.endswith('.py'):
                    yield os.path.join(dirpath, f)


def test_no_content_reading_api_calls():
    hits = []
    for path in _laneSources():
        with open(path) as fh:
            src = fh.read()
        calls = set(re.findall(r"\.([a-z_]+)\(", src)) | set(re.findall(r"get_paginator\('([a-z_]+)'\)", src))
        bad = calls & CONTENT_OPS
        if bad:
            hits.append((os.path.relpath(path, ROOT), sorted(bad)))
    assert hits == []
