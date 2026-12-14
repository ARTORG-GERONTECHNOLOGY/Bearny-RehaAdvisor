""".github/actions/fetch-assets: retries transient failures with jitter and fails fast without secrets."""

import re
import subprocess
from pathlib import Path

import pytest

# Skipped in the django container, which mounts only backend/; runs on the host and in CI.
_FETCH_ASSETS = Path(__file__).resolve().parents[3] / ".github" / "actions" / "fetch-assets" / "action.yml"

_skip_fetch_assets = pytest.mark.skipif(
    not _FETCH_ASSETS.exists(),
    reason="fetch-assets action not accessible from this test environment (run on host)",
)


def _fetch_assets_script():
    lines = _FETCH_ASSETS.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "run: |") + 1
    return "\n".join(line[8:] for line in lines[start:]) + "\n"


def _run_retry(command, attempts=3):
    retry_fn = re.search(r"^retry\(\) \{.*?^\}$", _fetch_assets_script(), re.S | re.M).group(0)
    script = "\n".join(
        [
            "sleep() { echo slept=$1; }",
            f"ATTEMPTS={attempts}",
            "calls=0",
            retry_fn,
            command,
            "retry step",
            "rc=$?",
            "echo calls=$calls",
            "exit $rc",
        ]
    )
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)


@_skip_fetch_assets
def test_fetch_assets_retry_succeeds_after_transient_failures():
    result = _run_retry('step() { calls=$((calls + 1)); [ "$calls" -ge 3 ]; }')

    assert result.returncode == 0
    assert "calls=3" in result.stdout
    assert result.stdout.count("::warning::Attempt") == 2
    first, second = (int(n) for n in re.findall(r"slept=(\d+)", result.stdout))
    assert 5 <= first <= 10
    assert 15 <= second <= 30


@_skip_fetch_assets
def test_fetch_assets_retry_gives_up_after_attempts():
    result = _run_retry("step() { calls=$((calls + 1)); false; }")

    assert result.returncode == 1
    assert "calls=3" in result.stdout
    assert "::error::Failed after 3 attempts" in result.stdout


@_skip_fetch_assets
def test_fetch_assets_fails_fast_without_secrets(tmp_path):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "SSH_KEY": "", "HOST": "", "USERNAME": "", "ATTEMPTS": "3"}

    result = subprocess.run(
        ["bash", "-c", _fetch_assets_script()], capture_output=True, text=True, env=env, cwd=tmp_path, timeout=10
    )

    assert result.returncode == 1
    assert "is not available in this run" in result.stdout
    assert not (tmp_path / ".ssh" / "deploy_key").exists()
