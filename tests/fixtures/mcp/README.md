# MCP server test fixtures

Real result files from one scan, used by `tests/test_mcp_findings.py`.

| File | What |
|------|------|
| `fork/<svc>.json` | `__fork/` results: `{region: {resource: {rule: [status, value]}}}` |
| `fork/<svc>.stat.json` | `__fork/` stat file, unchanged (the reader must skip it) |
| `api-full.json` | `adminlte/aws/<account>/api-full.json`, only `s3`, `iam`, `guardduty` and `__metadata` |

Source: AWS Emulator 1.0.1288, repo at `6a3db76`, seeded with
`services/{s3,iam,guardduty}/simulation/create_test_resources.sh`, then

```bash
python3 main.py --regions us-east-1 --services s3,guardduty,iam --resume 0 --disable-content-enrichment 1
```

Account `000000000000` is the emulator's. Only emulator test resources appear.

`make_fixtures.py` trimmed the output to a few resources per service (the same
resources in both files): `python3 tests/fixtures/mcp/make_fixtures.py <dir> tests/fixtures/mcp`,
where `<dir>` holds `api-full.json` and a copy of `__fork/` named `fork/`.

Both files hold 97 failed rows (s3 64, iam 33, guardduty 0). If you regenerate
them, update the counts at the top of `tests/test_mcp_findings.py`.
