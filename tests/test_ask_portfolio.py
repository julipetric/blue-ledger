"""Agent-facing answers: JSON that matches the engine, read-only, and free of directives."""

from __future__ import annotations

import json
import re

import pytest

from scripts import ask_portfolio as ask, config, portfolio
from tests.conftest import hash_tree

# Imperative and advisory forms that would turn a data payload into a trade instruction.
DIRECTIVE_TOKENS = [
    "buy", "sell", "purchase", "you should", "you must", "i recommend", "we recommend",
    "comprá", "comprar", "comprad", "compre", "compres", "comprés", "compremos",
    "vendé", "vender", "vended", "venda", "vendas", "vendamos",
    "deberías", "debería", "debés", "deberá", "debes", "debe comprar", "debe vender",
    "recomiendo", "recomendamos", "aconsejo", "conviene",
]
DIRECTIVE_RE = re.compile(
    "|".join(rf"(?<!\w){re.escape(t)}(?!\w)" for t in DIRECTIVE_TOKENS), re.IGNORECASE
)


def strings(value):
    """Every string value nested in a JSON-like structure."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


@pytest.fixture(scope="module")
def answers():
    return {topic: fn() for topic, fn in ask.TOPICS.items()}


def test_every_topic_is_json_serialisable_and_names_itself(answers):
    for topic, body in answers.items():
        assert body["topic"] == topic
        assert body["description"]
        json.loads(json.dumps(body, default=str))


def test_allocation_numbers_equal_the_engine(answers, allocation):
    buckets = answers["allocation"]["buckets"]
    assert set(buckets) == set(allocation) - {"_meta"}
    for name, bucket in buckets.items():
        assert bucket["usd"] == allocation[name]["usd"]
        assert bucket["pct"] == round(allocation[name]["pct"], 2)
    assert answers["allocation"]["_meta"] == allocation["_meta"]


def test_drift_equals_the_engine(answers, allocation, plan):
    assert answers["drift"]["rules"] == portfolio.compute_drift(allocation, plan)


def test_ladder_and_milestones_equal_the_engine(answers, ladder, plan):
    assert answers["ladder"]["tiers"] == ladder
    assert answers["milestones"]["milestones"] == portfolio.compute_milestones(ladder, plan)
    assert "estimates" in answers["milestones"]["note"]


def test_buffer_equals_the_engine(answers, allocation, plan):
    expected = portfolio.compute_buffer_status(allocation, plan)
    assert {k: v for k, v in answers["buffer"].items() if k not in ("topic", "description")} == expected


def test_assess_bundles_the_engine_views(answers, allocation, ladder, plan):
    body = answers["assess"]
    assert body["allocation"] == {k: v for k, v in allocation.items() if k != "_meta"}
    assert body["allocation_meta"] == allocation["_meta"]
    assert body["drift_rules"] == portfolio.compute_drift(allocation, plan)
    assert body["ladder"] == ladder
    assert body["milestones"] == portfolio.compute_milestones(ladder, plan)


def test_assess_keeps_the_sovereign_rule_soft(answers):
    states = {r["rule"]: r["state"] for r in answers["assess"]["drift_rules"]}
    assert states["sovereign_range"] == "soft"


def test_answers_do_not_write_any_file():
    before = hash_tree(config.DEMO_DIR)
    for fn in ask.TOPICS.values():
        fn()
    assert hash_tree(config.DEMO_DIR) == before


def test_assess_payload_carries_no_directive_tokens(answers):
    values = list(strings(answers["assess"]))
    assert values, "the payload has string values to inspect"
    offenders = [(v, m.group(0)) for v in values if (m := DIRECTIVE_RE.search(v))]
    assert offenders == []


def test_directive_pattern_catches_english_and_spanish_forms():
    for text in ["Buy more", "SELL now", "you should rebalance", "Comprá GLBX", "vendé todo", "Deberías reducir", "compre ya"]:
        assert DIRECTIVE_RE.search(text), text
    for text in ["Buying power", "bonds sold last year", "selling dollars", "compressed", "Local equity: 8.5% (cap 6%)"]:
        assert not DIRECTIVE_RE.search(text), text


def test_main_prints_each_topic_as_json(capsys):
    for topic in ask.TOPICS:
        assert ask.main([topic]) == 0
        assert json.loads(capsys.readouterr().out)["topic"] == topic


def test_main_rejects_missing_and_unknown_topics(capsys):
    assert ask.main([]) == 1
    assert ask.main(["nope"]) == 1
    assert "Usage" in capsys.readouterr().err


def test_main_reports_engine_errors(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PLAN_FILE", str(tmp_path / "missing.yaml"))
    assert ask.main(["allocation"]) == 1
    assert "ERROR" in capsys.readouterr().err
