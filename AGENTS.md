# AGENTS.md: run Service Screener

Changing the code? Read [docs/dev-agents.md](docs/dev-agents.md).

This file tells a coding agent how to run Service Screener v2. People can use it too.
The full human guide is [README.md](README.md).

## What it is

Service Screener scans one AWS account (or many) and writes a local HTML report.
It checks resources against AWS best practices and the Well-Architected pillars.

Tenet: minimal setup, and AWS read APIs only. It never changes your resources.

Two small writes are by design:

- Each run creates an empty CloudFormation stack named `ssv2-<id>` as an audit marker
  (`utils/CfnTrail.py`). It holds no resources. `--ztestmode 1` skips it.
- `--crossAccounts 1` may switch the IAM STS token version to v2 while it assumes roles,
  then switches it back (`utils/CrossAccountsValidator.py`).

## Prerequisites

- Python 3.9 to 3.14. CI tests 3.13 and 3.14. Use one of those two if you can.
- `boto3>=1.44.16` (from `requirements.txt`). Older botocore drops fields some checks need.
- Node.js and npm, only to build the Cloudscape UI for `--beta 1`.
- An IAM identity with the AWS managed policy `ReadOnlyAccess`, plus
  `cloudformation:CreateStack` and `cloudformation:DeleteStack` on `ssv2-*` stacks.
- For `--crossAccounts 1`: `iam:SetSecurityTokenServicePreferences` and `sts:AssumeRole`
  on the target roles. See [usecases/crossAccounts/AGENTS.md](usecases/crossAccounts/AGENTS.md).

## Install

Run from a shell with AWS credentials. CloudShell works. The venv sits one folder above
the clone, as in the README.

```bash
mkdir -p ~/ssv2 && cd ~/ssv2
python3 -m venv .
. bin/activate
python -m pip install --upgrade pip
git clone https://github.com/aws-samples/service-screener-v2.git
cd service-screener-v2
pip install -r requirements.txt
# Optional, for the Cloudscape UI (--beta 1):
(cd cloudscape-ui && npm ci && npm run build)
python main.py --help
```

`--help` must print `usage: Screener [-h] [-r REGIONS] [-s SERVICES] ...`.

## Run

Always run `main.py` from the repo root. Paths are built from the working directory.

```bash
# Check who you are first. Confirm this is the account the user wants scanned.
aws sts get-caller-identity

# One region, all default services, Cloudscape UI, no prompts
python main.py --regions ap-southeast-1 --beta 1 --resume 0

# Two regions, two services
python main.py --regions ap-southeast-1,us-east-1 --services rds,iam --resume 0

# Fast scan: skip Trusted Advisor, Cost Optimization Hub and other custom pages
python main.py --regions us-east-1 --services ec2,iam,s3 --disable-custom-pages 1 --resume 0

# All enabled regions: it asks "Do you want to process?", so pipe "y"
echo y | python main.py --regions ALL --resume 0
```

Most used flags (from `utils/ArguParser.py`):

| Flag | Value | Notes |
|---|---|---|
| `--regions`, `-r` | `us-east-1,eu-west-1` or `ALL` | Omit it and the tool prompts. Always pass it. |
| `--services`, `-s` | `s3,iam` or `ALL` | Default is every supported service. |
| `--profile`, `-p` | profile name | Uses the default credential chain if omitted. |
| `--beta` | `1` | Cloudscape UI and content enrichment. |
| `--frameworks` | `MSR,FTR,SSB,WAFS,CIS,NIST,RMiT,SPIP,RBI` (default) | Folder names in `frameworks/`, case sensitive. `WAFS2027`, `SOC2`, `AAIL`, `IRDAI` are opt-in. |
| `--suppress_file`, `-u` | path to JSON | See below. The README spells it `--suppress-file`; that form fails. |
| `--tags` | `env=prod%department=hr,coe` | Only scan resources with these tags. |
| `--crossAccounts` | `1` | Reads `crossAccounts.json` in the repo root. |
| `--others` | JSON string | Well-Architected Tool workload and MPE id. See README. |
| `--resume` | `1` or `0` | `0` = fresh scan. Pass it so a stale checkpoint never prompts. |
| `--sequential` | `1` | No worker pool. Use it on macOS if the scan hangs. |
| `--workerCounts` | `4` (default) | Parallel workers. |
| `--disable-custom-pages` | `1` | Skips TA, COH, Findings and Modernize pages. |

Boolean flags take `1`, `true` or `yes` (see `CLI_TRUE_KEYWORD_ARRAY` in `constants.py`).

## Output

| Path | What |
|---|---|
| `output.zip` | The whole report. Unzip it and open `index.html`. |
| `adminlte/aws/<account-id>/index.html` | Report entry page. With `--beta 1`, `index-legacy.html` is the old UI. |
| `adminlte/aws/<account-id>/api-full.json`, `api-raw.json` | Findings as JSON. |
| `adminlte/aws/<account-id>/all.csv` | Every finding as CSV. |
| `adminlte/aws/<account-id>/workItem.xlsx` | Findings as a spreadsheet. |
| `logs/ssv2-<timestamp>.log` | Full console log of the run. |

A good run ends with `Pages generated, download output.zip to view`.

## Other uses

- Cross-account and org scans: [crossAccounts](usecases/crossAccounts/AGENTS.md),
  [accountsWithinOrganization](usecases/accountsWithinOrganization/AGENTS.md).
- Scheduled scans in your account: [scheduler](usecases/scheduler/AGENTS.md).
- MCP server for AI assistants: [mcp](usecases/mcp/AGENTS.md).
- AI summary reports from a scan: [wa-summarizer](usecases/wa-summarizer/AGENTS.md).

## Suppressions

Hide known exceptions with a JSON file. Format: [docs/Suppressions.md](docs/Suppressions.md).
Example: [docs/suppressions-example.json](docs/suppressions-example.json).

```bash
python main.py --regions us-east-1 --services s3 --suppress_file ./suppressions.json --resume 0
```

## Safety rules for agents

1. Use read-only credentials. Never use admin or write credentials when read-only will do.
2. Run `aws sts get-caller-identity` and confirm the account with the user before a scan.
3. Never commit `output.zip`, `adminlte/aws/<account-id>/`, `__fork/`, `logs/`,
   `crossAccounts.json` or any credential. `.gitignore` covers most of these; check `git status`.
4. The report holds account IDs, resource names and findings. Keep it local.
   Do not upload it to a public bucket, website or gist.
5. Do not run a remediation the report suggests unless the user asks for that exact change.
