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


@pytest.fixture(scope="session", autouse=True)
def dashboard_page_stand_in(tmp_path_factory):
    """Serve a minimal dashboard page when dashboard/dist has not been built.

    API tests request dashboard routes (/map, /results, ...) and check that the server answers with the page.
    They test the server, not the build, so they must not depend on `npm run build` having run (CI's Python
    job does not build the dashboard). The browser tests in tests/e2e need, and use, the real build.
    """
    if (REPO_ROOT / "dashboard" / "dist" / "index.html").is_file():
        yield
        return
    import backend.api_server as srv

    stand_in = tmp_path_factory.mktemp("dashboard_dist")
    (stand_in / "index.html").write_text(
        '<!DOCTYPE html><html><head><title>ARGUS</title></head><body><div id="root"></div></body></html>',
        encoding="utf-8",
    )
    original = srv.DIST_DIR
    srv.DIST_DIR = stand_in
    try:
        yield
    finally:
        srv.DIST_DIR = original
