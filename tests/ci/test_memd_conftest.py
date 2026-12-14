"""memd/tests sits outside tests/, so tests/conftest.py never applies to it (HER-14)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

PROBE = """
import pytest


def test_home_is_temporary(tmp_path):
    from hermes_constants import get_hermes_home
    assert get_hermes_home().resolve().is_relative_to(tmp_path.resolve())


@pytest.mark.platforms("not {host}")
def test_foreign_host_only():
    raise AssertionError("a test gated to another OS ran")
"""


def test_memd_conftest_isolates_hermes_home_and_gates_foreign_hosts(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    shutil.copy(REPO / "memd" / "tests" / "conftest.py", suite / "conftest.py")
    host = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    (suite / "test_probe.py").write_text(PROBE.format(host=host), encoding="utf-8")
    (suite / "pytest.ini").write_text("[pytest]\nmarkers = platforms: host gate\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "-c", str(suite / "pytest.ini"), "--basetemp", str(tmp_path / "base"), str(suite)],
        cwd=suite, capture_output=True, text=True, timeout=120,
        env={**os.environ, "PYTHONPATH": str(REPO), "HERMES_HOME": str(tmp_path / "operator-home")},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed, 1 skipped" in result.stdout
