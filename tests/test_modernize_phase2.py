"""Modernize phase 2: the 'likely self-managed on EC2' checks (from security group
ingress ports) and Cost Optimization Hub savings on the Modernize page.

EC2 clients are real botocore clients wrapped by Stubber, pointed at an
unroutable loopback endpoint with dummy credentials: no request leaves the process.
"""
import json
import os

import botocore.session
import pytest
from botocore.stub import Stubber

from utils.Config import Config
from services.ec2.acctCache import acctKey
from services.ec2.drivers.Ec2Instance import Ec2Instance, SELF_MANAGED_PORTS, selfManagedPorts
from utils.CustomPage.Pages.Modernize.Modernize import buildPathways, loadPathways, resourceKey

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IID = 'i-0123456789abcdef0'


def _client():
    return botocore.session.get_session().create_client(
        'ec2', region_name='us-east-1', endpoint_url='https://127.0.0.1:1',
        aws_access_key_id='testing', aws_secret_access_key='testing')


@pytest.fixture(autouse=True)
def _account():
    Config.set('stsInfo', {'Account': '111111111111'})
    Config.set('__sharedMemo', None)
    Config.set(acctKey('ec2::allsgs::us-east-1'), None)
    yield
    Config.set('__sharedMemo', None)
    Config.set(acctKey('ec2::allsgs::us-east-1'), None)


def perm(lo, hi=None, proto='tcp', **src):
    p = {'IpProtocol': proto, 'IpRanges': src.get('IpRanges', [{'CidrIp': '10.0.0.0/16'}])}
    if proto != '-1':
        p['FromPort'] = lo
        p['ToPort'] = lo if hi is None else hi
    if 'UserIdGroupPairs' in src:
        p['UserIdGroupPairs'] = src['UserIdGroupPairs']
        p['IpRanges'] = []
    return p


def sg(gid, *perms):
    return {'GroupId': gid, 'GroupName': gid, 'IpPermissions': list(perms), 'IpPermissionsEgress': []}


# ------------------------------------------------------------ port mapping
def test_internal_ports_map_to_engines():
    hits = selfManagedPorts([sg('sg-1', perm(6379), perm(9092), perm(3306)),
                             sg('sg-2', perm(5432, UserIdGroupPairs=[{'GroupId': 'sg-app'}]))])
    assert hits['EC2LikelySelfManagedCache'] == ['Redis 6379 (sg-1)']
    assert hits['EC2LikelySelfManagedKafka'] == ['Kafka 9092 (sg-1)']
    # A rule from another security group (not a CIDR) still counts.
    assert hits['EC2LikelySelfManagedRelationalDB'] == ['MySQL 3306 (sg-1)', 'PostgreSQL 5432 (sg-2)']
    assert 'EC2LikelySelfManagedMongoDB' not in hits


def test_narrow_range_counts_wide_range_and_all_traffic_do_not():
    assert 'EC2LikelySelfManagedSearch' in selfManagedPorts([sg('sg-1', perm(9200, 9300))])
    assert selfManagedPorts([sg('sg-1', perm(0, 65535))]) == {}
    assert selfManagedPorts([sg('sg-1', perm(1024, 65535))]) == {}
    assert selfManagedPorts([sg('sg-1', perm(None, proto='-1'))]) == {}
    assert selfManagedPorts([sg('sg-1', perm(6379, proto='udp'))]) == {}
    assert selfManagedPorts([sg('sg-1', perm(22), perm(443))]) == {}
    assert selfManagedPorts(None) == {}


def test_every_engine_port_listed_in_the_brief():
    ports = {p for m in SELF_MANAGED_PORTS.values() for p in m}
    assert {6379, 9092, 9200, 9300, 3306, 5432, 1433, 1521, 27017, 5672} <= ports


# ------------------------------------------------------------ Ec2Instance checks
def _instance(**extra):
    data = {'InstanceId': IID, 'InstanceType': 'm5.large', 'State': {'Name': 'running'},
            'SecurityGroups': [{'GroupId': 'sg-1'}],
            'NetworkInterfaces': [{'Groups': [{'GroupId': 'sg-2'}]}]}
    data.update(extra)
    d = Ec2Instance.__new__(Ec2Instance)
    d.init()
    d.ec2InstanceData = data
    d.ec2Client = _client()
    return d


def test_checks_read_the_region_sg_cache():
    Config.set(acctKey('ec2::allsgs::us-east-1'), {'sg-1': sg('sg-1', perm(6379)), 'sg-2': sg('sg-2', perm(27017))})
    d = _instance()
    for check in SELF_MANAGED_PORTS:
        getattr(d, '_check' + check)()
    assert d.results == {
        'EC2LikelySelfManagedCache': [-1, 'Security group accepts Redis 6379 (sg-1)'],
        'EC2LikelySelfManagedMongoDB': [-1, 'Security group accepts MongoDB 27017 (sg-2)'],
    }


def test_checks_fall_back_to_describe_and_skip_unreadable_groups():
    d = _instance()
    with Stubber(d.ec2Client) as stub:
        stub.add_response('describe_security_groups', {'SecurityGroups': [sg('sg-1', perm(5672))]},
                          {'GroupIds': ['sg-1']})
        stub.add_client_error('describe_security_groups', 'InvalidGroup.NotFound', expected_params={'GroupIds': ['sg-2']})
        d._checkEC2LikelySelfManagedRabbitMQ()
        d._checkEC2LikelySelfManagedCache()   # memoized: no second describe
    assert d.results == {'EC2LikelySelfManagedRabbitMQ': [-1, 'Security group accepts RabbitMQ 5672 (sg-1)']}


def test_terminated_instances_are_skipped():
    Config.set(acctKey('ec2::allsgs::us-east-1'), {'sg-1': sg('sg-1', perm(6379))})
    d = _instance(State={'Name': 'terminated'})
    d._checkEC2LikelySelfManagedCache()
    assert d.results == {}


def test_reporter_and_pathways_cover_every_self_managed_check():
    with open(os.path.join(ROOT, 'services', 'ec2', 'ec2.reporter.json'), encoding='utf-8') as f:
        rep = json.load(f)
    methods = {m[6:].lower() for m in dir(Ec2Instance) if m.startswith('_check')}
    track = {t['id']: t for t in loadPathways()['tracks']}['managed']
    rules = {p['rule'] for p in track['pathways']}
    for check in SELF_MANAGED_PORTS:
        assert check in rep and rep[check]['criticality'] == 'I'
        assert check.lower() in methods   # --rules filter matches the method name
        assert check in rules
    assert all(p.get('likely') is True for p in track['pathways'])


# ------------------------------------------------------------ COH savings
def row(check, resource, service='EC2', status='New'):
    return {'service': service, 'Region': 'us-east-1', 'Check': check, 'Type': 'Cost',
            'ResourceID': resource, 'Severity': 'Low', 'Status': status}


def rec(rid, amount, *resources):
    return {'id': rid, 'source': 'coh', 'monthly_savings': amount,
            'affected_resources': [{'id': r, 'arn': r} for r in resources]}


MODEL = {'tracks': [
    {'id': 'graviton', 'name': 'Graviton', 'pathways': [
        {'id': 'ec2-g', 'name': 'EC2 to Graviton', 'service': 'ec2', 'rule': 'EC2Graviton', 'target': 'G', 'why': 'w'},
        {'id': 'ec2-n', 'name': 'EC2 new gen', 'service': 'ec2', 'rule': 'EC2NewGen', 'target': 'N', 'why': 'w'}]},
    {'id': 'managed', 'name': 'Managed', 'pathways': [
        {'id': 'cache', 'name': 'Redis', 'service': 'ec2', 'rule': 'EC2LikelySelfManagedCache', 'likely': True,
         'target': 'ElastiCache', 'why': 'w'}]},
]}


def _pathways(result):
    return {p['id']: p for t in result['tracks'] for p in t['pathways']}


def test_resource_key_normalises_ids():
    assert resourceKey('EC2::i-1') == 'i-1'
    assert resourceKey('arn:aws:ec2:us-east-1:111111111111:instance/i-1') == 'i-1'
    assert resourceKey('i-1') == 'i-1'
    assert resourceKey(None) == ''


def test_savings_match_resources_and_count_each_recommendation_once():
    findings = [row('EC2Graviton', 'EC2::i-1'), row('EC2Graviton', 'EC2::i-2'),
                row('EC2NewGen', 'EC2::i-1'), row('EC2LikelySelfManagedCache', 'EC2::i-3'),
                row('EC2Graviton', 'EC2::i-9', status='Suppressed')]
    coh = {'recommendations': [
        rec('r1', 40.0, 'arn:aws:ec2:us-east-1:111111111111:instance/i-1'),
        rec('r2', 10.5, 'i-2'),
        rec('r3', 7.25, 'i-3'),
        rec('r9', 99.0, 'i-9'),        # only a suppressed row: not counted
        rec('r0', 0, 'i-1'),           # no savings: ignored
        {'id': 'sp', 'monthly_savings': 500.0, 'affected_resources': []},   # Savings Plan: no resource
    ]}
    result = buildPathways(findings, MODEL, coh)
    p = _pathways(result)
    assert p['ec2-g']['savings'] == 50.5
    assert p['ec2-n']['savings'] == 40.0
    assert p['cache']['savings'] == 7.25 and p['cache']['likely'] is True
    tracks = {t['id']: t for t in result['tracks']}
    assert tracks['graviton']['savings'] == 50.5   # r1 is on two pathways, counted once
    assert tracks['managed']['savings'] == 7.25
    assert result['savings'] == 57.75


@pytest.mark.parametrize('coh', [None, {}, {'recommendations': []}, {'error': 'x'}, 'junk',
                                 {'recommendations': ['junk', {'monthly_savings': 'NaN'}, None]},
                                 {'recommendations': [rec('r1', 5.0, 'i-other')]}])
def test_no_or_unmatched_coh_data_adds_no_savings_keys(coh):
    result = buildPathways([row('EC2Graviton', 'EC2::i-1')], MODEL, coh)
    assert 'savings' not in result
    assert all('savings' not in t for t in result['tracks'])
    assert _pathways(result)['ec2-g'] == {'id': 'ec2-g', 'name': 'EC2 to Graviton', 'service': 'EC2',
                                          'check': 'EC2Graviton', 'count': 1, 'target': 'G', 'why': 'w'}


def test_output_generator_passes_coh_to_modernize():
    from utils.OutputGenerator import OutputGenerator
    og = OutputGenerator.__new__(OutputGenerator)
    data = og._extract_modernize({'findings': [row('EC2Graviton', 'EC2::i-1')]},
                                 {'recommendations': [rec('r1', 12.0, 'i-1')]})
    assert _pathways(data)['ec2-graviton']['savings'] == 12.0
    assert data['savings'] == 12.0
