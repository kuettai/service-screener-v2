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


## The setting each fix must make, with whitespace removed: (Terraform, CDK
## TypeScript, CDK Python). Checked against `terraform validate` (hashicorp/aws
## 6.75.0) and a local `cdk synth` (aws-cdk-lib 2.280.0) on 2026-12-30. Pinned so
## a flipped value or a renamed attribute fails here, not in a user's plan.
EXPECTED = {
    'ec2.tgwAutoAcceptSharedAttachments': (
        'auto_accept_shared_attachments="disable"', "autoAcceptSharedAttachments:'disable'",
        'auto_accept_shared_attachments="disable"'),
    'ecr.ecrScanOnPush': ('scan_on_push=true', 'imageScanOnPush:true', 'image_scan_on_push=True'),
    'firehose.firehoseSSEDisabled': (
        'server_side_encryption{enabled=true', 'encryption:firehose.StreamEncryption.awsOwnedKey()',
        'encryption=firehose.StreamEncryption.aws_owned_key()'),
    'kinesis.kinesisSSEDisabled': (
        'encryption_type="KMS"', 'encryption:kinesis.StreamEncryption.MANAGED',
        'encryption=kinesis.StreamEncryption.MANAGED'),
    'sns.snsEncryptionAtRest': ('kms_master_key_id="alias/aws/sns"', "'alias/aws/sns'", '"alias/aws/sns"'),
    'sqs.EncryptionAtRest': (
        'kms_master_key_id="alias/aws/sqs"', 'encryption:sqs.QueueEncryption.KMS_MANAGED',
        'encryption=sqs.QueueEncryption.KMS_MANAGED'),
    'acm.acmCertTransparencyDisabled': (
        'certificate_transparency_logging_preference="ENABLED"', 'transparencyLoggingEnabled:true',
        'transparency_logging_enabled=True'),
    'acm.pcaRevocationNotConfigured': (
        'ocsp_configuration{enabled=true}', 'ocspConfiguration:{enabled:true}',
        'OcspConfigurationProperty(enabled=True)'),
    'dms.dmsReplicationInstanceAutoMinorUpgradeDisabled': (
        'auto_minor_version_upgrade=true', 'autoMinorVersionUpgrade:true', 'auto_minor_version_upgrade=True'),
    'ec2.albDropInvalidHeaderDisabled': (
        'drop_invalid_header_fields=true', 'dropInvalidHeaderFields:true', 'drop_invalid_header_fields=True'),
    'ec2.albDesyncMitigation': (
        'desync_mitigation_mode="defensive"', 'desyncMitigationMode:elbv2.DesyncMitigationMode.DEFENSIVE',
        'desync_mitigation_mode=elbv2.DesyncMitigationMode.DEFENSIVE'),
    'kms.KeyRotationEnabled': ('enable_key_rotation=true', 'enableKeyRotation:true', 'enable_key_rotation=True'),
    'kms.RotationPeriodTooLong': (
        'rotation_period_in_days=365', 'rotationPeriod:Duration.days(365)', 'rotation_period=Duration.days(365)'),
    's3.ServerSideEncrypted': (
        'sse_algorithm="AES256"', 'encryption:s3.BucketEncryption.S3_MANAGED',
        'encryption=s3.BucketEncryption.S3_MANAGED'),
    's3.SSEWithKMS': (
        'sse_algorithm="aws:kms"', 'encryption:s3.BucketEncryption.KMS_MANAGED',
        'encryption=s3.BucketEncryption.KMS_MANAGED'),
    'cloudtrail.LogFileValidationEnabled': (
        'enable_log_file_validation=true', 'enableFileValidation:true', 'enable_file_validation=True'),
    'route53.route53HealthCheckSniDisabled': ('enable_sni=true', 'enableSNI:true', 'enable_sni=True'),
    'sns.snsSignatureVersionOld': ('signature_version=2', "signatureVersion:'2'", 'signature_version="2"'),
    'ec2.clientVpnConnectionLoggingDisabled': ('connection_log_options{enabled=true', 'logging:true', 'logging=True'),
}


def test_expected_covers_every_entry():
    assert set(EXPECTED) == set(IAC_DATA)


@pytest.mark.parametrize('key', sorted(IAC_DATA))
def test_fix_sets_the_expected_value(key):
    entry = IAC_DATA[key]
    tfWant, tsWant, pyWant = EXPECTED[key]
    squash = lambda s: re.sub(r'\s+', '', s)
    assert tfWant in squash(entry['terraform']['set']), (key, entry['terraform']['set'])
    assert tsWant in squash(entry['cdk']['typescript']), (key, entry['cdk']['typescript'])
    assert pyWant in squash(entry['cdk']['python']), (key, entry['cdk']['python'])


def test_unsafe_word_check_catches_them():
    for word in ('delete', 'Terminate', 'destroy', 'replace', 'rotate'):
        assert UNSAFE_RE.search('then ' + word + ' it')
    assert not UNSAFE_RE.search('enable_key_rotation = true')
