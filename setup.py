import os
import shutil
from pathlib import Path

from setuptools import setup, find_packages
from setuptools.command.build_py import build_py

HERE = Path(__file__).resolve().parent

# A wheel carries the scan code under ssv2_mcp/_repo/, so `ssv2-mcp` runs with no
# clone (ssv2_mcp.repo_root() falls back to it). Not as top-level packages: a
# top-level `utils` or `services` clashes with other packages in site-packages.
# Only .py and .json files; the simulation/ seed scripts and tests stay out.
BUNDLE_FILES = ('Screener.py', 'constants.py', 'info.json')
BUNDLE_DIRS = ('services', 'utils', 'frameworks')
BUNDLE_SUFFIXES = ('.py', '.json')
BUNDLE_SKIP_DIRS = {'simulation', 'tests', '__pycache__'}

# requirements.txt lines that only the tests need.
TEST_ONLY = {'hypothesis', 'beautifulsoup4'}
# The mcp SDK release the wheel is tested with. 2.x changed the server API.
MCP_PIN = 'mcp==1.30.0'


def bundle_files(root):
    """(source, path inside _repo) for every file the bundled scan reads."""
    root = Path(root)
    for name in BUNDLE_FILES:
        yield root / name, Path(name)
    for top in BUNDLE_DIRS:
        for dirpath, dirnames, filenames in os.walk(root / top):
            dirnames[:] = sorted(d for d in dirnames if d not in BUNDLE_SKIP_DIRS)
            for f in sorted(filenames):
                if f.endswith(BUNDLE_SUFFIXES) and not f.startswith('test_'):
                    src = Path(dirpath) / f
                    yield src, src.relative_to(root)


class BuildPyWithChecks(build_py):
    """build_py that also copies the scan code into ssv2_mcp/_repo/."""

    def run(self):
        # An editable install runs the clone itself; nothing to copy.
        if getattr(self, 'editable_mode', False):
            return super().run()
        # build/lib outlives a build, so a file deleted or renamed since the last
        # build in this clone would still ship. Start from an empty one.
        shutil.rmtree(self.build_lib, ignore_errors=True)
        super().run()
        missing = [n for n in BUNDLE_FILES + BUNDLE_DIRS if not (HERE / n).exists()]
        if missing:
            raise SystemExit('Cannot bundle the checks, not found: ' + ', '.join(missing)
                             + '. Build the wheel from a git clone (see docs/RELEASING.md).')
        dest = Path(self.build_lib) / 'ssv2_mcp' / '_repo'
        shutil.rmtree(dest, ignore_errors=True)
        for src, rel in bundle_files(HERE):
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, out)


def runtime_requirements():
    """The exact pins of requirements.txt, without `-e .` and test-only packages."""
    reqs = []
    for line in (HERE / 'requirements.txt').read_text().splitlines():
        line = line.split('#', 1)[0].strip()
        if not line or line.startswith('-'):
            continue
        if line.split('==', 1)[0].strip().lower() not in TEST_ONLY:
            reqs.append(line)
    return reqs


# SSV2_MCP_DIST=1 builds the stand-alone MCP server for `uvx ssv2-mcp`: its own
# distribution name, and the mcp SDK as a dependency. Without it the build is
# the clone install (requirements.txt's `-e .`), where mcp stays an extra.
MCP_DIST = os.environ.get('SSV2_MCP_DIST') == '1'
install_requires = runtime_requirements() + ([MCP_PIN] if MCP_DIST else [])

setup(
    name='ssv2-mcp' if MCP_DIST else 'ServiceScreenerV2',
    version='2.7.0',
    author='AWS Service Screener',
    author_email='aws-gh-ss@amazon.com',
    url='https://github.com/aws-samples/service-screener-v2/',
    description='An open source guidance tool for AWS environments',
    long_description='Service Screener is an open source tool that runs automated checks on AWS environments and provide recommendations based on the AWS Well Architected Framework. AWS customers can use this tool on their own environments and use the recommendations to improve the Security, Reliability, Operational Excellence, Performance Efficiency and Cost Optimisation of their workloads. This tool aims to complement the AWS Well Architected Tool.',
    license='Apache 2.0 license',
    packages=find_packages(),
    # Data files next to the server code (e.g. a JSON table) ship with it.
    package_data={'ssv2_mcp': ['*.json']},
    python_requires='>=3.13',
    install_requires=install_requires,
    # The MCP server (ssv2_mcp/). requirements.txt installs this package with -e .,
    # so `ssv2-mcp` lands in the venv; `pip install -e '.[mcp]'` adds the mcp SDK.
    entry_points={'console_scripts': ['ssv2-mcp=ssv2_mcp.cli:main']},
    extras_require={'mcp': ['mcp>=1.28.0,<2']},
    cmdclass={'build_py': BuildPyWithChecks},
)
