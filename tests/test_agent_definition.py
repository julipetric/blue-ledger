"""The agent's definition: the system prompt and the tool schemas the browser and the proxy share."""

from __future__ import annotations

import json
import re
from pathlib import Path

from scripts import vault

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
