"""Shared setup for the integration suite in tests/.

Several tests need the OPA binary and skip without it. CI sets ARGUS_REQUIRE_OPA=1 so a
missing or misconfigured binary fails the run instead of silently skipping the gate tests.
"""

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def pytest_configure(config):
    if os.environ.get("ARGUS_REQUIRE_OPA") != "1":
        return
    from local_engine.paths import find_opa_binary

    if not find_opa_binary():
        raise pytest.UsageError(
            "ARGUS_REQUIRE_OPA=1 but no OPA binary was found. Set OPA_BIN to the pinned opa binary; "
            "without it the verification-gate tests would be skipped."
        )
