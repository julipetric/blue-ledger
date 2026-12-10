"""Shared fixtures.

Every test runs against the bundled demo dataset: the data-location variables are removed
from the environment when the session starts, so the defaults of ``scripts.config`` apply.
The demo files are hashed before and after the session; any difference fails it, so no test
can leave a modified demo behind.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

import pytest

from scripts import config as engine_config, lenses, portfolio

DATA_ENV_VARS = (
    "LEDGER_FILE", "YEAR_FILE", "PRICES_DIR", "PLAN_FILE", "BUCKETS_FILE", "PRICING_FILE",
    "CHECK_FILE", "SNAPSHOT_LOG", "FX_HISTORY_CSV", "CONTRIBUTIONS_CSV", "PENDING_DIR",
    "VALUATION_DATE", "LENSES_FILE", "CONFIG_WRITABLE",
)


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: takes tens of seconds (still runs by default)")
    for var in DATA_ENV_VARS:
        os.environ.pop(var, None)


# beancount's loader writes `.<name>.picklecache` beside a ledger it loads (git-ignored). The
# cache records the absolute paths of the files it was built from, so a copied cache would
# serve the original ledger's entries, and it is not part of the dataset.
LOADER_CACHE = "*.picklecache"


def hash_tree(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*")) if path.is_file() and not path.match(LOADER_CACHE)
    }


@pytest.fixture(scope="session", autouse=True)
def demo_untouched():
    """The demo dataset is byte-identical at the end of the session to what it was at the start."""
    before = hash_tree(engine_config.DEMO_DIR)
    yield
    after = hash_tree(engine_config.DEMO_DIR)
    assert after == before, "a test modified files under demo/"


@pytest.fixture(scope="session")
def data():
    """(entries, options, plan, buckets) of the demo, loaded once."""
    return portfolio.load_data()


@pytest.fixture(scope="session")
def entries(data):
    return data[0]


@pytest.fixture(scope="session")
def options(data):
    return data[1]


@pytest.fixture(scope="session")
def plan(data):
    return data[2]


@pytest.fixture(scope="session")
def buckets(data):
    return data[3]


@pytest.fixture(scope="session")
def cfg():
    return lenses.load()


@pytest.fixture(scope="session")
def allocation(entries, options, plan, buckets, cfg):
    return portfolio.compute_allocation(entries, options, plan, buckets, cfg)


@pytest.fixture
def ledger_copy(tmp_path, monkeypatch):
    """A private copy of the demo ledger and prices, selected through the environment.

    The ledger includes ``../prices/<year>.beancount``, so both directories are copied
    side by side. Returns the copy's root.
    """
    skip = shutil.ignore_patterns(LOADER_CACHE)
    shutil.copytree(engine_config.DEMO_DIR / "ledger", tmp_path / "ledger", ignore=skip)
    shutil.copytree(engine_config.DEMO_DIR / "prices", tmp_path / "prices", ignore=skip)
    monkeypatch.setenv("LEDGER_FILE", str(tmp_path / "ledger" / "main.beancount"))
    monkeypatch.setenv("YEAR_FILE", str(tmp_path / "ledger" / "2026.beancount"))
    monkeypatch.setenv("VALUATION_DATE", engine_config.DEMO_END)
    return tmp_path


@pytest.fixture(scope="module")
def vault_db_url():
    """A disposable Postgres database with the `auth` shim and every migration applied, in order.

    The server is named by TEST_DATABASE_URL; each module that asks for this fixture gets its
    own database and drops it at the end. Tests that need it are skipped without the variable.
    """
    server = os.environ.get("TEST_DATABASE_URL")
    if not server:
        pytest.skip("TEST_DATABASE_URL is not set")
    import uuid

    psycopg = pytest.importorskip("psycopg")
    from psycopg.conninfo import make_conninfo

    root = Path(__file__).resolve().parent.parent
    scripts = [root / "tests" / "sql" / "auth_shim.sql", *sorted((root / "supabase" / "migrations").glob("*.sql"))]
    name = f"bl_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(f'create database "{name}"')
    url = make_conninfo(server, dbname=name)
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            for path in scripts:
                conn.execute(path.read_text(encoding="utf-8"))
        yield url
    finally:
        with psycopg.connect(server, autocommit=True) as admin:
            admin.execute(f'drop database "{name}" with (force)')


BL_API_TEST_PASSWORD = "bl-api-test-password"


@pytest.fixture(scope="module")
def bl_api_url(vault_db_url):
    """Connection URL of `vault_db_url`'s database as the restricted `bl_api` role.

    The migrations create `bl_api` without login; roles belong to the cluster, so giving it a
    password here is idempotent across the databases of one test server.
    """
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    import psycopg

    with psycopg.connect(vault_db_url, autocommit=True) as conn:
        conn.execute(f"alter role bl_api login password '{BL_API_TEST_PASSWORD}'")
    params = conninfo_to_dict(vault_db_url)
    return make_conninfo(**{**params, "user": "bl_api", "password": BL_API_TEST_PASSWORD})
