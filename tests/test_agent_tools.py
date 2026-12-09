"""The assistant's tools: input validation, book access, size cap and the proposal path."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend.agent import categories, tools
from scripts import vault

ROOT = Path(__file__).resolve().parents[1]

ENTRY = (
    '2026-11-30 * "Buy WRLD on Alpha" ^buy\n'
    "  Assets:Broker:Alpha:WRLD          10 WRLD {117.10 USD}\n"
    "  Equity:Funding:Alpha\n"
)


class FakeBook:
    """A BookPort that records every call and answers from `results`."""

    def __init__(self, **overrides):
        self.calls: list[tuple] = []
        self.results = {
            "context": {"today": "2026-01-01"},
            "view": {"rows": []},
            "transactions": {"items": [], "next": None},
            "query": {"columns": [], "rows": [], "truncated": False},
            "preview": {"errors": [], "entry": ENTRY},
        }
        self.results.update(overrides)

    async def _answer(self, name, *args):
        self.calls.append((name, *args))
        result = self.results[name]
        if callable(result):
            result = result(*args)
        return result

    async def context(self):
        return await self._answer("context")

    async def view(self, name):
        return await self._answer("view", name)

    async def transactions(self, **kwargs):
        return await self._answer("transactions", kwargs)

    async def query(self, bql):
        return await self._answer("query", bql)

    async def preview(self, draft):
        return await self._answer("preview", draft)


def run(name, tool_input, book):
    return asyncio.run(tools.run(name, tool_input, book))


def raise_(exc):
    def fail(*_args):
        raise exc

    return fail


PROPOSE = {"draft": "raw draft", "summary": "Buy 1 X"}


def test_propose_returns_a_proposal_and_never_writes():
    book = FakeBook()
    out = run("propose_transaction", PROPOSE, book)
    assert out.is_error is False
    assert out.proposal == tools.Proposed(entry=ENTRY, summary=vault.describe(ENTRY))
    assert out.category == "proposed entry"
    assert [c[0] for c in book.calls] == ["preview"]
    assert not hasattr(book, "record")


def test_the_summary_comes_from_the_engine_not_the_model():
    out = run("propose_transaction", {"draft": "d", "summary": "Sell everything"}, FakeBook())
    assert "Sell everything" not in json.dumps(out.proposal.summary)
    assert out.proposal.summary["kind"] == "buy"
    assert "WRLD" in out.proposal.summary["title"]


def test_gate_errors_give_an_error_result_and_no_proposal():
    book = FakeBook(preview={"errors": ["bad"], "entry": ""})
    out = run("propose_transaction", PROPOSE, book)
    assert out.is_error is True and out.proposal is None
    assert "bad" in out.content
    assert out.category == "proposed entry"


def test_a_previewed_entry_that_is_not_text_never_becomes_a_proposal():
    for preview in [
        {"errors": [], "entry": None},
        {"errors": [], "entry": ""},
        {"errors": [], "entry": 5},
        {"entry": ENTRY},
        {"errors": "bad", "entry": ENTRY},
        {"errors": [], "entry": "not beancount at all"},
        {"errors": [], "entry": "; only a comment\n"},
        None,
    ]:
        out = run("propose_transaction", PROPOSE, FakeBook(preview=preview))
        assert out.is_error is True and out.proposal is None, preview


def test_preview_receives_the_raw_draft_text():
    book = FakeBook()
    run("propose_transaction", PROPOSE, book)
    assert book.calls[0] == ("preview", "raw draft")


def test_engine_errors_list_is_joined():
    exc = vault.DraftRejected(["one", "two"])
    book = FakeBook(query=raise_(exc))
    out = run("run_query", {"bql": "SELECT 1"}, book)
    assert out.is_error is True
    assert "one; two" in out.content


def test_a_failing_book_call_is_reported_with_its_message():
    out = run("get_view", {"view": "goals"}, FakeBook(view=raise_(RuntimeError("engine down"))))
    assert out.is_error is True
    assert json.loads(out.content) == {"error": "engine down"}


def test_invalid_input_is_refused_before_any_call():
    book = FakeBook()
    bad = [
        ("get_view", {"view": "secrets"}),
        ("get_view", {"view": "totals", "extra": 1}),
        ("run_query", {}),
        ("run_query", {"bql": ""}),
        ("run_query", {"bql": "  "}),
        ("run_query", {"bql": 5}),
        ("get_book_context", {"a": 1}),
        ("list_transactions", {"account": None, "before": None}),
        ("list_transactions", {"account": None, "before": 1.5, "limit": 10}),
        ("list_transactions", {"account": None, "before": True, "limit": 10}),
        ("list_transactions", {"account": 3, "before": None, "limit": 10}),
        ("list_transactions", {"account": None, "before": None, "limit": "10"}),
        ("list_transactions", {"account": None, "before": None, "limit": True}),
        ("propose_transaction", {"draft": "", "summary": "s"}),
        ("propose_transaction", {"draft": "d", "summary": ""}),
        ("no_such_tool", {}),
        ("run_query", None),
        ("run_query", []),
    ]
    for name, tool_input in bad:
        out = run(name, tool_input, book)
        assert out.is_error is True and out.proposal is None, (name, tool_input)
    assert book.calls == []


def test_oversized_results_are_cut_and_say_so():
    book = FakeBook(view="x" * 100000)
    out = run("get_view", {"view": "allocation"}, book)
    assert len(out.content) <= tools.MAX_RESULT_CHARS
    assert json.loads(out.content)["truncated"] is True


def test_a_status_survives_truncation_of_a_huge_result():
    text = tools.serialise({"status": "recorded", "entry": "E" * 100000})
    assert len(text) <= tools.MAX_RESULT_CHARS
    parsed = json.loads(text)
    assert parsed["status"] == "recorded" and parsed["truncated"] is True


def test_truncation_holds_for_text_that_json_escaping_lengthens():
    text = tools.serialise('"\n' * 60000)
    assert len(text) <= tools.MAX_RESULT_CHARS
    assert json.loads(text)["truncated"] is True


def test_totals_reduces_the_snapshot_view():
    book = FakeBook(view={"summary": {"a": 1}, "lens_totals": {"USD": 2}, "positions": [1, 2, 3]})
    out = run("get_view", {"view": "totals"}, book)
    assert book.calls == [("view", "snapshot")]
    assert json.loads(out.content) == {"summary": {"a": 1}, "lens_totals": {"USD": 2}}


def test_other_views_pass_through_by_name():
    book = FakeBook()
    run("get_view", {"view": "drift"}, book)
    assert book.calls == [("view", "drift")]


def test_list_transactions_clamps_the_limit_and_passes_the_cursor():
    book = FakeBook()
    run("list_transactions", {"account": "Assets:A", "before": 7, "limit": 500}, book)
    run("list_transactions", {"account": None, "before": None, "limit": 0}, book)
    assert book.calls == [
        ("transactions", {"limit": 100, "before": 7, "account": "Assets:A"}),
        ("transactions", {"limit": 1, "before": None, "account": None}),
    ]


def test_get_book_context_and_run_query_reach_the_book():
    book = FakeBook()
    ctx = run("get_book_context", {}, book)
    assert json.loads(ctx.content) == {"today": "2026-01-01"}
    run("run_query", {"bql": "SELECT 1"}, book)
    assert book.calls == [("context",), ("query", "SELECT 1")]


def test_the_tool_names_and_views_match_agent_tools_json():
    defs = json.loads((ROOT / "agent" / "tools.json").read_text(encoding="utf-8"))
    assert sorted(tools.TOOL_NAMES) == sorted(d["name"] for d in defs)
    view = next(d for d in defs if d["name"] == "get_view")["input_schema"]["properties"]["view"]["enum"]
    assert sorted(tools.VIEWS) == sorted(view)


def test_every_result_carries_the_category_of_its_tool():
    book = FakeBook()
    cases = [
        ("get_book_context", {}, "book context (accounts, instruments, dates)"),
        ("get_view", {"view": "drift"}, "drift view"),
        ("get_view", {"view": "totals"}, "totals view"),
        ("list_transactions", {"account": None, "before": None, "limit": 5}, "transactions"),
        ("run_query", {"bql": "SELECT 1"}, "query results"),
        ("propose_transaction", PROPOSE, "proposed entry"),
    ]
    for name, tool_input, label in cases:
        assert run(name, tool_input, book).category == label


def test_a_failed_book_call_keeps_the_category_of_the_data_it_may_carry():
    out = run("run_query", {"bql": "SELECT 1"}, FakeBook(query=raise_(RuntimeError("x"))))
    assert out.is_error and out.category == "query results"


def test_a_call_that_fails_validation_carries_no_category():
    for name, tool_input in [("get_view", {"view": "secrets"}), ("no_such_tool", {}), ("run_query", {})]:
        assert run(name, tool_input, FakeBook()).category == ""


def test_categories_cover_every_tool_and_view():
    keys = set(categories.CATEGORIES)
    assert {"get_book_context", "list_transactions", "run_query", "propose_transaction"} <= keys
    assert {f"get_view:{v}" for v in tools.VIEWS} <= keys
    assert categories.category_of("get_view", {"view": "goals"}) == "goals view"
    assert categories.category_of("get_view", {"view": "secrets"}) is None
    assert categories.category_of("get_view:goals", {}) is None
    assert categories.category_of("nope", {}) is None
