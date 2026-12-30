# ssv2-mcp: Service Screener MCP server (stage 2)

A local stdio MCP server. An AI assistant can scan one AWS service in seconds and
ask about the results: top risks, a fix plan, framework status, SHIP KPIs, and what
changed since the last scan. It does not need a full Service Screener report first.

The older server in [usecases/mcp](../usecases/mcp/README.md) still works. This one
keeps its 14 tool names for one release as deprecated aliases.

## How it works

| Part | What |
|---|---|
| Scans | One service (optionally one check) in one region, in this process, with `utils/CheckRunner.py`: the real service and driver classes. No `main.py` run. One scan at a time; others queue. |
| Store | `~/.ssv2/mcp/<account>/<region>/<service>.json` with the scan time. Global services (iam, cloudfront) use region `GLOBAL`. A scan of one service never touches the others. The scan before the last is kept as `<service>.prev.json`. Set `SSV2_MCP_HOME` to move it. `main.py` never reads or deletes it. |
| Freshness | Results younger than `max_age_minutes` (default 60) are reused. `force_rescan` scans again. |
| Waiting | A tool waits up to `wait_seconds` (default 50) for its scans, then answers with what is ready and says what is still running. Scans go on in the background. |
| Reports | `load_report` reads a full report (`api-full.json`, a report folder or `output.zip`) from local disk. |
| Audit trail | Before its first scan of an account, the server creates one empty CloudFormation stack named `ssv2-mcp-<12 hex>` (see below). |

Findings are the same rows a full report has: failed checks (status -1) whose rule is
in the service's `reporter.json`. On the AWS Emulator, scans of s3, iam and guardduty
gave 419 rows; `main.py` on the same state gave 420. The extra row is
`iam.scannerRoleOverPermissive`, which only `main.py`'s scan-role check makes.
Suppressions apply only to full reports.

## Install

Python 3.13 or newer. Run these once, from your Service Screener clone (see the root
[AGENTS.md](../AGENTS.md) for the clone).

With pip, in the venv you already use for Service Screener:

```bash
pip install -r requirements.txt -e '.[mcp]'
ssv2-mcp doctor
```

With [uv](https://docs.astral.sh/uv/), as a tool on your PATH:

```bash
uv tool install --python 3.13 --editable '.[mcp]' --with-requirements requirements.txt
ssv2-mcp doctor
```

Both are editable installs: `ssv2-mcp` runs the code in your clone, so `git pull`
updates it.

With no clone, from a wheel (not on PyPI yet). Build it once from a clone, then run it
from any folder:

```bash
bash scripts/check-wheel.sh          # SKIP_E2E=1 skips the emulator scan; WORK=<dir> keeps the wheel
uvx --from <dir>/dist/ssv2_mcp-*.whl ssv2-mcp doctor
```

The wheel carries the checks in `ssv2_mcp/_repo/`. The server uses, in order: the clone
it is installed from, `SSV2_HOME=<clone>`, then that bundled copy. `doctor` says which.

`ssv2-mcp doctor` checks Python, the `mcp` package (1.x), the clone and the default region.

## Register it with your MCP client

`ssv2-mcp install <client>` prints the config with absolute paths, and the file to put
it in. It writes nothing. Clients: `kiro`, `claude-desktop`, `claude-code`, `q-cli`,
`cursor`. Add `--profile <name>` and `--region <region>` to set `AWS_PROFILE` and
`AWS_DEFAULT_REGION` for the server.

```bash
ssv2-mcp install kiro --profile readonly --region ap-southeast-1
```

```json
{
  "mcpServers": {
    "service-screener": {
      "command": "/home/me/ssv2/bin/ssv2-mcp",
      "args": [],
      "env": {
        "AWS_PROFILE": "readonly",
        "AWS_DEFAULT_REGION": "ap-southeast-1"
      }
    }
  }
}
```

| Client | Where |
|---|---|
| Kiro | `~/.kiro/settings/mcp.json` (all workspaces) or `.kiro/settings/mcp.json` (one workspace) |
| Claude Desktop | macOS `~/Library/Application Support/Claude/claude_desktop_config.json`, Windows `%APPDATA%\Claude\claude_desktop_config.json`, Linux `~/.config/Claude/claude_desktop_config.json` |
| Claude Code | `ssv2-mcp install claude-code` prints a `claude mcp add ...` command; or the JSON in `.mcp.json` |
| Amazon Q Developer CLI | the `mcpServers` key of an agent file in `~/.aws/amazonq/cli-agents/` |
| Cursor | `~/.cursor/mcp.json` or `.cursor/mcp.json`; the block has `"type": "stdio"` |

The server name is `service-screener`, as before, so it replaces the old entry.

## Tools

May scan = can call AWS read APIs and, once per account per server start, create the
marker stack. Those tools have `readOnlyHint: false`, `destructiveHint: false`.

| Tool | Does | May scan |
|---|---|---|
| `scan` | Scan `services` in `regions` (or one `check` of one service) | yes |
| `triage_scan` | Scan the `foundation` group (11 services, `utils/scan_groups.json`) in one region, return top risks | yes |
| `scan_status` | Running and queued scans, recent results, store coverage and age, marker stacks, loaded reports | no |
| `findings` | Failed checks, filtered (services, regions, severity, pillar, rule) and paged | yes, for `services` given |
| `summary` | Counts by service, pillar and severity | yes, for `services` given |
| `top_risks` | Top rules by severity then resources, with sample resources, example fix and docs | yes, for `services` given |
| `explain_finding` | One rule: text, downtime and cost, remediation, references, framework controls, current findings | no |
| `framework_status` | Framework controls (CIS, NIST, RMiT, PBMY, ...) from the scanned services | yes, for `services` given |
| `ship_kpis` | SHIP KPI block (PBMY `kpi`) | yes, for `services` given |
| `remediation_plan` | Ordered fix plan, markdown and steps; text only, never runs a command | yes, for `services` given |
| `load_report` | Load a full report from disk; returns a `report_id` | no |
| `diff_scans` | New, fixed, removed (resource deleted) and unchanged findings between two sources | no |

Read tools take `source`: `store` (default), `previous` (the scan before the last of
each service) or a `report_id`. Every answer lists `coverage`: what was scanned, where
and when, and what was asked for but not scanned. `framework_status` also lists
`services_not_scanned`: checks of those services count as `notRun`. With source `store`,
framework status is computed with the repo's own framework classes; on the emulator it
matched `main.py`'s report for all 12 frameworks it computes. `WAFS` and `WAFS2027` call
the Well-Architected Tool, so the server never computes them: load a full report.

Deprecated aliases (work for one release, then removed): `list_rules`,
`get_rule_detail`, `list_supported_services`, `list_supported_frameworks`, `run_scan`,
`get_scan_status`, `get_findings`, `get_summary`, `get_wa_score`, `get_security_risks`,
`get_reliability_risks`, `get_operational_gaps`, `get_performance_opportunities`,
`get_cost_waste`. They keep their old inputs and output shapes, and each answer has a
`deprecated` field. `run_scan` now scans in-process, one service at a time; its
`frameworks` input is ignored. `get_wa_score` with an empty store scans the
`foundation` group, not every service.

Resources: `ssv2://coverage`, `ssv2://services`, `ssv2://frameworks`,
`ssv2://rules/{service}`, `ssv2://framework/{framework}`,
`ssv2://scan/{account}/{region}/{service}`.

Prompts: `assess-account`, `ship-exposure-review`, `framework-gap`, `explain-and-fix`.

## Audit trail marker stack

The server creates one empty CloudFormation stack per account per server start,
before its first scan of that account, in the region of that scan (`us-east-1` for a
global service). It is the audit trail of the scan. It uses the same template as
`main.py` (`utils/CfnTrail.py`): no resources, description
`[aws-gh-ss-v2] Service Screener V2`. The name is `ssv2-mcp-` plus 12 random hex
digits, new each time; if a name is taken, the server picks a new one. If the stack
cannot be created, the scan does not start and the tool says why; the next scan tries
again. `scan_status` lists the stack made in this server start.

The identity needs `cloudformation:CreateStack` on `ssv2-*` stacks, as for `main.py`.
The stack stays after the server stops. Clean up: see the root [AGENTS.md](../AGENTS.md).

## Safety

- stdio only. No network port. Do not wrap it in an HTTP bridge on a public address.
- AWS read APIs only, plus the marker stack. Give it read-only credentials
  (`SecurityAudit`, `ViewOnlyAccess`, `docs/iam/ServiceScreenerExtraRead.json`) plus
  `cloudformation:CreateStack` on `ssv2-*`.
- Inputs are checked before any AWS call: profile, account, region, service, check and
  framework names. No value that starts with `-` is accepted.
- The store holds resource names and findings. Its files are owner-only (0600).
  Delete `~/.ssv2/mcp/` when you are done.
- `load_report` reads only files named `api-full.json` and `.zip` files (or a report
  folder); it refuses any other file.
- `remediation_plan` and `explain_finding` print commands. The server never runs them.

## Verify

From the clone, with the venv active. Needs no AWS credentials.

```bash
python -m pytest -q tests/test_ssv2_mcp.py
ssv2-mcp doctor
```

## Many accounts (`org_scan`, `org_summary`)

`org_scan` scans the same `services` and `regions` in up to 20 accounts of an AWS
Organization per call: an `accounts` list, or `all_org_accounts: true` (every `ACTIVE`
account from `organizations:ListAccounts`; run it in the management or a delegated
administrator account). It uses the `--crossAccounts` role setup of `main.py`
(`utils/CrossAccountsValidator.assumeRoleArgs`): role `role_name` (default
`ServiceScreenerAssumeRole`, from `usecases/crossAccounts/crossAccountRoleCF.yml`),
session name `ServiceScreenerCrossAcct`, one hour, optional `external_id`. Your own
account scans with your own credentials (`include_this_account`, default true).

- Every input is checked before any AssumeRole, scan or marker stack. Only
  `sts:GetCallerIdentity` (and `organizations:ListAccounts` for `all_org_accounts`) may
  run first, to count your own account. More than 20 accounts (your own counts) is
  refused with the count; pass the accounts in batches.
- An account whose role cannot be assumed is listed in `assume_role_failed` with the
  error code; the other accounts still scan.
- Each account has its own results in the store, so `findings`, `summary`, `top_risks`,
  `remediation_plan` and `diff_scans` take its `account_id`. Those tools rescan an
  account `org_scan` reached with the same role (keys renewed when under 5 minutes are
  left).
- One marker stack per account per server start, made with that account's session.
- `org_summary` (store only, no AWS call): findings per account, and the top risks
  across accounts with each account's count.

The scanning identity needs `sts:AssumeRole` on the target roles and, for
`all_org_accounts`, `organizations:ListAccounts` (in `SecurityAudit`). The target role
needs the same policies as a single-account scan.

## Known limits

- Cross-service checks run with what one service scan can see. `main.py`'s scan-role
  check (`scannerRoleOverPermissive`, `scannerRoleMissingPermissions`) does not run.
- No suppressions, no custom pages (Trusted Advisor, Cost Optimization Hub).
- Many accounts only through `org_scan`, 20 per call, one scan at a time. Scans still
  queued when a role's keys expire (one hour) fail and say so; call `org_scan` again.
- `org_scan` never changes the IAM `GlobalEndpointTokenVersion` as `main.py` may for
  opt-in regions; it calls the regional STS endpoint of the first region instead.
