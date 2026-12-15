"""One question to the model: the history in the model provider port's message format
(backend/llm/port.py), the request loop and the tool round trips, run to the end of a single
turn.

The collaborators are injected, so the loop runs the same against any provider and against a
scripted fake:

- `send(messages, on_text)` performs one streaming request over the history and returns the
  final message as plain dicts, `{"content": [blocks exactly as the provider returned them],
  "stop_reason": str}`. `on_text(str)` receives text as it streams.
- `book` is the `tools.BookPort` the tools read.
- `on_event(dict)` receives what the browser shows: `{"type": "text", "text"}`,
  `{"type": "activity", "label"}` once per tool call that is accepted, `{"type": "proposal",
  "id", "summary", "entry"}` and finally `{"type": "done", "status"}`. Labels name categories, never values.

The history is append-only while a turn succeeds: assistant `content` is stored exactly as
received, so the blocks that belong to the provider (signed reasoning, for one) go back to it
untouched. A turn that does not finish (refusal, truncation) yields the history as it was before
the question, so the roles always alternate and every `tool_use` has its `tool_result`.
`run_turn` never modifies the list it is given.

A `propose_transaction` call that passes the validation gate ends the turn with status
`proposal`. Its `tool_use` stays unanswered in the returned history: the caller answers it
once the person decides, together with the results in `TurnResult.results`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from backend.agent import tools

# Upper bound of model requests spent on one question.
MAX_STEPS = 8

LIMIT_MESSAGE = "Step limit reached; ask the person how to continue."
SECOND_PROPOSAL_MESSAGE = (
    "Only one entry can be proposed at a time; propose this one again after the person "
    "has answered the first."
)

Send = Callable[[list[dict], Callable[[str], None]], Awaitable[dict]]


@dataclass
class TurnResult:
    """How a turn ended.

    `messages` is the history to keep. `status` is `done`, `proposal` (an entry awaits the
    person), `refused`, `truncated` (the reply was cut off or empty) or `limit` (MAX_STEPS
    requests were spent). `pending` and `tool_use_id` identify the proposed entry and the
    unanswered `tool_use` that carries it. `sent_categories` holds the categories of the tool
    results that went to the model in this turn's requests. `results` are the `tool_result`
    blocks answering the other tool calls of the proposal's message, and `result_categories`
    their categories; they reach the model with the next request."""

    messages: list[dict]
    status: str
    pending: tools.Proposed | None = None
    tool_use_id: str | None = None
    sent_categories: set[str] = field(default_factory=set)
    results: list[dict] = field(default_factory=list)
    result_categories: set[str] = field(default_factory=set)


def _text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def open_question(history: list[dict], text: str) -> list[dict]:
    """A new history: `history` followed by the person's question.

    After the step limit the history ends with a user message of tool results; the question
    joins that message, which keeps the roles alternating. `history` itself is not changed."""
    if history and history[-1]["role"] == "user":
        last = history[-1]
        blocks = [_text_block(last["content"])] if isinstance(last["content"], str) else last["content"]
        return [*history[:-1], {"role": "user", "content": [*blocks, _text_block(text)]}]
    return [*history, {"role": "user", "content": [_text_block(text)]}]


def _is_empty_reply(content: list) -> bool:
    """True for a reply with no blocks or only text blocks without visible text: providers
    reject such an assistant message, so keeping it would fail every later request."""
    return all(
        isinstance(b, dict) and b.get("type") == "text"
        and (not isinstance(b.get("text"), str) or not b["text"].strip())
        for b in content
    )


def _tool_uses(content: list) -> list[dict]:
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]


def _tool_result(use_id: str, content: str, is_error: bool) -> dict:
    block = {"type": "tool_result", "tool_use_id": use_id, "content": content}
    if is_error:
        block["is_error"] = True
    return block


def _label(name: str, category: str) -> str:
    return f"{'Checked' if name == 'propose_transaction' else 'Read'} {category}"


async def run_turn(
    send: Send,
    messages: list[dict],
    book: tools.BookPort,
    on_event: Callable[[dict], None],
    *,
    base: list[dict] | None = None,
    sent: set[str] | None = None,
) -> TurnResult:
    """Runs the turn that answers the last message of `messages` (a user message).

    `base` is the history a refused or truncated turn returns; it defaults to `messages`
    without its last message, and a caller whose question was joined to an earlier user
    message (see `open_question`) passes the history from before the question. `sent` is the
    set of categories to add to: the loop adds the categories of the tool results a request
    carries before it makes that request, so the set is complete even when a request fails.
    Tool results already in `messages` are not inspected. Exceptions from `send` propagate and
    leave `messages` as it was."""
    history = list(messages)
    rollback = list(messages[:-1] if base is None else base)
    sent_categories = set() if sent is None else sent
    unsent: set[str] = set()

    def on_text(chunk: str) -> None:
        on_event({"type": "text", "text": chunk})

    def finish(status: str, **extra: Any) -> TurnResult:
        kept = rollback if extra.pop("discard", False) else history
        on_event({"type": "done", "status": status})
        return TurnResult(kept, status, sent_categories=sent_categories, **extra)

    for step in range(1, MAX_STEPS + 1):
        sent_categories |= unsent
        unsent = set()
        response = await send(list(history), on_text)
        content = response.get("content") if isinstance(response, dict) else None
        if not isinstance(content, list):
            raise ValueError("The model response has no content.")
        reason = response.get("stop_reason")
        uses = _tool_uses(content)

        if reason == "refusal":
            return finish("refused", discard=True)
        if _is_empty_reply(content):
            return finish("truncated", discard=True)
        if reason == "max_tokens":
            if uses:
                return finish("truncated", discard=True)
            history.append({"role": "assistant", "content": content})
            return finish("truncated")
        if reason == "pause_turn":
            history.append({"role": "assistant", "content": content})
            continue
        if reason == "tool_use" and uses:
            history.append({"role": "assistant", "content": content})
            if step == MAX_STEPS:
                history.append({
                    "role": "user",
                    "content": [_tool_result(u["id"], tools.serialise({"error": LIMIT_MESSAGE}), True) for u in uses],
                })
                return finish("limit")
            results: list[dict] = []
            categories: set[str] = set()
            pending: tools.Proposed | None = None
            pending_id: str | None = None
            for use in uses:
                name, tool_input = use.get("name"), use.get("input")
                if pending is not None and name == "propose_transaction":
                    results.append(_tool_result(use["id"], tools.serialise({"error": SECOND_PROPOSAL_MESSAGE}), True))
                    continue
                outcome = await tools.run(name, tool_input, book)
                if outcome.category:
                    on_event({"type": "activity", "label": _label(name, outcome.category)})
                if outcome.proposal is not None:
                    pending, pending_id = outcome.proposal, use["id"]
                    continue
                if outcome.category:
                    categories.add(outcome.category)
                results.append(_tool_result(use["id"], outcome.content, outcome.is_error))
            if pending is not None:
                on_event({"type": "proposal", "id": None, "summary": pending.summary, "entry": pending.entry})
                return finish(
                    "proposal", pending=pending, tool_use_id=pending_id,
                    results=results, result_categories=categories,
                )
            history.append({"role": "user", "content": results})
            unsent = categories
            continue
        # Tool calls under any other stop reason were not completed by the model; they would
        # leave a `tool_use` without a result, so the question is dropped.
        if uses:
            return finish("truncated", discard=True)
        history.append({"role": "assistant", "content": content})
        return finish("done")
    # Only `pause_turn` reaches this point: the last request of the budget ended paused, and
    # the assistant message already in the history is a valid last entry.
    return finish("limit")
