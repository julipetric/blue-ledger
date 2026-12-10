"""Executes the assistant's tool calls against a book.

Every input is validated here before the book is touched, because the model's output is
untrusted. No tool writes: `propose_transaction` runs the validation gate through the book
and, when the draft is clean, returns it as a `Proposed` entry for the person to confirm.
The summary of a proposal is read from the booked entry by the engine (`vault.describe`);
the model's own `summary` input is validated and never shown.

A `BookPort` is the book the tools read. Its methods are coroutines:

    context() -> dict
    view(name: str) -> dict
    transactions(*, limit: int, before: int | None, account: str | None) -> dict
    query(bql: str) -> dict
    preview(draft: str) -> {"errors": list[str], "entry": str}
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from backend.agent.categories import VIEWS, category_of
from scripts import vault

# Upper bound, in characters, of the `content` of a tool result.
MAX_RESULT_CHARS = 40000

# Tool names the executor accepts; they match `agent/tools.json`.
TOOL_NAMES = (
    "get_book_context",
    "get_view",
    "list_transactions",
    "run_query",
    "propose_transaction",
)

MIN_LIMIT = 1
MAX_LIMIT = 100


class BookPort(Protocol):
    async def context(self) -> Any: ...

    async def view(self, name: str) -> Any: ...

    async def transactions(self, *, limit: int, before: int | None, account: str | None) -> Any: ...

    async def query(self, bql: str) -> Any: ...

    async def preview(self, draft: str) -> Any: ...


@dataclass(frozen=True)
class Proposed:
    """A draft that passed the gate: `entry` is its booked text and `summary` the engine's
    plain-language reading of it (`vault.describe`)."""

    entry: str
    summary: dict


@dataclass(frozen=True)
class ToolOutcome:
    """The result of one tool call. `content` is the text returned to the model, `proposal`
    is set only by a clean `propose_transaction`, and `category` labels the kind of data the
    result carries (empty when the result holds none)."""

    content: str
    is_error: bool = False
    proposal: Proposed | None = None
    category: str = ""


class InvalidInput(Exception):
    """Input that does not satisfy a tool's schema; the message is shown to the model."""


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _exact_keys(tool_input: object, keys: tuple[str, ...]) -> dict:
    if not isinstance(tool_input, dict):
        raise InvalidInput("The input must be an object.")
    for key in keys:
        if key not in tool_input:
            raise InvalidInput(f"Missing property: {key}.")
    for key in tool_input:
        if key not in keys:
            raise InvalidInput(f"Unexpected property: {key}.")
    return tool_input


def _text(tool_input: dict, key: str) -> str:
    value = tool_input[key]
    if not isinstance(value, str) or not value.strip():
        raise InvalidInput(f"{key} must be a non-empty string.")
    return value


def _validate(name: str, tool_input: object) -> dict:
    """The normalised input of the call; raises InvalidInput. Never touches the book."""
    if name == "get_book_context":
        _exact_keys(tool_input, ())
        return {}
    if name == "get_view":
        data = _exact_keys(tool_input, ("view",))
        if data["view"] not in VIEWS:
            raise InvalidInput(f"view must be one of: {', '.join(VIEWS)}.")
        return {"view": data["view"]}
    if name == "list_transactions":
        data = _exact_keys(tool_input, ("account", "before", "limit"))
        account, before, limit = data["account"], data["before"], data["limit"]
        if account is not None and not isinstance(account, str):
            raise InvalidInput("account must be a string or null.")
        if before is not None and not _is_int(before):
            raise InvalidInput("before must be an integer or null.")
        if not _is_int(limit):
            raise InvalidInput("limit must be an integer.")
        return {"account": account, "before": before, "limit": min(MAX_LIMIT, max(MIN_LIMIT, limit))}
    if name == "run_query":
        data = _exact_keys(tool_input, ("bql",))
        return {"bql": _text(data, "bql")}
    if name == "propose_transaction":
        data = _exact_keys(tool_input, ("draft", "summary"))
        return {"draft": _text(data, "draft"), "summary": _text(data, "summary")}
    raise InvalidInput(f"Unknown tool: {name}.")


def serialise(value: Any) -> str:
    """`value` as compact JSON text of at most MAX_RESULT_CHARS characters.

    A longer result is replaced by a JSON object holding a prefix of its text and
    `"truncated": true`, so the model sees that the data is incomplete. A `status` string of
    the result survives the cut: it says how an operation ended."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    status = value.get("status") if isinstance(value, dict) else None
    kept_status = {"status": status[:100]} if isinstance(status, str) else {}
    keep = MAX_RESULT_CHARS
    while True:
        wrapped = json.dumps(
            {"truncated": True, **kept_status, "text": text[:keep]},
            ensure_ascii=False, separators=(",", ":"),
        )
        if len(wrapped) <= MAX_RESULT_CHARS:
            return wrapped
        # JSON escaping can lengthen the prefix, so shrink until the wrapper fits.
        keep -= max(1, len(wrapped) - MAX_RESULT_CHARS)


def _failure(message: str, category: str = "") -> ToolOutcome:
    return ToolOutcome(serialise({"error": message}), is_error=True, category=category)


async def _propose(draft: str, book: BookPort) -> Proposed:
    verdict = await book.preview(draft)
    errors = verdict.get("errors") if isinstance(verdict, dict) else None
    if not isinstance(errors, list):
        raise RuntimeError("The validation gate gave no verdict; nothing was proposed.")
    if errors:
        raise vault.DraftRejected([str(e) for e in errors])
    entry = verdict.get("entry")
    if not isinstance(entry, str) or not entry.strip():
        raise RuntimeError("The validation gate returned no entry; nothing was proposed.")
    return Proposed(entry=entry, summary=vault.describe(entry))


async def run(name: str, tool_input: Any, book: BookPort) -> ToolOutcome:
    """Runs one tool call.

    A call that fails validation or whose book operation raises yields `is_error=True` with a
    readable message. Validation failures carry no category; later failures keep the tool's
    category, since an engine message can quote book text."""
    try:
        valid = _validate(name, tool_input)
    except InvalidInput as exc:
        return _failure(str(exc))
    category = category_of(name, valid) or ""
    try:
        if name == "get_book_context":
            return ToolOutcome(serialise(await book.context()), category=category)
        if name == "get_view":
            if valid["view"] == "totals":
                snapshot = await book.view("snapshot")
                result = {"summary": snapshot["summary"], "lens_totals": snapshot["lens_totals"]}
            else:
                result = await book.view(valid["view"])
            return ToolOutcome(serialise(result), category=category)
        if name == "list_transactions":
            return ToolOutcome(serialise(await book.transactions(**valid)), category=category)
        if name == "run_query":
            return ToolOutcome(serialise(await book.query(valid["bql"])), category=category)
        proposal = await _propose(valid["draft"], book)
        return ToolOutcome(
            serialise({"status": "awaiting confirmation"}), proposal=proposal, category=category
        )
    except vault.DraftRejected as exc:
        return _failure("; ".join(exc.errors), category)
    except Exception as exc:  # a failing book call is the model's to read, never a crash
        return _failure(str(exc) or "The tool failed.", category)
