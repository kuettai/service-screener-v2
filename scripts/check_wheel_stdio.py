"""Drive two s3 scans over stdio against the ssv2-mcp server from a built wheel,
and check that the one server start made exactly one ssv2-mcp-* marker stack.

Run by scripts/check-wheel.sh with the AWS Emulator environment already set
(AWS_ENDPOINT_URL and the emulator's credential files). Starts the server as
`uvx --from <wheel> ssv2-mcp` in an empty folder, so no clone is on its path.

    python scripts/check_wheel_stdio.py <wheel> <empty dir>

Needs `mcp` and `boto3` in the Python that runs it. Exits non-zero on failure.
"""
import asyncio
import json
import os
import sys

import boto3

BUCKET = 'ssv2-wheel-check'
REGION = 'us-east-1'


def emulator_only():
    ep = boto3.client('sts', region_name=REGION).meta.endpoint_url
    if not ep.startswith('https://127.0.0.1:') or ep != os.environ.get('AWS_ENDPOINT_URL'):
        sys.exit(f'Refusing: STS endpoint is {ep}, not the local emulator')


def seed():
    s3 = boto3.client('s3', region_name=REGION)
    if BUCKET not in [b['Name'] for b in s3.list_buckets().get('Buckets', [])]:
        s3.create_bucket(Bucket=BUCKET)


def marker_stacks():
    """Names of the live ssv2-mcp-* marker stacks on the emulator."""
    cfn = boto3.client('cloudformation', region_name=REGION)
    names = set()
    for page in cfn.get_paginator('list_stacks').paginate():
        for s in page.get('StackSummaries', []):
            if s['StackName'].startswith('ssv2-mcp-') and s['StackStatus'] != 'DELETE_COMPLETE':
                names.add(s['StackName'])
    return names


async def drive(wheel, cwd):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'SSV2_HOME', 'VIRTUAL_ENV')}
    p = StdioServerParameters(command='uvx', args=['--python', '3.13', '--from', wheel, 'ssv2-mcp'],
                              env=env, cwd=cwd)
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            tools = (await s.list_tools()).tools
            args = {'services': ['s3'], 'regions': [REGION], 'force_rescan': True, 'wait_seconds': 240}
            scan = await s.call_tool('scan', args)
            # A second scan in the same server start must not make a second marker.
            again = await s.call_tool('scan', args)
            status = await s.call_tool('scan_status', {})
            return init, tools, scan, again, status


def main():
    wheel, cwd = os.path.abspath(sys.argv[1]), sys.argv[2]
    emulator_only()
    seed()
    before = marker_stacks()
    init, tools, scan, again, status = asyncio.run(drive(wheel, cwd))
    made = sorted(marker_stacks() - before)
    out = scan.structuredContent or {}
    st = status.structuredContent or {}
    print(f'server {init.serverInfo.name} {init.serverInfo.version}, {len(tools)} tools')
    print('scan isError:', scan.isError, '/ second scan isError:', again.isError)
    print('scan summary:', json.dumps(out.get('summary'), sort_keys=True))
    print('scan_status markers:', json.dumps(st.get('markers'), sort_keys=True))
    print('marker stacks made by this server start:', made)
    fails = []
    for name, res in (('scan', scan), ('second scan', again)):
        if res.isError:
            fails.append(f'{name} returned an error: ' + (res.content[0].text if res.content else ''))
    total = (out.get('summary') or {}).get('total_findings', 0)
    if not total:
        fails.append('no s3 findings')
    recorded = [m.get('stack') for m in (st.get('markers') or {}).values()]
    if len(made) != 1 or recorded != made:
        fails.append(f'want exactly 1 ssv2-mcp-* stack per server start, made {made}, recorded {recorded}')
    if fails:
        sys.exit('FAIL: ' + '; '.join(fails))
    print(f'OK: s3 scan over stdio, {total} findings')


if __name__ == '__main__':
    main()
