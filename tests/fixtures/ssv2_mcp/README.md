# ssv2_mcp test fixtures

Real files from one AWS Emulator state, used by `tests/test_ssv2_mcp.py`.

| File | What |
|------|------|
| `store/000000000000/<region>/<svc>.json` | The `ssv2-mcp` results store after `scan` of `s3`, `iam`, `guardduty` in `us-east-1` (iam is `GLOBAL`). Untrimmed. |
| `api-full.json` | `main.py`'s `adminlte/aws/000000000000/api-full.json` of the same state, with only `__metadata`, `s3`, `iam`, `guardduty`, `framework_CIS`, `framework_PBMY` and `framework_SSB` kept. |

Source: AWS Emulator 1.0.1288 (signature checked as in `.github/workflows/e2e-emulator.yml`),
seeded with `services/{s3,iam,guardduty}/simulation/create_test_resources.sh`, then

```bash
SSV2_MCP_HOME=<dir> python -c '...Handlers().call("scan", {"services": ["s3","iam","guardduty"], "regions": ["us-east-1"]})'
python3 main.py --regions us-east-1 --services s3,iam,guardduty --resume 0 \
  --disable-content-enrichment 1 --disable-custom-pages 1 \
  --frameworks CIS,NIST,RMiT,PBMY,SSB,FTR,MSR,SPIP,RBI,SOC2,AAIL,IRDAI
```

Account `000000000000` is the emulator's. Only emulator test resources appear.

Counts: the store has 419 failed rows (s3 371, iam 48, guardduty 0); `api-full.json` has
420. The extra row is `iam` `scannerRoleOverPermissive` on `Account::Config`, made only by
`main.py`'s scan-role check. Framework controls computed from the store equal the
report's for all 12 frameworks of that run (three are kept here). If you regenerate the
files, update the counts at the top of `tests/test_ssv2_mcp.py`.
