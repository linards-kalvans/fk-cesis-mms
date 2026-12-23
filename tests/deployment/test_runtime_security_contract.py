"""Protect image scanning and the production-only dependency build contract."""

import os
import subprocess
import sys
from pathlib import Path
import re

import yaml  # type: ignore[import-untyped]


ROOT = Path(__file__).resolve().parents[2]


#def test_runtime_uses_the_same_digest_pinned_python_as_builder():
#    dockerfile = (ROOT / "Dockerfile").read_text()
#    assert re.search(r"ARG PYTHON_IMAGE=python:3\.14\.[^\s@]+@sha256:[a-f0-9]{64}", dockerfile)
#    assert "FROM ${PYTHON_IMAGE} AS builder" in dockerfile
#    assert "FROM ${PYTHON_IMAGE} AS runtime" in dockerfile


def test_collectstatic_cannot_implicitly_reinstall_dev_dependencies():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "RUN .venv/bin/python manage.py collectstatic" in dockerfile
    assert "RUN uv run python manage.py collectstatic" not in dockerfile
    assert 'CMD ["python", "-c", "import urllib.request;' in dockerfile


def test_pdf_native_dependencies_are_explicit_and_build_time_only():
    dockerfile = (ROOT / "Dockerfile").read_text()
    # Native text shaping is required by the default-off PDF renderer. The
    # OpenSSL triple refreshes trixie base packages whose security fixes landed
    # after the base image snapshot (CVE-2026-107494, CVE-2026-124709). Keep the
    # exception narrow: no curl/dev tools/recommends/blanket OS upgrade.
    assert dockerfile.count("apt-get install") == 1
    command = re.search(
        r"apt-get install -y --no-install-recommends\s*\\\n(.*?)\s*\\\n"
        r"\s*&& rm -rf /var/lib/apt/lists/\*", dockerfile, re.S,
    )
    assert command is not None
    # Line continuations inside the captured block must not become tokens.
    assert set(command.group(1).replace("\\", " ").split()) == {
        "libpango-1.0-0", "libpangoft2-1.0-0", "libharfbuzz-subset0", "fonts-dejavu-core", "zlib1g", "libzstd1",
        "openssl", "libssl3t64", "openssl-provider-legacy",
    }
    assert "apt-get upgrade" not in dockerfile
    assert dockerfile.index("apt-get install") < dockerfile.index("USER app")


def test_ci_scans_before_registry_login_and_push_without_rebuilding():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    assert "packages" not in workflow["permissions"]
    job = workflow["jobs"]["build-and-push"]
    assert "github.event_name != 'pull_request'" in job["if"]
    assert job["permissions"]["packages"] == "write"
    steps = job["steps"]
    build = next(i for i, s in enumerate(steps) if "docker/build-push-action@" in s.get("uses", ""))
    scan = next(i for i, s in enumerate(steps) if "bash scripts/scan-runtime-image.sh" in s.get("run", ""))
    login = next(i for i, s in enumerate(steps) if "docker/login-action@" in s.get("uses", ""))
    push = next(i for i, s in enumerate(steps) if "docker push" in s.get("run", ""))
    assert build < scan < login < push
    assert steps[build]["with"]["load"] is True
    assert steps[build]["with"].get("push", False) is False
    assert "continue-on-error" not in steps[scan]
    assert "docker build" not in steps[push]["run"]


def test_scanner_is_pinned_and_reports_unfixed_without_a_docker_socket():
    script = (ROOT / "scripts/scan-runtime-image.sh").read_text()
    assert re.search(r"scanner=aquasec/trivy:0\.76\.1@sha256:[a-f0-9]{64}", script)
    assert "set -euo pipefail" in script
    assert "docker image save" in script
    assert "/var/run/docker.sock" not in script
    assert "--ignorefile ''" in script
    assert "--ignore-unfixed" not in script
    assert 'jq -e \'length == 0\'' in script


def test_collectstatic_without_runtime_pdf_libraries():
    """The slim builder has Python dependencies but no native renderer."""
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy, sys; sys.modules['weasyprint'] = None; "
            "runpy.run_path('manage.py', run_name='__main__')",
            "collectstatic", "--noinput", "--dry-run", "--verbosity=0",
        ],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHON_DOTENV_DISABLED": "1",
            "DATABASE_URL": "sqlite://:memory:",
            "DJANGO_DEBUG": "false",
            "DJANGO_SECRET_KEY": "build-time-not-secret",
        },
        check=True,
    )
