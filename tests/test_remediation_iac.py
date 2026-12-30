"""ssv2_mcp/remediation_iac.json: Terraform and CDK property fixes per rule.

Each key is `<service>.<Rule>`: the service folder under services/ and a rule in
its reporter.json. Each entry names the property to set, not a whole resource:
the Terraform resource type and attribute(s), the CDK construct with its
TypeScript and Python prop names, a note and the AWS doc. The data is text
only; nothing runs it.
"""
import glob
import json
import os
import re

import pytest

from utils.RemediationResolver import PLACEHOLDER_RE

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IAC = os.path.join(REPO, 'ssv2_mcp', 'remediation_iac.json')

## Words that mean a fix could remove or swap a resource or its secrets.
UNSAFE_RE = re.compile(r'\b(delete|deletes|deleting|terminate|terminates|destroy|destroys|'
                       r'replace|replaces|replacement|rotate|rotates)\b', re.IGNORECASE)
## Any {Name} token, the way RemediationResolver spells its placeholders.
BRACE_RE = re.compile(r'\{([A-Za-z]+)\}')


def loadIac():
    with open(IAC) as f:
        return json.load(f)


def loadRules():
    rules = {}
    for path in glob.glob(os.path.join(REPO, 'services', '*', '*.reporter.json')):
        service = os.path.basename(os.path.dirname(path))
        with open(path) as f:
            for rule, meta in json.load(f).items():
                rules['{}.{}'.format(service, rule)] = meta
    return rules


def texts(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from texts(v)
    elif isinstance(value, str):
        yield value


IAC_DATA = loadIac()
RULES = loadRules()


def test_file_has_entries():
    assert 15 <= len(IAC_DATA) <= 30


@pytest.mark.parametrize('key', sorted(IAC_DATA))
def test_key_is_a_real_rule_with_cli_remediation(key):
    assert key in RULES, '{} is not a rule in any services/*/*.reporter.json'.format(key)
    meta = RULES[key]
    assert meta.get('remediation'), '{} has no CLI remediation to pair with'.format(key)
    assert meta.get('category') == 'S'
    assert str(meta.get('downtime')) == '0'
    assert meta.get('remediation_risk') == 'low'


@pytest.mark.parametrize('key', sorted(IAC_DATA))
def test_entry_shape(key):
    entry = IAC_DATA[key]
    tf = entry.get('terraform') or {}
    cdk = entry.get('cdk') or {}
    assert re.fullmatch(r'aws_[a-z0-9_]+', tf.get('resource', '')), tf
    assert tf.get('set', '').strip()
    assert tf.get('doc', '').startswith('https://registry.terraform.io/providers/hashicorp/aws/')
    assert tf['doc'].endswith('/' + tf['resource'][len('aws_'):])
    assert re.fullmatch(r'aws_[a-z0-9]+\.[A-Za-z0-9]+', cdk.get('construct', '')), cdk
    assert cdk.get('typescript', '').strip() and cdk.get('python', '').strip()
    assert cdk.get('doc', '') == (
        'https://docs.aws.amazon.com/cdk/api/v2/docs/aws-cdk-lib.' + cdk['construct'] + '.html')
    assert entry.get('note', '').strip() and '\n' not in entry['note']
    assert entry.get('doc', '').startswith('https://docs.aws.amazon.com/')


@pytest.mark.parametrize('key', sorted(IAC_DATA))
def test_placeholders_are_the_resolver_set(key):
    for text in texts(IAC_DATA[key]):
        for match in BRACE_RE.finditer(text):
            assert PLACEHOLDER_RE.fullmatch(match.group(0)), (key, match.group(0))


@pytest.mark.parametrize('key', sorted(IAC_DATA))
def test_no_unsafe_words(key):
    ## Doc URLs are skipped: AWS's own page names (kms .../rotate-keys.html) are
    ## not fix text.
    for text in texts(IAC_DATA[key]):
        if text.startswith('https://'):
            continue
        assert not UNSAFE_RE.search(text), (key, text)


def test_unsafe_word_check_catches_them():
    for word in ('delete', 'Terminate', 'destroy', 'replace', 'rotate'):
        assert UNSAFE_RE.search('then ' + word + ' it')
    assert not UNSAFE_RE.search('enable_key_rotation = true')
