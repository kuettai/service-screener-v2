# Releasing Service Screener

A short checklist for the maintainer. Version numbers follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## Checklist

1. **Branch.** `git checkout -b release/X.Y.Z origin/main`.
2. **Bump the version** to `X.Y.Z` in every place below.
   `tests/test_version_consistency.py` fails if they differ.
   - `utils/Config.py`: `ADVISOR['VERSION']`, and `ADVISOR['LAST_UPDATE']` to the release day
     (both show in the report footer).
   - `setup.py`: `version=`.
   - `cloudscape-ui/package.json` and `cloudscape-ui/package-lock.json`:
     `cd cloudscape-ui && npm version X.Y.Z --no-git-tag-version --ignore-scripts`.
   - `CHANGELOG.md`: the newest `## X.Y.Z - YYYY-MM-DD` heading.
3. **CHANGELOG.md.** Move the `[Unreleased]` notes into `## X.Y.Z - YYYY-MM-DD`, grouped as
   Added / Changed / Fixed / Security / Removed, one line each, with full refs such as
   `kuettai/service-screener-v2#120`. Put anything users must act on under
   "Upgrade notes and behaviour changes". Leave an empty `## [Unreleased]` on top.
4. **Rule count.** Check the README count with `scripts/local-gate.sh` (step `rulecount`).
   `python3 scripts/RuleCount.py` rewrites `info.json`, whose per-service counts show in
   the report; run it when checks were added.
5. **Dependencies.** Python pins are exact (`==`). Bump them on purpose (see below), never
   as a side effect. Then refresh the licence list with
   `python3 scripts/third_party_licenses.py` (writes `docs/THIRD_PARTY_LICENSES.md`).
   A pytest test fails when the file misses a dependency; a new release inside a range
   such as `mcp>=1.28.0,<2` does not make it fail. When a file in `adminlte/aws/res/`
   changes, update `BUNDLED` in that script.
6. **Gate.** Run the full local gate, end-to-end scan included, and keep the results block:

   ```bash
   AWS_EMULATOR_BIN=/path/to/aws-emulator scripts/local-gate.sh --e2e --out gate-results.md
   ```

   Get the emulator the way `.github/workflows/e2e-emulator.yml` does (pinned release,
   signature checked). The e2e step picks a free port; never use 9797.
7. **Install check.** In a clean HOME or container: `bash scripts/install.sh --no-ui`, then
   `screener --help`.
8. **Merge** the release pull request into `main`.
Steps 9 to 11 are for the maintainer to run by hand. Agents and CI never create tags or
GitHub releases.

9. **Tag** the merge commit on `main` and push the tag:

   ```bash
   git checkout main && git pull --ff-only
   git tag -a vX.Y.Z -m "Service Screener vX.Y.Z"
   git push origin vX.Y.Z
   ```

10. **GitHub release.** Create a release from tag `vX.Y.Z`; paste the `X.Y.Z` section of
    `CHANGELOG.md` as the notes.
11. **Prebuilt UI.** On the tag, build the Cloudscape UI and attach it, so
    `scripts/install.sh` needs no Node.js (CloudShell users then install without npm):

    ```bash
    git checkout vX.Y.Z
    bash scripts/build-ui-asset.sh          # needs Node.js 22.22+; writes release-assets/
    gh release upload vX.Y.Z release-assets/cloudscape-ui-dist.tar.gz \
      release-assets/cloudscape-ui-dist.tar.gz.sha256
    ```

    `install.sh` takes the asset from the latest release only when its `UI_SOURCE_SHA256`
    equals the hash of the user's `cloudscape-ui` source (`scripts/ui_source_hash.py`), and
    only after the `.sha256` file matches. A clone of `main` whose UI changed after the
    release builds the UI with Node.js instead. Check it in a clean HOME with no Node.js on
    PATH: `bash scripts/install.sh` prints `Using the prebuilt UI`.

## Python dependencies

- `requirements.txt` and `usecases/scheduler/src/infra/requirements.txt` pin exact versions
  of the top-level packages. `usecases/mcp/mcp_server/requirements.txt` keeps the range
  `mcp>=1.28.0,<2` (mcp 2.x breaks the server).
- The pins must install on Python 3.13, the floor `setup.py` sets (`python_requires`), and
  on every version CI tests (3.13 to 3.15).
- `cloudscape-ui/package-lock.json` pins the UI. `scripts/install.sh` and the gate run
  `npm ci`, which installs exactly what the lock file says.

### Bump boto3 and botocore

`boto3` and `botocore` always move together, to the same release (and the `s3transfer`
that boto3 asks for).

botocore carries the AWS API models. Some checks read fields only newer models have, so
never go below 1.44.16 (`bedrockNoAiBudget` needs 1.44.17). Lambda `lambdaRuntimeUpdate`
reads the list of Lambda runtimes from botocore's Lambda model: bumping botocore refreshes
which runtimes count as having a newer version.

1. Find the newest pair: `pip index versions boto3` and `pip index versions botocore`.
2. Set `boto3==A.B.C` and `botocore==A.B.C` in `requirements.txt`. Set `s3transfer` to what
   `pip install boto3==A.B.C` picks.
3. In a fresh venv: `pip install --no-cache-dir -r requirements.txt && pip check`.
4. Run `scripts/local-gate.sh --e2e`. A new botocore can change an API protocol the AWS
   Emulator does not speak yet (Athena's move to rest-json needed emulator 1.0.1288). Then
   bump the emulator in `.github/workflows/e2e-emulator.yml` too.
5. Expect new `lambdaRuntimeUpdate` findings when the model adds runtimes; note them in the
   CHANGELOG.

## The ssv2-mcp wheel and PyPI (owner only)

Agents and CI never upload to PyPI or TestPyPI. Only the owner does, after deciding the
project name and the account. `aws-service-screener` on PyPI belongs to the upstream team
(`aws-gh-ss@amazon.com`); `ssv2-mcp` was free on 2026-12-30.

What the wheel is: `SSV2_MCP_DIST=1` makes `setup.py` build the distribution `ssv2-mcp`
with `mcp==1.30.0` as a dependency, and the scan code copied under `ssv2_mcp/_repo/`
(`BUNDLE_*` in `setup.py`). Without it the build is the clone install, as before. Build
wheels only, never an sdist: an sdist has no `services/`, so a wheel built from it fails.

Every release:

1. `bash scripts/check-wheel.sh` with `AWS_EMULATOR_BIN` set. It builds the wheel in a
   temp folder (`WORK=<dir>` to keep it), checks its contents, runs `--help` and `doctor`
   with no clone, and two s3 scans over stdio on the emulator (one server start, exactly
   one marker stack). It must print `PASS`.
2. The version is `setup.py` `version=`. PyPI never takes the same version twice, so a
   fix after an upload needs a new version. `ssv2-mcp --version` and `doctor` print the
   server version (`ssv2_mcp.__version__`) and this wheel version, e.g.
   `ssv2-mcp 2.0.0 (wheel 2.7.0)`.
3. To bump `mcp`, change `MCP_PIN` in `setup.py` and `scripts/check-wheel.sh`, then
   step 1.

First upload, with trusted publishing (no API token is stored anywhere):

1. Pick the name. For a name other than `ssv2-mcp`, change it in `setup.py` and the
   `ssv2_mcp-*.whl` glob in `scripts/check-wheel.sh`.
2. On pypi.org (and test.pypi.org for a dry run), under Your projects > Publishing, add a
   pending publisher: owner and repository of the GitHub repo that publishes, workflow
   file `publish-wheel.yml`, environment `pypi`.
3. In that repo, add the environment `pypi` (Settings > Environments) with the owner as
   required reviewer.
4. Add `.github/workflows/publish-wheel.yml`, run on a published release. Pin each action
   to a commit SHA as the other workflows do:

   ```yaml
   name: Publish ssv2-mcp
   on:
     release:
       types: [published]
   permissions:
     contents: read
   jobs:
     publish:
       runs-on: ubuntu-latest
       environment: pypi
       permissions:
         id-token: write   # trusted publishing; nothing else
       steps:
         - uses: actions/checkout@<sha> # v4
         - uses: astral-sh/setup-uv@<sha> # v6
         - run: SSV2_MCP_DIST=1 uv build --wheel --python 3.13 --out-dir dist .
         - uses: pypa/gh-action-pypi-publish@<sha> # release/v1
   ```

   Add `repository-url: https://test.pypi.org/legacy/` under the last step for a
   TestPyPI run first.
5. After the upload, in a folder with no clone: `uvx ssv2-mcp doctor`, then update the
   install section of `ssv2_mcp/README.md` to `uvx ssv2-mcp`.
