"""Tests need the CAP service (LGHD_ODATA_URL) and PostgreSQL (LGHD_PG). Without them they are
skipped, unless LGHD_REQUIRE_SERVICES=1 (CI), where a missing service fails the run."""

import os

import pytest

from lghd import db, erp


def _up() -> str | None:
    try:
        erp.wait_ready(timeout=5)
    except Exception as e:  # noqa: BLE001
        return f"CAP service not reachable at {erp.BASE}: {e}"
    try:
        db.connect().close()
    except Exception as e:  # noqa: BLE001
        return f"PostgreSQL not reachable at {db.DSN}: {e}"
    return None


@pytest.fixture(scope="session")
def services():
    why = _up()
    if why:
        if os.environ.get("LGHD_REQUIRE_SERVICES") == "1":
            pytest.fail(why)
        pytest.skip(why)


@pytest.fixture
def clean(services):
    erp.reset()
    db.reset_all()
