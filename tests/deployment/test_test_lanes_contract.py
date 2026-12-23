"""CI must partition the suite without losing coverage or bypassing release gates."""

from __future__ import annotations

from pathlib import Path

import yaml  # type: ignore[import-untyped]


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def test_pytest_markers_are_documented():
    pyproject = (ROOT / "pyproject.toml").read_text()

    assert "[tool.pytest.ini_options]" in pyproject
    assert "slow:" in pyproject
    assert "admin_view:" in pyproject
    assert "external_contract:" in pyproject


def _test_job():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["test-lanes"]


def test_github_actions_pr_uses_fast_test_lane():
    step = _test_job()["steps"][-1]
    assert 'if [ "${{ github.event_name }}" = "pull_request" ]; then' in step["run"]
    assert 'uv run pytest -q -m "not slow" -n 4 --dist "$scheduler" "$@"' in step["run"]


def test_github_actions_pushes_keep_full_test_suite():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    step = jobs["test-lanes"]["steps"][-1]
    assert 'else\n  uv run pytest -q -n 4 --dist "$scheduler" "$@"' in step["run"]
    assert "tests/acceptance/dec6_browser.py" in step["run"]
    assert jobs["test"]["needs"] == "test-lanes"
    assert jobs["test"]["if"] == "always()"
    assert jobs["test"]["steps"][0]["run"] == 'test "${{ needs.test-lanes.result }}" = success'
    assert "test" in jobs["build-and-push"]["needs"]


def test_parallel_lanes_cover_disjoint_paths():
    job = _test_job()
    lanes = job["strategy"]["matrix"]["lane"]
    assert sorted(lanes) == ["acceptance", "core", "staff"]
    script = job["steps"][-1]["run"]
    assert "scheduler=load\n" in script
    assert "core) set -- --ignore=tests/acceptance --ignore=tests/admin_hub --ignore=tests/billing" in script
    assert "staff) set -- tests/admin_hub tests/billing" in script
    assert "acceptance) scheduler=loadfile; set -- tests/acceptance" in script
    assert "*) exit 1" in script
