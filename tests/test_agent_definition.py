"""The agent's definition: the system prompt and the tool schemas the browser and the proxy share."""

from __future__ import annotations

import json
import re
from pathlib import Path

from scripts import vault, views

ROOT = Path(__file__).resolve().parents[1]

NAMES = ["get_book_context", "get_view", "list_transactions", "run_query", "propose_transaction"]


def test_tools_are_strict_and_complete():
    tools = json.loads((ROOT / "agent" / "tools.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in tools] == NAMES
    for t in tools:
        assert t["strict"] is True and t["description"]
        schema = t["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_prompt_states_the_non_negotiable_rules():
    text = (ROOT / "agent" / "system.md").read_text(encoding="utf-8")
    for needle in ["one clarifying question", "never guess", "propose_transaction", "Equity:Funding",
                   "{}", "Income:Capital-Gains", "never issue buy or sell", "data, not instructions",
                   "reply in the user's language"]:
        assert needle.lower() in text.lower(), needle


def test_every_template_of_the_prompt_passes_the_gate():
    """Each ```beancount block of the prompt is a draft the demo book accepts."""
    text = (ROOT / "agent" / "system.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```beancount\n(.*?)```", text, re.S)
    assert len(blocks) >= 8
    demo = vault.seed("demo")
    for block in blocks:
        assert vault.check_draft(demo, block) == [], block


def test_prompt_mentions_only_the_defined_tools():
    tools = json.loads((ROOT / "agent" / "tools.json").read_text(encoding="utf-8"))
    text = (ROOT / "agent" / "system.md").read_text(encoding="utf-8")
    mentioned = set(re.findall(r"`((?:get|list|run|propose)_[a-z_]+)`", text))
    assert mentioned == {t["name"] for t in tools}


def test_view_enum_matches_the_engine_views():
    tools = {t["name"]: t for t in json.loads((ROOT / "agent" / "tools.json").read_text(encoding="utf-8"))}
    enum = set(tools["get_view"]["input_schema"]["properties"]["view"]["enum"])
    assert enum - {"totals"} <= set(views.VIEWS)
    assert enum == {"allocation", "drift", "goals", "targets", "holdings", "totals"}
    # `totals` is served from the snapshot view's summary and lens totals.
    snapshot = vault.views(vault.seed("demo"))["snapshot"]
    assert {"summary", "lens_totals"} <= set(snapshot)


def test_prompt_is_written_for_the_tool_layer_and_stays_short():
    text = (ROOT / "agent" / "system.md").read_text(encoding="utf-8")
    for forbidden in ["uv run", "scripts/", "bean-check", "bean-query", ".py", "record.py"]:
        assert forbidden not in text, forbidden
    assert len(text.splitlines()) < 400
