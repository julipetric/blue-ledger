"""The browser engine: a book as one beancount text, checked and computed by pure functions.

Everything runs on the bundled demo. The reference numbers come from the file-based engine
over the same entries, so a difference between the text-backed and the file-backed paths fails
here.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from beancount import loader
from beancount.core import data as bdata
from fastapi.encoders import jsonable_encoder

from scripts import config, lenses, portfolio, settings, vault, views

ROOT = Path(__file__).resolve().parent.parent
VALUATION = "2026-11-30"


@pytest.fixture(scope="module")
def demo() -> str:
    return vault.seed("demo")


@pytest.fixture(scope="module")
def reference(plan, buckets, cfg):
    """The bodies the file-based engine computes for the demo, valued at its last price date."""
    entries, options = portfolio.load_ledger()
    data = views.Data(entries, options, plan, buckets, cfg)
    document = settings.current_document(plan, buckets, cfg)
    with config.valuation_as_of(VALUATION):
        return jsonable_encoder(settings.compute_views(data, document))


def entries_of(text: str):
    entries, errors, options = loader.load_string(text)
    assert errors == [], errors
    return entries, options


def kinds(entries, kind) -> list:
    return [e for e in entries if isinstance(e, kind)]


def posting_key(p):
    cost = p.cost
    return (p.account, p.units.number, p.units.currency,
            (cost.number, cost.currency, cost.date) if cost else None,
            (p.price.number, p.price.currency) if p.price else None)


# --- seeds ---------------------------------------------------------------------------------


def test_demo_seed_is_deterministic_and_flat(demo):
    assert vault.seed("demo") == demo
    assert "include" not in demo and "plugin" not in demo


def test_demo_seed_reloads_to_the_file_ledger(demo):
    stored, options = entries_of(demo)
    original, original_options = portfolio.load_ledger()
    for kind in (bdata.Transaction, bdata.Open, bdata.Commodity, bdata.Price):
        assert len(kinds(stored, kind)) == len(kinds(original, kind)), kind.__name__
    assert options["booking_method"] == original_options["booking_method"]
    assert options["operating_currency"] == original_options["operating_currency"]
    assert [(t.date, [posting_key(p) for p in t.postings]) for t in kinds(stored, bdata.Transaction)] == \
        [(t.date, [posting_key(p) for p in t.postings]) for t in kinds(original, bdata.Transaction)]
    assert any(p.cost for t in kinds(stored, bdata.Transaction) for p in t.postings)


def test_empty_seed_loads_and_holds_only_options():
    text = vault.seed("empty")
    entries, options = entries_of(text)
    assert entries == [] and options["booking_method"].name == "FIFO"
    assert "USD" in options["operating_currency"]
    assert vault.seed("empty") == text


def test_unknown_seed_is_refused():
    with pytest.raises(ValueError):
        vault.seed("other")


# --- views ---------------------------------------------------------------------------------


def test_views_equal_the_file_engine_bodies(demo, reference):
    body = json.loads(vault.call("views", json.dumps({"journal": demo}))
                      )["result"]
    assert body == reference
    assert set(body) == set(views.VIEWS)
    assert "history" not in body


def test_demo_headline_numbers(demo):
    body = vault.views(demo)
    assert [g["pct_filled"] for g in body["goals"]["goals"]] == [100.0, 27.4]
    assert body["snapshot"]["summary"]["current"] == 49398.62


def test_views_default_document_is_the_demo_plan(demo, plan, buckets, cfg):
    assert vault.settings(demo)["settings"] == settings.current_document(plan, buckets, cfg)


def test_views_of_an_empty_book_compute():
    body = vault.views(vault.seed("empty"))
    assert body["goals"]["goals"] == []
    assert body["snapshot"]["summary"]


def test_views_do_not_read_the_environment_files(demo, monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGER_FILE", str(tmp_path / "missing.beancount"))
    monkeypatch.setenv("VALUATION_DATE", "1999-01-01")
    assert vault.views(demo)["goals"]["goals"][0]["pct_filled"] == 100.0


# --- settings ------------------------------------------------------------------------------


def test_settings_of_a_demo_book_is_the_demo_document(demo, plan, buckets, cfg):
    body = vault.settings(demo)
    assert body["settings"] == settings.current_document(plan, buckets, cfg)
    assert "Assets:Broker:Alpha:Cash:USD" in body["choices"]["accounts"]
    assert {l["id"] for l in body["choices"]["lenses"]} >= {"USD", "EUR"}


def test_settings_of_an_empty_book_has_no_goals():
    body = vault.settings(vault.seed("empty"))
    assert body["settings"]["goals"] == [] and body["settings"]["buckets"] == {}
    assert body["settings"]["planning_lens"] == "USD"
    assert body["settings"]["benchmark"] == "cash"
    assert body["choices"]["accounts"] == []


def test_settings_returns_a_stored_document_as_it_is(demo):
    document = {"lenses": ["USD"], "planning_lens": "USD", "benchmark": "cash"}
    assert vault.settings(demo, document)["settings"] == document


def test_validate_settings_normalises(demo):
    document = vault.settings(demo)["settings"]
    assert vault.validate_settings(demo, copy.deepcopy(document)) == document


@pytest.mark.parametrize("document", [
    {"unknown": 1},
    {"planning_lens": "XXX"},
    "not an object",
])
def test_validate_settings_rejects(demo, document):
    with pytest.raises(vault.SettingsError) as exc:
        vault.validate_settings(demo, document)
    assert exc.value.errors


def test_validate_settings_rejects_accounts_the_book_lacks(demo):
    document = vault.settings(demo)["settings"]
    document["goals"][0]["accounts"] = ["Assets:Nowhere"]
    with pytest.raises(vault.SettingsError):
        vault.validate_settings(demo, document)


def test_a_custom_document_changes_the_views(demo):
    document = vault.settings(demo)["settings"]
    document["goals"][0]["amount"] = document["goals"][0]["amount"] * 4
    body = vault.views(demo, document)
    assert body["goals"]["goals"][0]["pct_filled"] != 100.0
    assert body["settings"]["settings"]["goals"][0]["amount"] == document["goals"][0]["amount"]


def test_views_reject_an_invalid_document(demo):
    with pytest.raises(vault.SettingsError):
        vault.views(demo, {"benchmark": "nope"})


# --- the draft gate ------------------------------------------------------------------------

BUY_SELL = """
2026-12-01 * "Buy"
  Assets:Broker:Alpha:Cash:USD  10 USD
  Equity:Funding:Alpha  -10 USD
"""


@pytest.fixture(scope="module")
def lot(demo):
    """An account holding a lot of some commodity, with the commodity and the lot's currency."""
    entries, _ = entries_of(demo)
    for t in kinds(entries, bdata.Transaction):
        for p in t.postings:
            if p.cost and p.account.startswith("Assets:Broker:") and p.units.number > 2:
                return p.account, p.units.currency, p.cost.currency
    raise AssertionError("the demo has no lot")


def lot_draft(lot) -> str:
    account, commodity, cost_ccy = lot
    broker = account.split(":")[2]
    return f"""
2026-12-01 * "Buy {commodity}"
  {account}  1 {commodity} {{10.00 {cost_ccy}}}
  Equity:Funding:{broker}

2026-12-02 * "Sell {commodity}"
  {account}  -1 {commodity} {{}} @ 11.00 {cost_ccy}
  Equity:Funding:{broker}  11.00 {cost_ccy}
  Income:Capital-Gains
"""


def test_a_valid_draft_has_no_errors(demo, lot):
    assert vault.check_draft(demo, lot_draft(lot)) == []


def test_append_books_the_draft_and_keeps_the_book(demo, lot):
    new = vault.append(demo, lot_draft(lot))
    assert new.startswith(demo)
    before, _ = entries_of(demo)
    after, _ = entries_of(new)
    assert len(kinds(after, bdata.Transaction)) == len(kinds(before, bdata.Transaction)) + 2
    sell = next(t for t in kinds(after, bdata.Transaction) if t.date.isoformat() == "2026-12-02")
    lot_posting = next(p for p in sell.postings if p.account == lot[0])
    assert lot_posting.cost.date is not None and lot_posting.units.number == -1
    gain = next(p for p in sell.postings if p.account == "Income:Capital-Gains")
    assert gain.units.number != 0
    assert "{}" not in new[len(demo):]
    # the appended book computes
    assert vault.views(new)["snapshot"]["summary"]
    assert vault.check_draft(new, "") != []


@pytest.mark.parametrize("draft, needle", [
    ('2026-12-01 * "x"\n  Assets:Broker:Alpha:Cash:USD  10 USD\n  Income:Contributions  -5 USD\n', "balance"),
    ('2026-12-01 * "x"\n  Assets:Nowhere  10 USD\n  Income:Contributions\n', "Nowhere"),
    ("2026-12-01 balance Assets:Broker:Alpha:Cash:USD  1 USD\n", "Balance"),
    ('2026-12-01 note Assets:Broker:Alpha:Cash:USD "hi"\n', "Note"),
    ('option "booking_method" "LIFO"\n', "option"),
    ("", "no transactions"),
    ("; only a comment\n", "no transactions"),
])
def test_invalid_drafts_are_rejected(demo, draft, needle):
    errors = vault.check_draft(demo, draft)
    assert errors and any(needle.lower() in e.lower() for e in errors), errors
    with pytest.raises(vault.DraftRejected) as exc:
        vault.append(demo, draft)
    assert exc.value.errors == errors


def test_errors_name_the_draft_line(demo):
    draft = '\n\n2026-12-01 * "x"\n  Assets:Nowhere  10 USD\n  Income:Contributions\n'
    errors = vault.check_draft(demo, draft)
    assert any(e.startswith("draft line 3:") for e in errors), errors


@pytest.mark.parametrize("directive", ["pushtag #trip", "poptag #trip", 'pushmeta source: "x"',
                                       "popmeta source:", "  pushtag #trip", 'include "x.beancount"',
                                       'plugin "beancount.plugins.auto"'])
def test_drafts_may_not_push_or_pop_tags_and_metadata(demo, directive):
    errors = vault.check_draft(demo, directive + "\n" + BUY_SELL)
    assert errors and "pushtag" in errors[0] and "popmeta" in errors[0], errors
    with pytest.raises(vault.DraftRejected):
        vault.append(demo, directive + "\n")


def test_a_bare_carriage_return_does_not_hide_a_directive(demo):
    errors = vault.check_draft(demo, 'x\rinclude "/etc/hostname"\n')
    assert errors and "include" in errors[0]


def test_gate_refuses_multiline_text_fields(demo):
    draft = '2026-12-01 * "a\nb"\n  Assets:Broker:Alpha:Cash:USD  1 USD\n  Equity:Funding:Alpha\n'
    errors = vault.check_draft(demo, draft)
    assert errors and any("line break" in e or "control" in e for e in errors), errors


def test_a_journal_with_a_foreign_directive_is_refused(demo):
    errors = vault.check_draft(demo + '\ninclude "x.beancount"\n', BUY_SELL)
    assert errors
    with pytest.raises(vault.BookError):
        vault.views(demo + '\nplugin "beancount.plugins.auto"\n')


# --- directives on a line with another statement never reach the loader ---------------------

SAME_LINE_PAYLOADS = {
    "plugin-after-option": 'option "title" "x" plugin "tests.sidefx_plugin"\n',
    "plugin-after-price": '2020-01-01 price A 1 USD plugin "tests.sidefx_plugin"\n',
    "plugin-after-open": '2020-01-01 open Assets:A plugin "tests.sidefx_plugin"\n',
    "include-after-price": '2020-01-01 price A 1 USD include "{path}"\n',
    "include-after-option": 'option "title" "x" include "{path}"\n',
}


@pytest.fixture
def probes(tmp_path, monkeypatch):
    """Observes the loader: which imports of the probe plugin and which file reads happen."""
    from tests import sidefx_plugin

    monkeypatch.delitem(sys.modules, "tests.sidefx_plugin", raising=False)
    sidefx_plugin.IMPORTS.clear()
    included = tmp_path / "included.beancount"
    included.write_text("2020-01-01 open Assets:Included", encoding="utf-8")
    opened: list[str] = []
    real = loader.parser.parse_file

    def spy(filename, *args, **kwargs):
        if str(filename) != "<string>" and not hasattr(filename, "read"):
            opened.append(str(filename))
        return real(filename, *args, **kwargs)

    monkeypatch.setattr(loader.parser, "parse_file", spy)
    vault._load.cache_clear()

    class Probes:
        @staticmethod
        def touched() -> list:
            imported = ["imported"] if "tests.sidefx_plugin" in sys.modules else []
            return [*imported, *sidefx_plugin.IMPORTS, *opened]

        @staticmethod
        def text(name: str) -> str:
            return SAME_LINE_PAYLOADS[name].format(path=included.as_posix())

    return Probes


@pytest.mark.parametrize("name", SAME_LINE_PAYLOADS)
def test_same_line_payloads_are_refused_in_a_journal_without_importing_or_reading(demo, probes, name):
    payload = probes.text(name)
    with pytest.raises(vault.BookError):
        vault.views(demo + "\n" + payload)
    with pytest.raises(vault.BookError):
        vault.transactions(demo + "\n" + payload)
    with pytest.raises(vault.BookError):
        vault.settings(demo + "\n" + payload)
    assert vault.check_draft(demo + "\n" + payload, BUY_SELL)
    with pytest.raises(vault.DraftRejected):
        vault.append(demo + "\n" + payload, BUY_SELL)
    assert probes.touched() == []


@pytest.mark.parametrize("name", SAME_LINE_PAYLOADS)
def test_same_line_payloads_are_refused_in_a_draft_without_importing_or_reading(demo, probes, name):
    payload = probes.text(name)
    assert vault.check_draft(demo, payload)
    assert vault.check_draft(demo, BUY_SELL + payload)
    with pytest.raises(vault.DraftRejected):
        vault.append(demo, payload)
    assert probes.touched() == []


def test_a_seed_book_still_loads_and_is_not_refused(probes):
    for kind in vault.SEEDS:
        assert vault.views(vault.seed(kind))
    assert "tests.sidefx_plugin" not in sys.modules


@pytest.mark.parametrize("option", ['"documents" "/etc"', '"plugin_processing_mode" "raw"',
                                    '"insert_pythonpath" "TRUE"', '"render_commas" "TRUE"'])
def test_options_outside_the_book_set_are_refused_before_loading(demo, option):
    text = demo + '\n' + "option " + option + '\n'
    with pytest.raises(vault.BookError):
        vault.views(text)
    assert vault.check_draft(text, BUY_SELL)


# --- a new commodity needs a price ---------------------------------------------------------

NEWCO_BUY = """
2026-12-01 * "Buy NEWCO"
  Assets:Broker:Alpha:NEWCO  1 NEWCO {10 USD}
  Equity:Funding:Alpha
"""


@pytest.fixture(scope="module")
def alpha(demo):
    return vault.append(demo, "2026-11-01 open Assets:Broker:Alpha:NEWCO NEWCO\n")


def test_a_held_commodity_without_a_price_is_rejected(alpha):
    errors = vault.check_draft(alpha, NEWCO_BUY)
    assert errors and "NEWCO" in errors[0] and "price" in errors[0].lower(), errors


def test_the_lot_cost_is_not_a_price(alpha):
    errors = vault.check_draft(alpha, NEWCO_BUY.replace("Equity:Funding:Alpha", "Equity:Funding:Alpha  -10 USD"))
    assert errors and "NEWCO" in errors[0]


def test_a_priced_new_commodity_is_accepted_and_the_views_compute(alpha):
    draft = NEWCO_BUY + "\n2026-12-01 price NEWCO 10 USD\n"
    assert vault.check_draft(alpha, draft) == []
    new = vault.append(alpha, draft)
    assert vault.views(new)["snapshot"]["summary"]


# --- caps ----------------------------------------------------------------------------------

CASH_TX = """
2026-12-0{day} * "Deposit"
  Assets:Broker:Alpha:Cash:USD  1 USD
  Equity:Funding:Alpha
"""


@pytest.mark.parametrize("limit, value", [
    ("MAX_TRANSACTIONS", 1),
    ("MAX_ACCOUNTS", 1),
    ("MAX_COMMODITIES", 1),
    ("MAX_PRICES", 0),
])
def test_books_are_capped(monkeypatch, limit, value):
    empty = vault.seed("empty")
    opens = "2026-01-01 open Assets:Broker:Alpha:Cash:USD USD\n2026-01-01 open Equity:Funding:Alpha USD\n"
    draft = opens + CASH_TX.format(day=1) + CASH_TX.format(day=2) + "2026-12-01 price EUR 1.1 USD\n"
    assert vault.check_draft(empty, draft) == []
    monkeypatch.setattr(vault, limit, value)
    errors = vault.check_draft(empty, draft)
    assert errors and limit.split("_")[1].lower() in errors[0], errors
    with pytest.raises(vault.DraftRejected):
        vault.append(empty, draft)


def test_caps_count_the_book_too(demo, monkeypatch):
    stored = len(kinds(entries_of(demo)[0], bdata.Transaction))
    monkeypatch.setattr(vault, "MAX_TRANSACTIONS", stored)
    errors = vault.check_draft(demo, CASH_TX.format(day=1))
    assert errors and "transactions" in errors[0]


def test_the_default_caps_are_the_documented_ones():
    assert (vault.MAX_TRANSACTIONS, vault.MAX_ACCOUNTS, vault.MAX_COMMODITIES, vault.MAX_PRICES) == \
        (5_000, 1_000, 1_000, 100_000)


# --- an empty book -------------------------------------------------------------------------


def test_an_empty_book_accepts_opens_then_transactions():
    empty = vault.seed("empty")
    draft = """
2026-01-01 open Assets:Bank:Cash USD
2026-01-01 open Equity:Opening USD
2026-01-02 * "Opening balance"
  Assets:Bank:Cash  100 USD
  Equity:Opening
"""
    new = vault.append(empty, draft)
    items = vault.transactions(new)["items"]
    assert [i["narration"] for i in items] == ["Opening balance"]
    assert items[0]["postings"][1]["units"] == "-100"
    assert vault.settings(new)["choices"]["accounts"] == ["Assets:Bank:Cash"]
    assert vault.views(new)["snapshot"]["summary"]


# --- transactions --------------------------------------------------------------------------


def test_transactions_page_newest_first(demo):
    total = len(kinds(entries_of(demo)[0], bdata.Transaction))
    first = vault.transactions(demo, limit=5)
    assert [i["id"] for i in first["items"]] == list(range(total, total - 5, -1))
    assert first["next"] == total - 4
    second = vault.transactions(demo, limit=5, before=first["next"])
    assert [i["id"] for i in second["items"]] == list(range(total - 5, total - 10, -1))
    last = vault.transactions(demo, limit=50, before=6)
    assert last["next"] is None and [i["id"] for i in last["items"]] == [5, 4, 3, 2, 1]


def test_transaction_items_have_the_journal_page_shape(demo, lot):
    new = vault.append(demo, lot_draft(lot))
    sell = vault.transactions(new, limit=1)["items"][0]
    assert set(sell) == {"id", "date", "flag", "payee", "narration", "tags", "postings"}
    assert sell["date"] == "2026-12-02" and isinstance(sell["tags"], list)
    posting = next(p for p in sell["postings"] if p["account"] == lot[0])
    assert set(posting) == {"account", "units", "currency", "cost", "cost_currency", "cost_date",
                            "price", "price_currency"}
    assert posting["units"] == "-1" and posting["cost"] is not None and posting["cost_date"]
    assert posting["price"] == "11.00" and posting["price_currency"] == lot[2]
    buy = vault.transactions(new, limit=1, before=sell["id"])["items"][0]
    plain = next(p for p in buy["postings"] if p["account"].startswith("Equity:Funding"))
    assert plain["cost"] is None and plain["cost_date"] is None and plain["price"] is None


def test_transactions_filter_by_account_prefix(demo):
    only = vault.transactions(demo, limit=20, account="Assets:Broker:Alpha")["items"]
    assert only and all(any(p["account"].startswith("Assets:Broker:Alpha") for p in i["postings"]) for i in only)
    assert vault.transactions(demo, account="Assets:Nowhere") == {"items": [], "next": None}


def test_transaction_ids_are_positions_in_the_journal(demo):
    entries, _ = entries_of(demo)
    txs = kinds(entries, bdata.Transaction)
    item = vault.transactions(demo, limit=1, before=10)["items"][0]
    assert item["id"] == 9 and item["narration"] == txs[8].narration and item["date"] == txs[8].date.isoformat()


# --- the browser entry point ---------------------------------------------------------------


def test_call_wraps_results(demo):
    out = json.loads(vault.call("check_draft", json.dumps({"journal": demo, "draft": BUY_SELL})))
    assert out == {"ok": True, "result": []}
    seeded = json.loads(vault.call("seed", json.dumps({"kind": "empty"})))
    assert seeded == {"ok": True, "result": vault.seed("empty")}


def test_call_reports_rejected_drafts(demo):
    out = json.loads(vault.call("append", json.dumps({"journal": demo, "draft": 'option "x" "y"\n'})))
    assert out["ok"] is False and out["errors"] and isinstance(out["errors"][0], str)


def test_call_reports_invalid_settings(demo):
    out = json.loads(vault.call("validate_settings", json.dumps({"journal": demo, "document": {"nope": 1}})))
    assert out["ok"] is False and any("nope" in e for e in out["errors"])
    out = json.loads(vault.call("views", json.dumps({"journal": demo, "document": {"benchmark": "x"}})))
    assert out["ok"] is False


def test_call_accepts_no_arguments_beyond_the_contract(demo):
    with pytest.raises(TypeError):
        vault.call("seed", json.dumps({"kind": "empty", "extra": 1}))


@pytest.mark.parametrize("name", ["call", "os", "_load", "nonexistent"])
def test_call_dispatches_only_the_contract(name):
    with pytest.raises(ValueError):
        vault.call(name, "{}")


def test_call_encodes_numbers_and_dates_like_the_api(demo):
    text = vault.call("views", json.dumps({"journal": demo}))
    assert json.loads(text)["result"] == json.loads(json.dumps(jsonable_encoder(vault.views(demo))))
    assert "NaN" not in text and "Infinity" not in text
    page = json.loads(vault.call("transactions", json.dumps({"journal": demo, "limit": 1})))
    assert isinstance(page["result"]["items"][0]["date"], str)


def test_encoder_matches_jsonable_encoder():
    import datetime
    sample = {"a": Decimal("1.50"), "b": Decimal("3"), "c": datetime.date(2026, 1, 2), "d": (1, 2),
              "e": {Decimal("2"): {1, }}, "f": None, "g": 1.5, "h": "x"}
    assert json.loads(vault.dumps(sample)) == json.loads(json.dumps(jsonable_encoder(sample)))


# --- what the browser can load -------------------------------------------------------------

BLOCKED = ("psycopg", "psycopg_binary", "redis", "fastapi", "starlette", "pydantic", "httpx", "httpcore",
           "holidays", "backend", "dotenv", "jwt", "uvicorn", "fava", "requests", "pytest")


def test_the_engine_imports_nothing_the_browser_lacks():
    code = f"""
import sys
for name in {BLOCKED!r}:
    sys.modules[name] = None
sys.path.insert(0, {str(ROOT)!r})
from scripts import vault
journal = vault.seed("demo")
assert vault.views(journal)["goals"]
assert vault.transactions(journal, limit=1)["items"]
assert vault.check_draft(journal, "2026-12-01 price EUR 1.1 USD\\n") == []
loaded = {{m.split(".")[0] for m in sys.modules if sys.modules[m] is not None}}
assert not loaded & set({BLOCKED!r}), loaded & set({BLOCKED!r})
"""
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stderr
