# Service Screener MCP Server

> **A newer server is available:** [ssv2_mcp](../../ssv2_mcp/README.md) (`ssv2-mcp`) scans
> one service in seconds, keeps results per account, region and service, and adds top
> risks, fix plans, framework status and SHIP KPIs. It answers to the tool names below as
> deprecated aliases for one release. This server keeps working.

A [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server that exposes AWS Well-Architected assessment capabilities to AI assistants.

Unlike security-only scanners, Service Screener MCP provides **deterministic findings across all 5 Well-Architected pillars** — Security, Reliability, Operational Excellence, Performance Efficiency, and Cost Optimization.

> **Current Limitation:** This MCP server currently supports **single-account scanning** only — it scans whichever account the configured AWS credentials belong to. Service Screener itself supports multi-account and organization-wide scanning (see [crossAccounts](../crossAccounts/) and [accountsWithinOrganization](../accountsWithinOrganization/) usecases) — MCP support for these is planned.

## Overview

| Feature | Details |
|---------|---------|
| **Transport** | stdio (local) |
| **Protocol** | MCP 2024-11-05 |
| **Tools** | 14 (7 read-only; `run_scan` and the 6 WA tools can start a scan) |
| **Auth** | AWS credentials (inherited from environment) |
| **Dependencies** | Python 3.13+, `mcp>=1.28.0,<2` (mcp 2.x is not supported yet) |

## Tools

### Static Metadata (no AWS credentials required)

| Tool | Description |
|------|-------------|
| `list_rules` | List all available checks — filter by service, pillar, or criticality |
| `get_rule_detail` | Detailed info about a specific check including remediation references |
| `list_supported_services` | List all scannable AWS services |
| `list_supported_frameworks` | List all supported compliance frameworks |

### Scan Management (requires AWS credentials)

| Tool | Description |
|------|-------------|
| `run_scan` | Start a scan (async, non-blocking). Returns immediately. Takes `regions`, `services`, `frameworks`, `profile` |
| `get_scan_status` | Check scan progress — reports per-service completion % |

### Findings & Analysis (reads from cached scan results)

The 6 WA tools (`get_wa_score` and the 5 pillar tools) start a full scan when no results
are cached (`get_wa_score` skips it with `auto_scan: false`). A scan creates the
CloudFormation marker stack (audit trail), so these tools are marked `readOnlyHint: false`.
Rules with category `T` are informational text: they show with pillar `Text` and count
in no pillar.

| Tool | Description |
|------|-------------|
| `get_findings` | Query failed checks with filters (account, service, severity, pillar). `status` takes only `Fail`: passing checks are not stored |
| `get_summary` | Aggregated counts by service, pillar, and severity |
| `get_wa_score` | Well-Architected score across all 5 pillars with severity breakdown |
| `get_security_risks` | Security pillar findings (IAM, encryption, network exposure) |
| `get_reliability_risks` | Reliability findings (HA, backups, fault tolerance) |
| `get_operational_gaps` | Ops excellence findings (monitoring, alerting, automation) |
| `get_performance_opportunities` | Performance findings (right-sizing, ARM, modern architectures) |
| `get_cost_waste` | Cost optimization findings (unused resources, idle capacity) |

## Prerequisites

1. **Python 3.13+**
2. **AWS credentials** configured (for scanning):
   - Default profile in `~/.aws/credentials`, OR
   - `AWS_PROFILE` environment variable, OR
   - IAM role (EC2/CloudShell)
3. **Service Screener dependencies** installed:
   ```bash
   pip install -r requirements.txt
   ```

## Installation

From the repository root:

```bash
cd service-screener-v2

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\Activate.ps1  # Windows PowerShell

# Install dependencies
pip install -r requirements.txt
pip install -r usecases/mcp/mcp_server/requirements.txt
```

**Windows (PowerShell):**
```powershell
cd service-screener-v2
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r usecases/mcp/mcp_server/requirements.txt
```

## Configuration

Every client starts the server the same way: the venv's Python runs `server.py`.
Use **absolute paths**. Relative paths such as `.venv/bin/python` break, because a
client starts the server from its own folder, not from the repo.

In the snippets, replace:

| Placeholder | Meaning | Example |
|-------------|---------|---------|
| `/ABS/PATH/service-screener-v2` | your clone | `/home/me/service-screener-v2` |
| `your-profile` | a read-only AWS profile | `audit-ro` |
| `ap-southeast-1` | region used when `run_scan` gets no `regions` | `us-east-1` |

The venv is the one from Installation (`<repo>/.venv`). Print both paths from the
repo root, with the venv active:

```bash
python -c "import sys; print(sys.executable)"   # command
realpath usecases/mcp/mcp_server/server.py      # args[0]
```

`server.py` sets its own working directory to the repo root, so no client needs `cwd`.
Clients that take a `cwd` key (Amazon Quick) can set it to the repo anyway.
The other clients below have no `cwd` key; do not add one.

The `env` block is optional. Without it the server uses the AWS setup of the user
that runs the client (`AWS_PROFILE`, `~/.aws/config`, an instance role).
`run_scan` also takes a `profile` argument per call.

### Kiro (IDE and CLI)

File: `~/.kiro/settings/mcp.json` (all workspaces) or `.kiro/settings/mcp.json` (one workspace).

```json
{
  "mcpServers": {
    "service-screener": {
      "command": "/ABS/PATH/service-screener-v2/.venv/bin/python",
      "args": ["/ABS/PATH/service-screener-v2/usecases/mcp/mcp_server/server.py"],
      "env": {
        "AWS_PROFILE": "your-profile",
        "AWS_DEFAULT_REGION": "ap-southeast-1"
      }
    }
  }
}
```

### Claude Desktop

File: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS),
`%APPDATA%\Claude\claude_desktop_config.json` (Windows) or
`~/.config/Claude/claude_desktop_config.json` (Linux). Restart Claude Desktop after editing.

```json
{
  "mcpServers": {
    "service-screener": {
      "command": "/ABS/PATH/service-screener-v2/.venv/bin/python",
      "args": ["/ABS/PATH/service-screener-v2/usecases/mcp/mcp_server/server.py"],
      "env": {
        "AWS_PROFILE": "your-profile",
        "AWS_DEFAULT_REGION": "ap-southeast-1"
      }
    }
  }
}
```

### Claude Code

```bash
claude mcp add --scope user \
  --env AWS_PROFILE=your-profile AWS_DEFAULT_REGION=ap-southeast-1 \
  --transport stdio service-screener -- \
  /ABS/PATH/service-screener-v2/.venv/bin/python \
  /ABS/PATH/service-screener-v2/usecases/mcp/mcp_server/server.py
```

Keep the transport option between the env pairs and the server name. The env
option takes several `KEY=value` pairs, so Claude Code reads a name right after
them as one more pair and refuses it.

Or put the Claude Desktop block above in `.mcp.json` at the root of a project.
Check it with `claude mcp list`.

### Amazon Q Developer CLI

Add the server to the `mcpServers` field of an agent file in `~/.aws/amazonq/cli-agents/`
(for example `default.json`):

```json
{
  "mcpServers": {
    "service-screener": {
      "command": "/ABS/PATH/service-screener-v2/.venv/bin/python",
      "args": ["/ABS/PATH/service-screener-v2/usecases/mcp/mcp_server/server.py"],
      "env": {
        "AWS_PROFILE": "your-profile",
        "AWS_DEFAULT_REGION": "ap-southeast-1"
      }
    }
  }
}
```

Check it with `/tools` in a `q chat` session.

### Cursor

File: `~/.cursor/mcp.json` (all projects) or `.cursor/mcp.json` (one project).

```json
{
  "mcpServers": {
    "service-screener": {
      "type": "stdio",
      "command": "/ABS/PATH/service-screener-v2/.venv/bin/python",
      "args": ["/ABS/PATH/service-screener-v2/usecases/mcp/mcp_server/server.py"],
      "env": {
        "AWS_PROFILE": "your-profile",
        "AWS_DEFAULT_REGION": "ap-southeast-1"
      }
    }
  }
}
```

### Amazon Quick

Paste in **Settings → Capabilities → MCP → Add Server**:

```json
{
  "name": "service-screener",
  "command": "/ABS/PATH/service-screener-v2/.venv/bin/python",
  "args": ["/ABS/PATH/service-screener-v2/usecases/mcp/mcp_server/server.py"],
  "cwd": "/ABS/PATH/service-screener-v2"
}
```

### Windows

Same blocks, with Windows paths. In JSON, every `\` is written `\\`:

```json
{
  "mcpServers": {
    "service-screener": {
      "command": "C:\\ABS\\PATH\\service-screener-v2\\.venv\\Scripts\\python.exe",
      "args": ["C:\\ABS\\PATH\\service-screener-v2\\usecases\\mcp\\mcp_server\\server.py"],
      "env": {
        "AWS_PROFILE": "your-profile",
        "AWS_DEFAULT_REGION": "ap-southeast-1"
      }
    }
  }
}
```

> **Note (macOS):** The scan uses the `--sequential 1` flag automatically on macOS to avoid multiprocessing fork issues.

## Usage Examples

### Quick Health Check (no scan needed)

```
> "What services can you scan?"
> "List all high-criticality security rules for Lambda"
> "What compliance frameworks are supported?"
```

### Full Assessment Flow

```
> "Run a scan on ap-southeast-1"
  → Scan started (async). Check status to monitor progress.

> "Check scan status"
  → Running: 12/20 services complete (60%)

> "Show me the WA score"
  → 1,784 findings across 5 pillars: Security (522), Ops (643), ...

> "What are my high-severity security risks?"
  → 12 Lambda roles too permissive, 5 SGs with all ports open, ...

> "Show reliability risks"
  → 7 EBS volumes without snapshots, 3 Aurora single-instance clusters, ...
```

### Integration with AWS Documentation MCP

Service Screener identifies **what's wrong**; pair with AWS Documentation MCP for **how to fix**:

```
> "What are my Lambda security issues?"
  → [Service Screener] 12 functions with overly permissive roles

> "How do I scope down Lambda execution roles?"
  → [AWS Docs] Use IAM Access Analyzer to generate least-privilege policies...

> "Fix the Lambda issues"
  → AI proposes actions, you approve, it executes via AWS CLI
```

## Architecture

```
mcp_server/
├── server.py          # Entry point — stdio transport, tool routing
├── cache.py           # Cache-first result manager (reads from scan output)
├── scanner.py         # Subprocess wrapper for main.py (async scan support)
└── tools/
    ├── rules.py       # list_rules, get_rule_detail (static, no scan)
    ├── findings.py    # get_findings, get_summary (reads cache)
    ├── scan.py        # run_scan, list_supported_services/frameworks, get_scan_status
    └── wa_pillars.py  # get_wa_score + per-pillar query tools
```

### Cache Strategy

```
Tool call → adminlte/aws/{account_id}/api-full.json   (full report; any account if no account_id)
  ├─ missing, no account_id → __fork/<service>.json     (last run's per-service results,
  │                                                       joined with services/*/*.reporter.json)
  └─ nothing → "no results, run scan first"
```

- With `account_id`, only that account's `api-full.json` is read; another account's results are never returned.
- `__fork/` results skip suppressions (those apply only in a full report).
- One scan produces findings for **all pillars** — subsequent queries are filtered reads
- Cache age returned in every response so the client can decide freshness
- `run_scan` is non-blocking — starts in background, returns immediately
- One scan at a time: while a scan runs (from `run_scan` or a WA tool), `run_scan` returns `already_running` and the read tools return `scan_running`, because the scan has removed the old results
- `get_scan_status` reports progress (completed services / total), or the age and source of cached results

## How It Differs from Prowler

| Dimension | Service Screener MCP | Prowler MCP |
|-----------|:---:|:---:|
| **WA Coverage** | All 5 Pillars | Security only |
| **Cost** | Free (<$0.01/scan) | Freemium SaaS |
| **Setup** | `git clone` + run | Account signup |
| **Infra** | None (runs locally/CloudShell) | Managed server or self-hosted |
| **Regional Compliance** | RMiT, RBI, SPIP, FTR | CIS, SOC2, HIPAA |
| **Multi-cloud** | AWS only | AWS, Azure, GCP |

## Supported Services & Compliance Frameworks

Service and framework lists are **auto-discovered from the repo** at runtime — no hardcoded lists to maintain.

To check what's currently supported, use the MCP tools directly:

```
> "What services can you scan?"        → calls list_supported_services
> "What frameworks are supported?"     → calls list_supported_frameworks
```

Or from the CLI:
```bash
ls services/          # Each directory = a supported service
ls frameworks/        # Each directory = a supported framework
```

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Timeout on `run_scan` | Full scan takes 3-5 min | Scan is async — use `get_scan_status` to poll |
| `ModuleNotFoundError: multiprocess` | Missing SS dependencies | `pip install -r requirements.txt` |
| `FileNotFoundError: adminlte/aws` | Wrong working directory | Server auto-resolves paths; ensure the `usecases/mcp/mcp_server/server.py` path is correct |
| 0 findings returned | No failed checks, or wrong account | Check `adminlte/aws/{account_id}/api-full.json` or `__fork/` exists; call `get_scan_status` |
| `scan_running` or `already_running` | A scan is running; its results are not complete yet | Poll `get_scan_status` until it is done |
| WA tool slow on first call | No cached results, so it runs a full scan (stops after 600 s) | Call `run_scan` with `services` first and poll `get_scan_status` |
| `InvalidClientTokenId` | No/wrong AWS credentials | Set `AWS_PROFILE` or configure `~/.aws/credentials` |

## License

Apache-2.0 (same as Service Screener V2)

## Links

- [Service Screener V2](https://github.com/aws-samples/service-screener-v2)
- [Model Context Protocol](https://modelcontextprotocol.io/)
- [MCP Best Practices](https://github.com/lirantal/awesome-mcp-best-practices)
