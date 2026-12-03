"""The demo dataset is a pure function of the seed: regenerating it reproduces demo/ byte for byte."""

from __future__ import annotations

import subprocess
import sys

import pytest

from scripts import config
from scripts.generate_demo import BUCKETS, CORE_TARGET_USD, PLAN, RESERVE_TARGET_USD
from tests.conftest import hash_tree


@pytest.mark.slow
def test_seed_42_regenerates_the_committed_demo_byte_for_byte(tmp_path):
    out = tmp_path / "demo"
    # A subprocess keeps the generator's environment changes out of this process.
    result = subprocess.run(
        [sys.executable, "-m", "scripts.generate_demo", "--seed", "42", "--out", str(out)],
        cwd=config.REPO_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr

    generated, committed = hash_tree(out), hash_tree(config.DEMO_DIR)
    assert set(generated) == set(committed)
    assert [name for name in committed if generated[name] != committed[name]] == []


def test_committed_configs_come_from_the_generator_constants(plan, buckets):
    assert plan == PLAN
    assert buckets == BUCKETS
    assert PLAN["ladder"][0]["target_usd"] == CORE_TARGET_USD
    assert PLAN["ladder"][1]["target_usd"] == RESERVE_TARGET_USD
