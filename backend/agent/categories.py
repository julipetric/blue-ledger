"""What the assistant's consent screen and activity record say about the data it handles.

`CONSENT_VERSION` identifies the text of the consent screen. The assistant can be turned on
only with the current version, so a changed text is agreed to again.

`CATEGORIES` maps each kind of tool result to the label of the data category it belongs to.
A key is a tool name, except `get_view`, which has one key per view (`get_view:<view>`). The
labels name kinds of data, never values; they are the only description of tool results that
the consent screen and the activity record use.

`category_of` gives the category label of one tool call.
"""

from __future__ import annotations

CONSENT_VERSION = 1

VIEWS = ("allocation", "drift", "goals", "targets", "holdings", "totals")

CATEGORIES: dict[str, str] = {
    "get_book_context": "book context (accounts, instruments, dates)",
    **{f"get_view:{view}": f"{view} view" for view in VIEWS},
    "list_transactions": "transactions",
    "run_query": "query results",
    "propose_transaction": "proposed entry",
}


def category_of(name: object, tool_input: object) -> str | None:
    """The category label of the call `name(tool_input)`, or None when the call names no known
    tool or, for `get_view`, no known view."""
    if name == "get_view":
        view = tool_input.get("view") if isinstance(tool_input, dict) else None
        return CATEGORIES.get(f"get_view:{view}") if isinstance(view, str) else None
    return CATEGORIES.get(name) if isinstance(name, str) and ":" not in name else None
