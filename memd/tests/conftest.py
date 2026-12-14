"""memd/tests sits outside tests/, so tests/conftest.py never applies here."""

import pytest

from tests._fixtures.platform_gating import _platforms_gate_reason


def pytest_collection_modifyitems(items):
    for item in items:
        reason = _platforms_gate_reason(item)
        if reason is not None:
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(autouse=True)
def _isolate_hermes_home(tmp_path, monkeypatch):
    """Never let a test write to the operator's ~/.hermes."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / ".hermes"))
