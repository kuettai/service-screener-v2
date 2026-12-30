#!/bin/bash
# Build the stand-alone ssv2-mcp wheel and run it with no clone.
#
#   scripts/check-wheel.sh               # build, check contents, --help, doctor,
#                                        # then two s3 scans over stdio on the AWS Emulator
#                                        # (one server start: exactly one marker stack)
#   SKIP_E2E=1 scripts/check-wheel.sh    # everything but the emulator scan
#
# Environment:
#   AWS_EMULATOR_BIN  aws-emulator binary (default: aws-emulator on PATH). Get it the way
#                     .github/workflows/e2e-emulator.yml does (signature checked).
#   EMU_PORT          emulator port (default: a free port; 9797 is refused)
#   WORK              work folder (default: a new mktemp dir). The wheel is $WORK/dist/*.whl.
#
# Needs uv (uvx) and git. Builds from a copy of the files git tracks or would add, so
# the clone gets no build/, dist/ or *.egg-info. The emulator binds to 127.0.0.1 only,
# and the scan refuses to start unless STS resolves to it.
# Exit code: 0 when every step passed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${WORK:-$(mktemp -d)}"
REGION=us-east-1
MCP_PIN=mcp==1.30.0
BOTO_PIN=$(grep -E '^boto3==' "$ROOT/requirements.txt")
command -v uv >/dev/null || { echo "uv not found: https://docs.astral.sh/uv/" >&2; exit 2; }
mkdir -p "$WORK"
echo "== work folder $WORK"

EMU_PID=""
EMU_DIR=""
# Stop the emulator this script started and drop its per-port files.
cleanup() {
    if [ -n "$EMU_PID" ]; then
        kill "$EMU_PID" 2>/dev/null || true
        wait "$EMU_PID" 2>/dev/null || true
        [ -n "$EMU_DIR" ] && rm -rf "$EMU_DIR"
    fi
}
trap cleanup EXIT

# 1. Copy the inputs the wheel is built from (tracked and new, not ignored files).
SRC="$WORK/src"
rm -rf "$SRC" "$WORK/dist"
mkdir -p "$SRC"
(cd "$ROOT" && git ls-files -z -co --exclude-standard -- setup.py pyproject.toml requirements.txt \
    LICENSE NOTICE Screener.py constants.py info.json ssv2_mcp services utils frameworks \
    | while IFS= read -r -d '' f; do [ -f "$f" ] && printf '%s\0' "$f"; done \
    | tar --null -T - -cf -) | tar -xf - -C "$SRC"

# 2. Build.
echo "== build"
SSV2_MCP_DIST=1 uv build --quiet --wheel --python 3.13 --out-dir "$WORK/dist" "$SRC"
WHL=$(ls "$WORK"/dist/ssv2_mcp-*.whl)
echo "wheel $WHL"

# 3. Contents: the checks under ssv2_mcp/_repo/, nothing at the top level but
# ssv2_mcp, no seed scripts, no tests.
uv run --quiet --no-project --python 3.13 python - "$WHL" "$SRC" <<'EOF'
import os, sys, zipfile
whl = sys.argv[1]
names = zipfile.ZipFile(whl).namelist()
tops = sorted({n.split('/')[0] for n in names})
bad_top = [t for t in tops if t != 'ssv2_mcp' and not t.endswith('.dist-info')]
need = ['ssv2_mcp/_repo/Screener.py', 'ssv2_mcp/_repo/constants.py', 'ssv2_mcp/_repo/info.json',
        'ssv2_mcp/_repo/services/general.reporter.json', 'ssv2_mcp/_repo/services/s3/s3.reporter.json',
        'ssv2_mcp/_repo/utils/scan_groups.json', 'ssv2_mcp/_repo/utils/CheckRunner.py',
        'ssv2_mcp/_repo/frameworks/Framework.py']
# Data files of the server package itself (package_data in setup.py).
need += sorted('ssv2_mcp/' + f for f in os.listdir(os.path.join(sys.argv[2], 'ssv2_mcp'))
               if f.endswith('.json'))
missing = [n for n in need if n not in names]
stray = [n for n in names if '/simulation/' in n or '/tests/' in n or n.endswith(('.sh', '.md', '.log'))]
jsons = sum(n.endswith('.json') for n in names)
print(f'size {os.path.getsize(whl)} bytes, {len(names)} files, {jsons} json, top level: {tops}')
if bad_top or missing or stray:
    sys.exit(f'FAIL: top level {bad_top}, missing {missing}, stray {stray[:10]}')
print('contents ok')
EOF

# 4. No clone: an empty folder, no SSV2_HOME, no PYTHONPATH.
EMPTY="$WORK/empty"
mkdir -p "$EMPTY"
export SSV2_MCP_HOME="$WORK/store"
unset SSV2_HOME PYTHONPATH VIRTUAL_ENV
cd "$EMPTY"
echo "== uvx --from <wheel> ssv2-mcp --help"
uvx --python 3.13 --from "$WHL" ssv2-mcp --help
echo "== uvx --from <wheel> ssv2-mcp doctor"
doctor=$(AWS_DEFAULT_REGION=$REGION AWS_EC2_METADATA_DISABLED=true uvx --python 3.13 --from "$WHL" ssv2-mcp doctor) \
    || { echo "$doctor"; echo "FAIL: doctor" >&2; exit 1; }
echo "$doctor"
grep -q 'bundled in the wheel' <<<"$doctor" || { echo "FAIL: doctor did not use the bundled checks" >&2; exit 1; }

if [ "${SKIP_E2E:-0}" = 1 ]; then
    echo "PASS (no emulator scan: SKIP_E2E=1)"
    exit 0
fi

# 5. One scan over stdio on the AWS Emulator.
BIN="${AWS_EMULATOR_BIN:-$(command -v aws-emulator || true)}"
[ -x "$BIN" ] || { echo "No aws-emulator binary (set AWS_EMULATOR_BIN, or SKIP_E2E=1)" >&2; exit 2; }
if [ -z "${EMU_PORT:-}" ]; then
    EMU_PORT=$(uv run --quiet --no-project --python 3.13 python -c '
import socket
while True:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    if p != 9797: print(p); break')
fi
[ "$EMU_PORT" != 9797 ] || { echo "Port 9797 is kept for another use; pick another EMU_PORT" >&2; exit 2; }
EMU_DIR="$HOME/.aws/emulator/$EMU_PORT"
ENDPOINT="https://127.0.0.1:$EMU_PORT"
healthy() {
    [ -f "$EMU_DIR/ca.pem" ] && curl -sf --cacert "$EMU_DIR/ca.pem" "$ENDPOINT/__admin/health" >/dev/null
}
if healthy; then
    echo "Something already serves $ENDPOINT; pick another EMU_PORT" >&2; exit 2
fi
echo "== emulator $("$BIN" --version | head -1) on 127.0.0.1:$EMU_PORT"
EMULATOR_TELEMETRY=off "$BIN" -b 127.0.0.1 -p "$EMU_PORT" >"$WORK/aws-emulator.log" 2>&1 &
EMU_PID=$!
for _ in $(seq 120); do healthy && break; sleep 1; done
healthy || { echo "Emulator did not become healthy; see $WORK/aws-emulator.log" >&2; exit 2; }

# As scripts/e2e-emulator.sh: drop real credentials, point every call at the emulator.
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_SECURITY_TOKEN AWS_PROFILE AWS_DEFAULT_PROFILE
export AWS_ENDPOINT_URL="$ENDPOINT" \
       AWS_SHARED_CREDENTIALS_FILE="$EMU_DIR/emulator_credentials" \
       AWS_CONFIG_FILE="$EMU_DIR/config" \
       AWS_CA_BUNDLE="$EMU_DIR/ca.pem" \
       AWS_EC2_METADATA_DISABLED=true \
       AWS_DISABLE_HOST_PREFIX_INJECTION=true \
       AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"

echo "== two s3 scans over stdio, one server start"
uv run --quiet --no-project --python 3.13 --with "$MCP_PIN" --with "$BOTO_PIN" \
    python "$ROOT/scripts/check_wheel_stdio.py" "$WHL" "$EMPTY"
echo "PASS"
