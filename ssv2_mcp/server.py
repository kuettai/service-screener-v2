"""stdio MCP server: tools (tools.py), resources and prompts. No network listener."""
import asyncio
import json
import os
import sys
from io import TextIOWrapper
from urllib.parse import unquote

import anyio
from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from mcp import types

from . import __version__, catalog, store, validate
from .tools import ALL_TOOLS, Handlers

NAME = 'service-screener'

RESOURCE_TEMPLATES = [
    types.ResourceTemplate(uriTemplate='ssv2://rules/{service}', name='rules',
                           description='Every rule of one service (reporter.json): pillar, severity, text, remediation.',
                           mimeType='application/json'),
    types.ResourceTemplate(uriTemplate='ssv2://framework/{framework}', name='framework',
                           description="A framework's controls and the checks mapped to each (map.json).",
                           mimeType='application/json'),
    types.ResourceTemplate(uriTemplate='ssv2://scan/{account}/{region}/{service}', name='scan',
                           description='Stored failed checks of one service scan (region GLOBAL for iam, cloudfront).',
                           mimeType='application/json'),
]

PROMPTS = [
    types.Prompt(name='assess-account', description='Quick assessment of the current account in one region.',
                 arguments=[types.PromptArgument(name='region', description='AWS region, e.g. us-east-1', required=False)]),
    types.Prompt(name='ship-exposure-review', description='SHIP exposure management review: KPIs, top security risks, plan.',
                 arguments=[types.PromptArgument(name='region', required=False)]),
    types.Prompt(name='framework-gap', description='Gaps against one compliance framework.',
                 arguments=[types.PromptArgument(name='framework', description='e.g. CIS, NIST, RMiT', required=True)]),
    types.Prompt(name='explain-and-fix', description='Explain one rule and plan its fix.',
                 arguments=[types.PromptArgument(name='rule', required=True)]),
]

_PROMPT_TEXT = {
    'assess-account': ('Assess this AWS account with the service-screener tools{where}. Call triage_scan{call}, '
                       'then top_risks. Report the top risks with resources and fixes, and say what was '
                       'scanned and what was not (coverage). Do not run any remediation command.'),
    'ship-exposure-review': ('Run a SHIP exposure management review{where}. Call triage_scan{call}, then ship_kpis, '
                             "then top_risks with pillar 'Security', then remediation_plan with min_severity 'High'. "
                             'Give the KPIs, the top exposures and the ordered plan. Say which KPIs are notEvaluated.'),
    'framework-gap': ('Show the gaps against the {framework} framework. Call framework_status with framework '
                      "'{framework}' and status 'fail'. If services_not_scanned is not empty, offer to scan them. "
                      'List failed controls with their failed checks and how to fix each.'),
    'explain-and-fix': ("Call explain_finding with rule '{rule}'. Explain what it checks and why it matters, the "
                        'resources that fail it, and the fix with its downtime and cost. Do not run the command. '
                        "For Terraform or CDK, also pass format 'terraform', 'cdk-python', 'cdk-typescript' or 'all'."),
}


def _json(obj):
    return [ReadResourceContents(content=json.dumps(obj, indent=2), mime_type='application/json')]


def build(handlers=None):
    app = Server(NAME, version=__version__)
    h = handlers or Handlers()

    @app.list_tools()
    async def list_tools():
        return ALL_TOOLS

    @app.call_tool()
    async def call_tool(name, arguments):
        out = await h.call(name, arguments)
        if out.get('status') == 'error':
            # Refused input or a scan that could not start: a tool error, as MCP defines it.
            return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(out))],
                                        structuredContent=out, isError=True)
        return out

    @app.list_resources()
    async def list_resources():
        out = [types.Resource(uri='ssv2://coverage', name='coverage', mimeType='application/json',
                              description='What the results store holds: account, region, service, scan time.'),
               types.Resource(uri='ssv2://services', name='services', mimeType='application/json'),
               types.Resource(uri='ssv2://frameworks', name='frameworks', mimeType='application/json')]
        for rec in (await asyncio.to_thread(store.records))[:200]:
            out.append(types.Resource(uri=f"ssv2://scan/{rec['account']}/{rec['region']}/{rec['service']}",
                                      name=f"scan {rec['service']} {rec['region']}", mimeType='application/json'))
        return out

    @app.list_resource_templates()
    async def list_templates():
        return RESOURCE_TEMPLATES

    @app.read_resource()
    async def read_resource(uri):
        return await asyncio.to_thread(read, str(uri))

    @app.list_prompts()
    async def list_prompts():
        return PROMPTS

    @app.get_prompt()
    async def get_prompt(name, arguments):
        args = arguments or {}
        if name not in _PROMPT_TEXT:
            raise ValueError(f'Unknown prompt: {name}')
        region = args.get('region')
        if region:
            validate.region(region)
        fmt = {'where': f' in {region}' if region else '', 'call': f" with region '{region}'" if region else '',
               'framework': validate.name(args.get('framework', 'CIS'), 'framework'),
               'rule': validate.name(args.get('rule', 'rule'), 'rule')}
        text = _PROMPT_TEXT[name].format(**fmt)
        return types.GetPromptResult(description=name, messages=[
            types.PromptMessage(role='user', content=types.TextContent(type='text', text=text))])

    return app


def read(uri):
    """Resource contents for an ssv2:// URI."""
    if not uri.startswith('ssv2://'):
        raise ValueError(f'Unknown resource: {uri}')
    parts = [unquote(p) for p in uri[len('ssv2://'):].split('/')]
    if parts == ['coverage']:
        return _json([{'account': r['account'], 'region': r['region'], 'service': r['service'],
                       'scanned_at': r.get('scanned_at'), 'check_times': r.get('check_times') or {}}
                      for r in store.records()])
    if parts == ['services']:
        return _json(list(catalog.services()))
    if parts == ['frameworks']:
        return _json(list(catalog.frameworks()))
    if len(parts) == 2 and parts[0] == 'rules':
        svc = validate.service(parts[1], catalog.services())
        return _json([catalog.rule_detail(s, r, m) for (s, r), m in sorted(catalog.all_rules().items()) if s == svc])
    if len(parts) == 2 and parts[0] == 'framework':
        fw = validate.name(parts[1], 'framework')
        if fw not in catalog.frameworks():
            raise ValueError(f'Unknown framework: {fw}')
        from frameworks.Framework import Framework
        m = catalog.framework_map(fw)
        controls = [{'id': Framework.splitControlId(cat, sec)[0], 'category': cat, 'section': sec, 'checks': chks}
                    for cat, secs in (m.get('mapping') or {}).items() for sec, chks in secs.items()]
        return _json({'framework': fw, 'metadata': m.get('metadata'), 'controls': controls})
    if len(parts) == 4 and parts[0] == 'scan':
        acct = validate.account(parts[1])
        reg = validate.region(parts[2], allow_global=True)
        svc = validate.service(parts[3], catalog.services())
        rec = store.get(acct, reg, svc)
        if rec is None:
            raise ValueError(f'No stored scan for {svc} in {reg}, account {acct}')
        from .results import view_from_records
        v = view_from_records([rec])
        return _json({'coverage': v.coverage, 'findings': v.rows, 'errors': rec.get('errors', [])[:20]})
    raise ValueError(f'Unknown resource: {uri}')


def _private_stdout():
    """Keep fd 1 for MCP messages only. Service code prints (print, _info) and
    any stray byte on stdout breaks the JSON-RPC stream, so fd 1 and sys.stdout
    are pointed at stderr and MCP gets its own copy of the real stdout."""
    mcp_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return anyio.wrap_file(TextIOWrapper(os.fdopen(mcp_fd, 'wb'), encoding='utf-8'))


async def serve():
    app = build()
    out = _private_stdout()
    async with stdio_server(stdout=out) as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())
