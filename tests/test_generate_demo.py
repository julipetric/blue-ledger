"""The demo dataset is a pure function of the seed: regenerating it reproduces demo/ byte for byte."""

from __future__ import annotations

import subprocess
import sys

import pytest
import yaml

from scripts import config, portfolio
from scripts.generate_demo import BUCKETS, LENSES, PLAN, PRICING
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
    assert yaml.safe_load(config.lenses_file().read_text(encoding="utf-8")) == LENSES
    assert yaml.safe_load(config.pricing_file().read_text(encoding="utf-8")) == PRICING


def test_the_demo_shows_every_rule_state(allocation, plan, cfg):
    states = sorted(r["state"] for r in portfolio.compute_drift(allocation, plan, cfg))
    assert states == ["alert", "ok", "soft"]


def test_the_demo_has_one_goal_reached_and_one_in_progress(entries, options, plan, cfg):
    first, second = portfolio.compute_goals(entries, options, plan, cfg)["goals"]
    assert first["done"] is True
    assert second["done"] is False and 10 < second["pct_filled"] < 90
    assert second["eta_months"] > 0
