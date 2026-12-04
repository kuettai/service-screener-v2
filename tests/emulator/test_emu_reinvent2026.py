"""Flag -> fix -> re-run tests for the re:Invent 2026 rule updates the AWS Emulator
can drive (emulator 1.0.1016, boto3 >= 1.44.17).

Not here, and why (covered by tests/test_stub_reinvent2026.py):
- Athena DuckDB: botocore 1.44.17 moved Athena to the rest-json protocol and
  emulator 1.0.1016 still expects awsJson (x-amz-target), so every Athena call
  fails with SerializationException.
- Glue 6.1: the emulator rejects GlueVersion 6.1 ("is invalid"); 6.0 is used.
- bedrockNoAiBudget: the gate reads AWS/Bedrock Invocations, which only real
  Bedrock traffic produces.
- EBSMultiAZCandidate: needs an instance with a data volume attached; the stub
  tests pin the root / Auto Scaling / multi-attach paths.
"""
from tests.emulator.conftest import assertFlagFixCycle, REGION


def test_s3_bucket_default_storage_class(emu, uid):
    s3 = emu.client('s3')
    bucket = f'ss-dsc-{uid}'
    s3.create_bucket(Bucket=bucket)
    try:
        def misconfigure():
            s3.put_object(Bucket=bucket, Key='a.txt', Body=b'a', StorageClass='STANDARD')

        def fix():
            s3.put_bucket_default_storage_class(
                Bucket=bucket, DefaultStorageClassConfiguration={'DefaultStorageClass': 'INTELLIGENT_TIERING'})

        assertFlagFixCycle(emu, 's3', 'ObjectsInIntelligentTier', bucket, misconfigure, fix)
    finally:
        try:
            s3.delete_object(Bucket=bucket, Key='a.txt')
        except Exception:
            pass
        s3.delete_bucket(Bucket=bucket)


def _volume(ec2, uid, **kw):
    vid = ec2.create_volume(AvailabilityZone=f'{REGION}a', TagSpecifications=[
        {'ResourceType': 'volume', 'Tags': [{'Key': 'ss-test', 'Value': uid}]}], **kw)['VolumeId']
    ec2.get_waiter('volume_available').wait(VolumeIds=[vid])
    return vid


def test_ebs_adaptive_volume_io2_to_io2a(emu, uid):
    ec2 = emu.client('ec2')
    vid = _volume(ec2, uid, Size=10, VolumeType='io2', Iops=1000)
    try:
        assertFlagFixCycle(emu, 'ec2', 'EBSAdaptiveVolume', f'EBS::{vid}', lambda: None,
                           lambda: ec2.modify_volume(VolumeId=vid, VolumeType='io2a'))
    finally:
        ec2.delete_volume(VolumeId=vid)


def test_ebs_trim_disabled_with_snapshot(emu, uid):
    ec2 = emu.client('ec2')
    vid = _volume(ec2, uid, Size=1, VolumeType='gp3', TrimOnAttach='disabled')
    snap = None
    try:
        def misconfigure():
            nonlocal snap
            snap = ec2.create_snapshot(VolumeId=vid)['SnapshotId']

        assertFlagFixCycle(emu, 'ec2', 'EBSTrimDisabled', f'EBS::{vid}', misconfigure,
                           lambda: ec2.modify_volume(VolumeId=vid, TrimOnAttach='enabled'))
    finally:
        if snap:
            ec2.delete_snapshot(SnapshotId=snap)
        ec2.delete_volume(VolumeId=vid)


def _job(glue, name, version, worker):
    glue.create_job(Name=name, Role='arn:aws:iam::000000000000:role/ss-test-glue', GlueVersion=version,
                    WorkerType=worker, NumberOfWorkers=2,
                    Command={'Name': 'glueetl', 'ScriptLocation': f's3://ss-test/{name}.py'})


def _update(glue, name, **kw):
    job = {k: v for k, v in glue.get_job(JobName=name)['Job'].items()
           if k in ('Role', 'Command', 'GlueVersion', 'WorkerType', 'NumberOfWorkers')}
    job.update(kw)
    glue.update_job(JobName=name, JobUpdate=job)


def test_glue_graviton_worker(emu, uid):
    glue = emu.client('glue')
    name = f'ss-grav-{uid}'
    _job(glue, name, '6.0', 'G.1X')
    try:
        assertFlagFixCycle(emu, 'glue', 'GlueGravitonWorker', f'Job::{name}', lambda: None,
                           lambda: _update(glue, name, WorkerType='G.1X.GRAVITON'))
    finally:
        glue.delete_job(JobName=name)


def test_glue_version_5_is_old(emu, uid):
    glue = emu.client('glue')
    name = f'ss-ver-{uid}'
    _job(glue, name, '5.0', 'G.1X')
    try:
        assertFlagFixCycle(emu, 'glue', 'GlueVersionCurrent', f'Job::{name}', lambda: None,
                           lambda: _update(glue, name, GlueVersion='6.0'))
    finally:
        glue.delete_job(JobName=name)
