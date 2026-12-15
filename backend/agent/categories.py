"""What the assistant's consent screen and activity record say about the data it handles.

`CONSENT_VERSION` identifies the text of the consent screen. The assistant can be turned on
only with the current version, so a changed text is agreed to again.

`CONSENT_PROVIDER` is the model provider the consent text names (a key of
`config.LLM_PROVIDERS`). The assistant is available only while the configured provider is that
one, so a setting alone cannot send data to a company the person never agreed to; naming
another provider takes new consent text and a new CONSENT_VERSION.

`CATEGORIES` maps each kind of tool result to the label of the data category it belongs to.
A key is a tool name, except `get_view`, which has one key per view (`get_view:<view>`). The
labels name kinds of data, never values; they are the only description of tool results that
the consent screen and the activity record use.

Besides tool results, three kinds of text reach the model: the person's message, the
assistant's previous reply (as context for the message guard) and the earlier messages of the
conversation, which every request repeats. The person's decision on a proposed entry reaches it
as the answer to that proposal. `CONTEXT_CATEGORIES` labels them.

`category_of` gives the category label of one tool call; `consent_labels` lists every label.
"""

from __future__ import annotations

CONSENT_VERSION = 1
CONSENT_PROVIDER = "anthropic"

VIEWS = ("allocation", "drift", "goals", "targets", "holdings", "totals")

CATEGORIES: dict[str, str] = {
    "get_book_context": "book context (accounts, instruments, dates)",
    **{f"get_view:{view}": f"{view} view" for view in VIEWS},
    "list_transactions": "transactions",
    "run_query": "query results",
    "propose_transaction": "proposed entry",
}


MESSAGE_CATEGORY = "your message"
REPLY_CATEGORY = "the assistant's previous reply"
HISTORY_CATEGORY = "earlier messages of the conversation"
DECISION_CATEGORY = "your decision on a proposed entry"

# In the order the activity record lists them, ahead of the tool results.
CONTEXT_CATEGORIES = (MESSAGE_CATEGORY, REPLY_CATEGORY, HISTORY_CATEGORY, DECISION_CATEGORY)


def consent_labels() -> list[str]:
    """Every label of data that can be sent to the model, in the order the consent screen
    shows them."""
    return [*CONTEXT_CATEGORIES, *CATEGORIES.values()]


def category_of(name: object, tool_input: object) -> str | None:
    """The category label of the call `name(tool_input)`, or None when the call names no known
    tool or, for `get_view`, no known view."""
    if name == "get_view":
        view = tool_input.get("view") if isinstance(tool_input, dict) else None
        return CATEGORIES.get(f"get_view:{view}") if isinstance(view, str) else None
    return CATEGORIES.get(name) if isinstance(name, str) and ":" not in name else None
