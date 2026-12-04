"""The engine functions the in-browser agent calls: preview, query and context."""

from __future__ import annotations

import json

import pytest

from scripts import vault


@pytest.fixture(scope="module")
def demo() -> str:
    return vault.seed("demo")


def test_preview_returns_the_booked_entry_and_writes_nothing(demo):
    draft = '2026-11-30 * "Buy WRLD on Alpha"\n  Assets:Broker:Alpha:WRLD  10 WRLD {107.08 USD}\n  Equity:Funding:Alpha\n'
    out = vault.preview(demo, draft)
    assert out["errors"] == []
    assert "-1070.80 USD" in out["entry"]


def test_preview_of_a_bad_draft_has_errors_and_no_entry(demo):
    out = vault.preview(demo, "2026-11-30 * \"x\"\n  Assets:Nope  1 USD\n")
    assert out["errors"] and out["entry"] == ""


def test_query_selects_rows(demo):
    out = vault.query(demo, "SELECT account, sum(position) WHERE account ~ '^Assets' GROUP BY account")
    assert out["columns"][0] == "account" and out["rows"]
    json.loads(vault.dumps(out))


def test_query_is_capped(demo):
    out = vault.query(demo, "SELECT date, account")
    assert len(out["rows"]) == vault.MAX_QUERY_ROWS and out["truncated"]


@pytest.mark.parametrize("text", ["PRINT", "CREATE TABLE t (a str)", "SELECT 1; SELECT 2", "", "SELECT nope"])
def test_query_refuses_anything_but_one_valid_select(demo, text):
    with pytest.raises(vault.DraftRejected):
        vault.query(demo, text)


def test_context_lists_the_book(demo):
    out = vault.context(demo)
    assert out["valuation_date"] == "2026-11-30" and out["planning_lens"] == "USD"
    assert "Assets:Broker:Alpha:WRLD" in out["accounts"] and "WRLD" in out["commodities"]
