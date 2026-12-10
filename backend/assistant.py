"""The assistant: questions, proposals and their outcome, streamed over Server-Sent Events.

| route                                           | success                                         |
|-------------------------------------------------|-------------------------------------------------|
| `POST /api/me/assistant/messages`               | 200 SSE; body `{text, conversation_id?}`        |
| `POST /api/me/assistant/proposals/{id}/record`  | 200 SSE (the conversation continues)            |
| `POST /api/me/assistant/proposals/{id}/discard` | 200 SSE (the conversation continues)            |
| `POST /api/me/assistant/conversations/{id}/close` | 204                                           |

A frame is `event: <type>` and `data: <json object with that type>`. `POST .../messages` starts
with `{"type": "conversation", "id"}` (a conversation that is new exists, empty, from then on)
and Record and Discard with `{"type": "decision", "status": "recorded" | "declined" |
"conflict"}`. The events of the loop (backend/agent/loop.py) follow: `text`, `activity`,
`proposal` (its `id` is the proposal to record or discard) and `done`. A message the guard
declines ends the stream with `{"type": "declined", "message"}` and a failure with
`{"type": "error", "message"}`; every stream ends with exactly one of `done`, `declined` and
`error`. The `proposal` and `done` events come after the conversation has been saved.

Checks run in this order, each answering before the next costs anything: configuration (503),
body size (413) and shape (422), the assistant switched on with the current consent text
(403), the conversation (404), the declined-message quota and the question quota, both read
without counting (429), the guard (messages only), the question being counted (429), the spend
reservation (429), and then the model request. Record and Discard check the size of the
history (409), the proposals of the conversation (409) and the day's decision quota (429)
before the spend reservation. Quotas and the spend cap fail closed (503 when Redis cannot be
reached; backend/chat_limits.py). With the assistant off no route sends anything.

Conversations are stored encrypted (backend/store.py). A turn takes a snapshot of the book,
runs without a database transaction open, and saves its history in one short transaction; the
history of a turn that fails is not saved. A turn that ends with a proposal stores the entry
(with the version of the book it was prepared against) and, in a trailing user message, the
results of the other tool calls of the same assistant message. Record and Discard answer the
proposal's tool call first in that message and continue with the next model request:

- Record settles the proposal `pending -> recorded` and appends the entry to the book in one
  transaction. A book that moved since the proposal (its version differs from the proposal's
  base version) or an entry the gate refuses against the current book settles it as
  `conflict` and appends nothing. A proposal that was already settled answers 409 with no model call.
- The tool result sent to the model is `{"status": "recorded"}`, `{"status": "declined"}` or
  `{"status": "conflict", "message": ...}`.

A conversation holds at most MAX_QUESTIONS questions, MAX_HISTORY_BYTES of messages and
MAX_PROPOSALS proposals, and takes no new message while a proposal of it awaits an answer
(409). The answer to the last allowed proposal is accepted; a proposal that its continuation
adds beyond the bound cannot be answered, and the conversation can only be closed.

Spend: every upstream request, the guard's classifier request included, reserves its worst
case against the global daily cap before it is sent and settles to the usage the upstream
reports (backend/chat_limits.py). The worst case counts every byte of the request as an input
token (a token is at least one byte) written to the cache, and the output cap as output; for a
model with fallbacks it also carries FALLBACK_PRICE_FACTOR. A
request the upstream rejects with an HTTP status, or that fails locally before anything is
sent, generated nothing and gives its reservation back; any other failure keeps it. A
reservation refused in the middle of a turn ends it with an `error` event. The worst case of
a model with fallbacks counts the request as read by two attempts (a declined one and the
fallback model's). A reply that reports `usage.iterations` settles entry by entry, a declined
attempt included, with the fallback model's attempt at FALLBACK_PRICE_FACTOR times the price
of the assistant model (`reply_cost`).

A turn that has started runs to its end and saves even when the client disconnects.

Activity (backend/store.py): one `assistant_sent` per HTTP request that reaches Anthropic,
"Sent to Anthropic: " and the labels of the data it carries (backend/agent/categories.py). The
row is committed before the first upstream request of the HTTP request, the guard's included,
and its description is extended before each later request that carries more data, so a
request that fails or is cut off after sending leaves its row;
`message_declined` per message the guard declines for its scope; `proposal_recorded`,
`proposal_discarded` and `proposal_conflict` per proposal outcome. Descriptions name
categories, never values.

Errors carry fixed messages: text from the upstream, the engine or the database is never
returned. The exception is logged with its traceback on the server.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from math import ceil
from typing import Any

import anthropic
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from backend import auth, chat_limits, me
from backend import guard as message_guard
from backend.agent import categories, loop, tools
from backend.agent.categories import CONSENT_VERSION
from backend.store import Proposal, VersionConflict
from scripts import config, vault

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 32 * 1024
MAX_QUESTIONS = 10
MAX_PROPOSALS = 20
MAX_HISTORY_BYTES = 600 * 1024
MAX_TOKENS = 8000
EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that take server-side refusal fallbacks.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-sonnet-5-5"})
CACHE_WRITE_FACTOR = Decimal("1.25")
CACHE_READ_FACTOR = Decimal("0.1")
# A fallback model may cost more than the model the prices describe; the reservation of a model
# that has fallbacks covers it.
FALLBACK_PRICE_FACTOR = Decimal("1.25")
# Bytes the guard's request holds beyond its system prompt and the escaped texts: the wrapper
# tags and the request envelope. Escaping makes `&` five characters.
GUARD_ENVELOPE_BYTES = 512
GUARD_ESCAPE_FACTOR = 5

NOT_AVAILABLE = "the assistant is not available"
ASSISTANT_OFF = "the assistant is off or its consent text changed: turn it on in Privacy & data"
NO_CONVERSATION = "no such conversation"
NO_PROPOSAL = "no such proposal"
PENDING_PROPOSAL = "an entry awaits your answer: record or discard it first"
CONVERSATION_FULL = "this conversation is full: start a new one"
TOO_MANY_PROPOSALS = "this conversation has had too many proposed entries: start a new one"
ALREADY_ANSWERED = "this entry was already answered"
CANNOT_ANSWER = "this entry can no longer be answered"
CONFLICT_MESSAGE = "The portfolio changed since this entry was prepared."
UPSTREAM_FAILED = "the assistant could not answer; try again later"
BUSY = "the assistant is busy; try again shortly"
OVERLOADED = "the assistant is overloaded; try again shortly"
TURN_FAILED = "the assistant failed; try again later"
DECLINED_ACTIVITY = "Message declined: outside the assistant's scope"

router = APIRouter(prefix="/api/me/assistant")

Emit = Callable[[dict], None]


def upstream() -> anthropic.AsyncAnthropic:
    """The client for the Messages API. Retries are off: a retried request would be billed
    again behind the reservation that covers one."""
    return anthropic.AsyncAnthropic(max_retries=0)


@lru_cache(maxsize=1)
def _assets() -> tuple[str, list[dict[str, Any]], int]:
    """The system prompt, the tools and the byte size of both together."""
    folder = config.REPO_ROOT / "agent"
    system = (folder / "system.md").read_text(encoding="utf-8")
    definitions = json.loads((folder / "tools.json").read_text(encoding="utf-8"))
    return system, definitions, len(system.encode()) + len(json.dumps(definitions).encode())


# --- spend ---------------------------------------------------------------------------------


def usage_cost(usage: Any, price_in: Decimal, price_out: Decimal, factor: Decimal = Decimal(1)) -> int:
    """Micro-USD of a usage record, rounded up. Counts the upstream did not report are zero."""
    def count(name: str) -> int:
        return getattr(usage, name, None) or 0

    total = (count("input_tokens") * price_in
             + count("cache_creation_input_tokens") * price_in * CACHE_WRITE_FACTOR
             + count("cache_read_input_tokens") * price_in * CACHE_READ_FACTOR
             + count("output_tokens") * price_out)
    return ceil(total * factor)


def _worst_case(request_bytes: int, max_tokens: int, price_in: Decimal, price_out: Decimal,
                factor: Decimal = Decimal(1), attempts: int = 1) -> int:
    """The most a request can cost: every byte a cache-write input token, read by `attempts`
    attempts, and a full reply, times `factor`."""
    return ceil((attempts * request_bytes * price_in * CACHE_WRITE_FACTOR + max_tokens * price_out) * factor)


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def assets_size() -> int:
    """Bytes of the system prompt and the tool definitions every request carries."""
    return _assets()[2]


def model_worst_case(messages: list[dict], model: str | None = None,
                     prices: tuple[Decimal, Decimal] | None = None) -> int:
    """The worst case of a model request over `messages`. By default the configured model at
    the environment's prices, and 503 when those are not set; `model` and `prices` (USD per
    million input and output tokens) price a request to another model."""
    price_in, price_out = prices or (config.chat_price_input(), config.chat_price_output())
    if price_in is None or price_out is None:
        raise chat_limits.Limited(503, NOT_AVAILABLE)
    # A model with fallbacks bills a declined attempt and then the fallback model's attempt,
    # which settles at the margin: both read the request.
    fallbacks = (model or config.chat_model()) in FALLBACK_MODELS
    return _worst_case(_json_bytes(messages) + _assets()[2], MAX_TOKENS, price_in, price_out,
                       FALLBACK_PRICE_FACTOR if fallbacks else Decimal(1), 2 if fallbacks else 1)


def guard_worst_case(text: str, previous_reply: str | None,
                     prices: tuple[Decimal, Decimal] | None = None) -> int:
    """The worst case of the guard's request; `prices` default to the environment's."""
    price_in, price_out = prices or (config.guard_price_input(), config.guard_price_output())
    if price_in is None or price_out is None:
        raise chat_limits.Limited(503, NOT_AVAILABLE)
    texts = len(text.encode()) + len((previous_reply or "")[:message_guard.PREVIOUS_REPLY_CHARS].encode())
    size = len(message_guard.SYSTEM_PROMPT.encode()) + GUARD_ESCAPE_FACTOR * texts + GUARD_ENVELOPE_BYTES
    return _worst_case(size, message_guard.MAX_TOKENS, price_in, price_out)


def _http(exc: chat_limits.Limited) -> HTTPException:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return HTTPException(status_code=exc.status, detail=exc.message, headers=headers)


async def _reserve(user_key: str, micro_usd: int) -> chat_limits.Reservation:
    try:
        return await run_in_threadpool(chat_limits.reserve, user_key, micro_usd)
    except chat_limits.Limited as exc:
        raise _http(exc) from exc


async def _release_unsent(reservation: chat_limits.Reservation, exc: BaseException, sent: bool) -> None:
    """Give a reservation back when the request certainly generated nothing: the upstream
    answered with an HTTP status error, or building the request failed locally (ValueError or
    TypeError before anything was sent). Connection errors and timeouts keep it, because the
    request may have reached the API and been billed."""
    local = not sent and isinstance(exc, (ValueError, TypeError))
    if (isinstance(exc, anthropic.APIStatusError) and not sent) or local:
        await run_in_threadpool(reservation.release)


# --- the guard's client --------------------------------------------------------------------


class GuardClient:
    """The client the guard calls, wrapped to see its request: whether it was attempted and the
    usage the upstream reported."""

    def __init__(self, client: Any):
        self._client = client
        self.attempted = False
        self.usage: Any = None
        self.error: BaseException | None = None

    def with_options(self, **options: Any) -> Any:
        return _GuardRequests(self, self._client.with_options(**options))


class _GuardRequests:
    """`client.with_options(...)` of a `GuardClient`; its `messages.create` records into the owner."""

    def __init__(self, owner: GuardClient, client: Any):
        self._owner = owner
        self._client = client
        self.messages = self

    async def create(self, **kwargs: Any) -> Any:
        self._owner.attempted = True
        try:
            response = await self._client.messages.create(**kwargs)
        except BaseException as exc:
            self._owner.error = exc
            raise
        self._owner.usage = response.usage
        return response


# --- the model request ---------------------------------------------------------------------


def _request_kwargs(model: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    system, definitions, _ = _assets()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "tools": definitions,
        "messages": messages,
        "output_config": {"effort": EFFORT},
        "cache_control": {"type": "ephemeral"},
    }
    if model in FALLBACK_MODELS:
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    return kwargs


def _fell_back(final: Any) -> bool:
    """Whether a fallback model produced any of the reply."""
    if any(getattr(block, "type", None) == "fallback" for block in final.content):
        return True
    iterations = getattr(final.usage, "iterations", None) or []
    return any(getattr(entry, "type", None) == "fallback_message" for entry in iterations)


async def stream_reply(
    client: Any, model: str, messages: list[dict[str, Any]], on_text: Callable[[str], None],
    on_start: Callable[[], None] = lambda: None,
) -> Any:
    """One streaming request of the assistant: `on_start()` once the stream is open and
    `on_text(chunk)` for each piece of text. Returns the final message of the SDK."""
    async with client.beta.messages.stream(**_request_kwargs(model, messages)) as stream:
        on_start()
        async for chunk in stream.text_stream:
            on_text(chunk)
        return await stream.get_final_message()


def reply_dict(final: Any) -> dict:
    """The final message as plain dicts, the blocks exactly as the API returned them."""
    return {
        "content": [block.to_dict(mode="json") for block in final.content],
        "stop_reason": final.stop_reason,
    }


def reply_cost(final: Any, price_in: Decimal, price_out: Decimal, model: str | None = None) -> int:
    """Micro-USD of the final message.

    A message that reports `usage.iterations` is settled entry by entry: every entry except a
    compaction is billed, a declined attempt included. The entry of a fallback model's attempt
    (`fallback_message`, or a `message` of a model other than `model`) is priced at
    FALLBACK_PRICE_FACTOR times the price of the assistant model. Without iterations the
    message's usage settles as a whole, at that factor when a fallback model produced any of
    the reply."""
    entries = [e for e in getattr(final.usage, "iterations", None) or []
               if getattr(e, "type", None) != "compaction"]
    if not entries:
        factor = FALLBACK_PRICE_FACTOR if _fell_back(final) else Decimal(1)
        return usage_cost(final.usage, price_in, price_out, factor)
    total = 0
    for entry in entries:
        served_by = getattr(entry, "model", None)
        dearer = getattr(entry, "type", None) == "fallback_message" or (
            model is not None and served_by is not None and served_by != model)
        total += usage_cost(entry, price_in, price_out, FALLBACK_PRICE_FACTOR if dearer else Decimal(1))
    return total


class _AssistantOff(Exception):
    """The assistant was switched off, or its consent text changed, while a turn ran."""


class _SentLog:
    """The `assistant_sent` activity row of one HTTP request that reaches Anthropic.

    `sent` holds the categories of the data the request has carried or is about to carry.
    `sync` writes the row, or rewrites its description when `sent` grew, in a transaction of
    its own that commits before the upstream request it precedes is made."""

    def __init__(self, user: auth.User, sent: set[str] | None = None):
        self._user = user
        self.sent: set[str] = set() if sent is None else sent
        self._id: int | None = None
        self._written: str | None = None

    def _write(self, description: str) -> None:
        with me.account(self._user) as store:
            if self._id is None:
                self._id = store.log("assistant_sent", description)
            else:
                store.update_activity(self._id, description)
        self._written = description

    async def sync(self) -> None:
        description = _sent_description(self.sent)
        if description != self._written:
            await run_in_threadpool(self._write, description)


class _Sender:
    """`loop.Send` over the Messages API: one streaming request per call.

    Each request first checks with `allowed` that the assistant is still on, records in the
    activity log the data it carries, then reserves its worst case; the first request uses
    `first`, the reservation the route made before the stream began. The reply comes back as
    plain dicts, the blocks exactly as the API returned them."""

    def __init__(self, client: Any, user_key: str, first: chat_limits.Reservation | None,
                 allowed: Callable[[], bool], sent_log: _SentLog):
        self._client = client
        self._user_key = user_key
        self._first = first
        self._allowed = allowed
        self._log = sent_log

    async def __call__(self, messages: list[dict], on_text: Callable[[str], None]) -> dict:
        model = config.chat_model()
        price_in, price_out = config.chat_price_input(), config.chat_price_output()
        if price_in is None or price_out is None:
            raise chat_limits.Limited(503, NOT_AVAILABLE)
        reservation, self._first = self._first, None
        try:
            if not await run_in_threadpool(self._allowed):
                raise _AssistantOff
            await self._log.sync()
        except BaseException:
            if reservation is not None:
                await run_in_threadpool(reservation.release)
            raise
        if reservation is None:
            reservation = await run_in_threadpool(
                chat_limits.reserve, self._user_key, model_worst_case(messages))
        started = False

        def mark_started() -> None:
            nonlocal started
            started = True

        try:
            final = await stream_reply(self._client, model, messages, on_text, mark_started)
        except BaseException as exc:
            await _release_unsent(reservation, exc, started)
            raise
        await run_in_threadpool(reservation.settle, reply_cost(final, price_in, price_out, model))
        return reply_dict(final)


# --- the book the tools read ---------------------------------------------------------------


class Book:
    """A `tools.BookPort` over a snapshot of a user's journal. The views of the snapshot are
    computed once, on first use."""

    def __init__(self, journal: str, settings: dict | None):
        self._journal = journal
        self._settings = settings
        self._views: dict | None = None

    async def context(self) -> Any:
        return await run_in_threadpool(vault.context, self._journal)

    async def view(self, name: str) -> Any:
        if self._views is None:
            self._views = await run_in_threadpool(vault.views, self._journal, self._settings)
        return self._views[name]

    async def transactions(self, *, limit: int, before: int | None, account: str | None) -> Any:
        return await run_in_threadpool(vault.transactions, self._journal, limit, before, account)

    async def query(self, bql: str) -> Any:
        return await run_in_threadpool(vault.query, self._journal, bql)

    async def preview(self, draft: str) -> Any:
        return await run_in_threadpool(vault.preview, self._journal, draft)


# --- what a request works on ---------------------------------------------------------------


@dataclass
class _Session:
    """The state a model-bound request reads once, in one short transaction."""

    user: auth.User
    conversation_id: uuid.UUID
    new: bool
    sandbox: bool
    history: list[dict]
    journal: str
    version: int
    settings: dict | None
    proposals: int = 0

    @property
    def key(self) -> str:
        return str(self.user.id)


def _expired(expires_at: datetime | None) -> bool:
    return expires_at is not None and expires_at <= datetime.now(timezone.utc)


def _require_configured() -> None:
    if not chat_limits.enabled():
        raise HTTPException(status_code=503, detail=NOT_AVAILABLE)


def _identifier(value: Any, name: str) -> uuid.UUID:
    try:
        if not isinstance(value, str):
            raise ValueError(name)
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{name} must be an identifier") from exc


def _require_consent(store: Any) -> Any:
    """The preferences of the user; 403 unless the assistant is on with the current consent text."""
    prefs = store.preferences()
    if not prefs.assistant_enabled or prefs.consent_version != CONSENT_VERSION:
        raise HTTPException(status_code=403, detail=ASSISTANT_OFF)
    return prefs


def _consent_current(user: auth.User) -> bool:
    """Whether the assistant is on with the current consent text, read now."""
    with me.account(user) as store:
        prefs = store.preferences()
        return prefs.assistant_enabled and prefs.consent_version == CONSENT_VERSION


def _load(user: auth.User, conversation_id: uuid.UUID | None) -> _Session:
    """The session of a request; 403 unless the assistant is on with the current consent text,
    404 for a conversation that does not exist (or is another user's), 404 without a book."""
    with me.account(user) as store:
        prefs = _require_consent(store)
        book = me.require_book(store)
        history: list[dict] = []
        new = conversation_id is None
        if conversation_id is not None:
            conversation = store.conversation(conversation_id)
            if conversation is None or _expired(conversation.expires_at):
                raise HTTPException(status_code=404, detail=NO_CONVERSATION)
            history = conversation.messages
        return _Session(
            user=user, conversation_id=conversation_id or uuid.uuid4(), new=new,
            sandbox=user.anonymous or prefs.sandbox, history=history,
            journal=book.journal, version=book.version, settings=store.settings(),
            proposals=0 if new else store.count_proposals(conversation_id),
        )


# --- reading a history ---------------------------------------------------------------------


def _blocks(message: dict) -> list[dict]:
    content = message["content"]
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def previous_reply(history: list[dict]) -> str | None:
    """The text of the last assistant message, or None."""
    for message in reversed(history):
        if message["role"] == "assistant":
            text = "\n".join(b.get("text", "") for b in _blocks(message) if b.get("type") == "text")
            return text or None
    return None


def _questions(history: list[dict]) -> int:
    """User messages that are not only tool results."""
    return sum(
        1 for m in history
        if m["role"] == "user" and any(b.get("type") != "tool_result" for b in _blocks(m))
    )


def _unanswered(history: list[dict]) -> bool:
    """Whether the last assistant message holds a `tool_use` no later message answers."""
    for index in range(len(history) - 1, -1, -1):
        if history[index]["role"] != "assistant":
            continue
        uses = {b["id"] for b in _blocks(history[index]) if b.get("type") == "tool_use"}
        answered: set[str] = set()
        if index + 1 < len(history):
            answered = {b["tool_use_id"] for b in _blocks(history[index + 1]) if b.get("type") == "tool_result"}
        return not uses <= answered
    return False


def _pending_results(history: list[dict], tool_use_id: str) -> tuple[list[dict], list[dict], dict] | None:
    """`(before, siblings, assistant message)` of a history that ends with the unanswered
    `tool_use` `tool_use_id` and the trailing user message of the results of its sibling calls;
    None for any other history."""
    if len(history) < 2 or history[-1]["role"] != "user" or history[-2]["role"] != "assistant":
        return None
    assistant, trailing = history[-2], history[-1]
    if not any(b.get("type") == "tool_use" and b.get("id") == tool_use_id for b in _blocks(assistant)):
        return None
    siblings = _blocks(trailing)
    if any(b.get("type") != "tool_result" or b.get("tool_use_id") == tool_use_id for b in siblings):
        return None
    return history[:-1], siblings, assistant


def _sibling_categories(assistant: dict, siblings: list[dict]) -> set[str]:
    """The categories of the data in the results of the sibling calls, read from the calls
    they answer."""
    calls = {b["id"]: b for b in _blocks(assistant) if b.get("type") == "tool_use"}
    found: set[str] = set()
    for result in siblings:
        call = calls.get(result["tool_use_id"])
        if call is not None and call.get("name") != "propose_transaction":
            label = categories.category_of(call.get("name"), call.get("input"))
            if label:
                found.add(label)
    return found


def _sent_description(sent: set[str]) -> str:
    """The activity description of a request that carried the data labelled `sent`."""
    context = [label for label in categories.CONTEXT_CATEGORIES if label in sent]
    return "Sent to Anthropic: " + ", ".join([*context, *sorted(sent - set(context))])


# --- the turn ------------------------------------------------------------------------------

_TASKS: set[asyncio.Task] = set()


def _frame(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


def _public_failure(exc: BaseException) -> str:
    """The fixed message that stands for a failure; the exception's own text is not used."""
    if isinstance(exc, chat_limits.Limited):
        return exc.message
    if isinstance(exc, _AssistantOff):
        return ASSISTANT_OFF
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 429:
            return BUSY
        if exc.status_code == 529 or exc.type == "overloaded_error":
            return OVERLOADED
        return UPSTREAM_FAILED
    if isinstance(exc, anthropic.APIError):
        return UPSTREAM_FAILED
    return TURN_FAILED


def _launch(work: Callable[[Emit], Awaitable[None]]) -> StreamingResponse:
    """Run `work` as a task of its own and stream what it emits.

    The task is independent of the response: it runs to its end when the client goes away, so
    a turn that has started is saved. The stream ends with the task."""
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def emit(event: dict) -> None:
        queue.put_nowait(_frame(event))

    async def run() -> None:
        try:
            await work(emit)
        except Exception as exc:
            log.error("an assistant request failed", exc_info=True)
            emit({"type": "error", "message": _public_failure(exc)})
        finally:
            queue.put_nowait(None)

    task = asyncio.get_running_loop().create_task(run())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)

    async def frames() -> AsyncIterator[str]:
        while (item := await queue.get()) is not None:
            yield item

    return StreamingResponse(
        frames(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _close(client: Any) -> None:
    if client is None:
        return
    try:
        await client.close()
    except Exception:
        log.debug("the upstream client did not close cleanly", exc_info=True)


@dataclass
class _Outcome:
    """What a request leaves in the database: the history to keep (None keeps what is stored)
    and the proposal of a turn that ended with one."""

    history: list[dict] | None
    proposal: tuple[str, tools.Proposed, int] | None = None


def _persist(session: _Session, outcome: _Outcome) -> uuid.UUID | None:
    """Save `outcome` in one transaction: the conversation and the proposal. A conversation
    closed while the request ran is not recreated."""
    with me.account(session.user) as store:
        history = outcome.history
        if history is None and session.new:
            history = []
        proposal_id = None
        if history is not None and (session.new or store.conversation(session.conversation_id) is not None):
            store.save_conversation(session.conversation_id, history, store.preferences().retention)
            if outcome.proposal is not None:
                tool_use_id, proposed, base_version = outcome.proposal
                proposal_id = store.add_proposal(
                    session.conversation_id, tool_use_id, proposed.entry, proposed.summary, base_version)
    return proposal_id


async def _drive(
    session: _Session, client: Any, first: chat_limits.Reservation | None, messages: list[dict],
    base: list[dict], sent_log: _SentLog, emit: Emit,
) -> None:
    """Run the turn that answers the last of `messages`, then save it and emit its end.

    `base` is the history a refused or truncated turn keeps; a turn that fails keeps the stored
    history. `sent_log` holds the data the request already carries and writes its activity row
    before each upstream request."""
    sender = _Sender(client, session.key, first, lambda: _consent_current(session.user), sent_log)
    held: list[dict] = []

    def on_event(event: dict) -> None:
        if event["type"] in ("proposal", "done"):
            held.append(event)
        else:
            emit(event)

    result: loop.TurnResult | None = None
    failure: str | None = None
    try:
        result = await loop.run_turn(sender, messages, Book(session.journal, session.settings), on_event,
                                     base=base, sent=sent_log.sent)
    except Exception as exc:
        log.error("an assistant turn failed", exc_info=True)
        failure = _public_failure(exc)
    finally:
        await _close(client)

    outcome = _Outcome(history=None)
    if result is not None:
        outcome.history = result.messages
        if result.status == "proposal" and result.pending is not None and result.tool_use_id is not None:
            outcome.history = [*result.messages, {"role": "user", "content": result.results}]
            outcome.proposal = (result.tool_use_id, result.pending, session.version)
    proposal_id = await run_in_threadpool(_persist, session, outcome)
    if failure is None and outcome.proposal is not None and proposal_id is None:
        failure = TURN_FAILED  # the conversation was closed while the turn ran
    if failure is not None:
        emit({"type": "error", "message": failure})
        return
    for event in held:
        if event["type"] == "proposal":
            event = {**event, "id": str(proposal_id)}
        emit(event)


# --- messages ------------------------------------------------------------------------------


async def _declined(session: _Session, client: Any, message: str, *, scope: bool, emit: Emit) -> None:
    """End a stream with a message the guard declined; `scope` says it was declined for its
    scope, which the activity record states."""
    emit({"type": "conversation", "id": str(session.conversation_id)})
    await _close(client)
    await run_in_threadpool(_persist_without_turn, session, DECLINED_ACTIVITY if scope else None)
    emit({"type": "declined", "message": message})


def _persist_without_turn(session: _Session, declined: str | None) -> None:
    with me.account(session.user) as store:
        if session.new:
            store.save_conversation(session.conversation_id, [], store.preferences().retention)
        if declined:
            store.log("message_declined", declined)


async def _failed(session: _Session, client: Any, message: str, *, emit: Emit) -> None:
    emit({"type": "conversation", "id": str(session.conversation_id)})
    await _close(client)
    await run_in_threadpool(_persist_without_turn, session, None)
    emit({"type": "error", "message": message})


@router.post("/messages")
async def post_message(request: Request, user: auth.User = Depends(me.guard)):
    _require_configured()
    body = await me.read_object(request, MAX_BODY_BYTES)
    me.only(body, "text", optional=("conversation_id",))
    text = body["text"]
    if not isinstance(text, str):
        raise HTTPException(status_code=422, detail="text must be text")
    requested = body.get("conversation_id")
    conversation_id = None if requested is None else _identifier(requested, "conversation_id")

    session = await run_in_threadpool(_load, user, conversation_id)
    if _unanswered(session.history):
        raise HTTPException(status_code=409, detail=PENDING_PROPOSAL)
    if (_questions(session.history) >= MAX_QUESTIONS
            or _json_bytes(session.history) > MAX_HISTORY_BYTES):
        raise HTTPException(status_code=409, detail=CONVERSATION_FULL)
    if session.proposals >= MAX_PROPOSALS:
        raise HTTPException(status_code=409, detail=TOO_MANY_PROPOSALS)
    try:
        await run_in_threadpool(chat_limits.check_declined, session.key)
        await run_in_threadpool(chat_limits.check_questions, session.key, session.sandbox)
    except chat_limits.Limited as exc:
        raise _http(exc) from exc

    try:
        cleaned = message_guard.clean(text)
    except message_guard.Refused as refused:
        notice = refused.message
        return _launch(lambda emit: _declined(session, None, notice, scope=False, emit=emit))

    previous = previous_reply(session.history)
    client = upstream()
    watched = GuardClient(client)
    sent_log = _SentLog(user, {categories.MESSAGE_CATEGORY} | ({categories.REPLY_CATEGORY} if previous else set()))
    refusal: message_guard.Refused | None = None
    try:
        reservation = await _reserve(session.key, guard_worst_case(cleaned, previous))
        try:
            await sent_log.sync()
        except BaseException:
            await run_in_threadpool(reservation.release)
            raise
        try:
            cleaned = await message_guard.check(watched, cleaned, previous)
        except message_guard.Refused as refused:
            refusal = refused
        except BaseException as exc:
            await _release_unsent(reservation, exc, False)
            raise
        price_in, price_out = config.guard_price_input(), config.guard_price_output()
        if watched.usage is not None and price_in is not None and price_out is not None:
            await run_in_threadpool(reservation.settle, usage_cost(watched.usage, price_in, price_out))
        elif watched.error is None:
            await run_in_threadpool(reservation.release)
        else:
            await _release_unsent(reservation, watched.error, False)
    except BaseException:
        await _close(client)
        raise

    if refusal is not None:
        if refusal.reason == "unavailable":
            log.error("the message guard is unavailable", exc_info=refusal)
            return _launch(lambda emit: _failed(session, client, refusal.message, emit=emit))
        try:
            await run_in_threadpool(chat_limits.count_declined, session.key)
        except chat_limits.Limited as exc:
            await _close(client)
            raise _http(exc) from exc
        return _launch(lambda emit: _declined(session, client, refusal.message, scope=True, emit=emit))

    messages = loop.open_question(session.history, cleaned)
    try:
        await run_in_threadpool(chat_limits.count_question, session.key, session.sandbox)
    except chat_limits.Limited as exc:
        await _close(client)
        raise _http(exc) from exc
    try:
        first = await _reserve(session.key, model_worst_case(messages))
    except HTTPException:
        await _close(client)
        raise

    if session.history:
        sent_log.sent.add(categories.HISTORY_CATEGORY)

    async def work(emit: Emit) -> None:
        emit({"type": "conversation", "id": str(session.conversation_id)})
        await _drive(session, client, first, messages, session.history, sent_log, emit)

    return _launch(work)


# --- proposals -----------------------------------------------------------------------------


def _load_proposal(user: auth.User, proposal_id: uuid.UUID) -> tuple[_Session, Proposal, list, list, dict]:
    """The session of a proposal's conversation and what its history leaves to answer: 403 with
    the assistant off, 404 for an unknown proposal, 409 for one that is no longer pending."""
    with me.account(user) as store:
        prefs = _require_consent(store)
        book = me.require_book(store)
        proposal = store.proposal(proposal_id)
        if proposal is None:
            raise HTTPException(status_code=404, detail=NO_PROPOSAL)
        conversation = store.conversation(proposal.conversation_id)
        if conversation is None or _expired(conversation.expires_at):
            raise HTTPException(status_code=404, detail=NO_CONVERSATION)
        if proposal.status != "pending":
            raise HTTPException(status_code=409, detail=ALREADY_ANSWERED)
        pending = _pending_results(conversation.messages, proposal.tool_use_id)
        if pending is None:
            raise HTTPException(status_code=409, detail=CANNOT_ANSWER)
        before, siblings, assistant = pending
        session = _Session(
            user=user, conversation_id=proposal.conversation_id, new=False,
            sandbox=user.anonymous or prefs.sandbox, history=conversation.messages,
            journal=book.journal, version=book.version, settings=store.settings(),
            proposals=store.count_proposals(proposal.conversation_id),
        )
        return session, proposal, before, siblings, assistant


def proposal_answer(status: str) -> str:
    body: dict[str, Any] = {"status": status}
    if status == "conflict":
        body["message"] = CONFLICT_MESSAGE
    return tools.serialise(body)


def _settle(session: _Session, proposal: Proposal, before: list[dict], siblings: list[dict],
            accept: bool) -> tuple[str, str, int, list[dict]]:
    """Settle the proposal and, for Record, append its entry, in one transaction that also
    stores the history with the answer to the proposal's tool call. Returns the outcome, the
    book's journal and version afterwards and the history; 409 when the proposal was already
    settled, 403 when the assistant was switched off or its consent text changed since the
    proposal was loaded (the proposal stays pending)."""
    with me.account(session.user) as store:
        _require_consent(store)
        book = me.require_book(store)
        if not accept:
            status = "discarded"
        elif book.version != proposal.base_version:
            status = "conflict"
        else:
            status = "recorded"
        if not store.settle_proposal(proposal.id, to_status=status):
            raise HTTPException(status_code=409, detail=ALREADY_ANSWERED)
        journal, version = book.journal, book.version
        if status == "recorded":
            try:
                appended = vault.append(book.journal, proposal.entry)
                version = store.save_journal(appended, book.version)
                journal = appended
            except (vault.DraftRejected, vault.BookError, VersionConflict):
                store.settle_proposal(proposal.id, from_status="recorded", to_status="conflict")
                status = "conflict"
        store.log(
            {"recorded": "proposal_recorded", "discarded": "proposal_discarded", "conflict": "proposal_conflict"}[status],
            {"recorded": "Recorded the entry the assistant proposed",
             "discarded": "Discarded the entry the assistant proposed",
             "conflict": "The entry the assistant proposed was not recorded: the portfolio had changed"}[status],
        )
        answered = {"type": "tool_result", "tool_use_id": proposal.tool_use_id,
                    "content": proposal_answer("declined" if status == "discarded" else status)}
        history = [*before, {"role": "user", "content": [answered, *siblings]}]
        store.save_conversation(session.conversation_id, history, store.preferences().retention)
    return status, journal, version, history


async def _decide(user: auth.User, proposal_id: Any, accept: bool) -> StreamingResponse:
    _require_configured()
    identifier = _identifier(proposal_id, "proposal id")
    session, proposal, before, siblings, assistant = await run_in_threadpool(_load_proposal, user, identifier)
    if _json_bytes(session.history) > MAX_HISTORY_BYTES:
        raise HTTPException(status_code=409, detail=CONVERSATION_FULL)
    # The decision answers one of the conversation's proposals, so the cap counts the ones
    # beyond MAX_PROPOSALS: the answer to the last allowed proposal is still accepted.
    if session.proposals > MAX_PROPOSALS:
        raise HTTPException(status_code=409, detail=TOO_MANY_PROPOSALS)
    try:
        await run_in_threadpool(chat_limits.count_decision, session.key, session.sandbox)
    except chat_limits.Limited as exc:
        raise _http(exc) from exc
    probe = [*before, {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": proposal.tool_use_id, "content": proposal_answer("conflict")}, *siblings]}]
    first = await _reserve(session.key, model_worst_case(probe))
    client = upstream()
    try:
        status, journal, version, history = await run_in_threadpool(
            _settle, session, proposal, before, siblings, accept)
    except BaseException:
        await run_in_threadpool(first.release)
        await _close(client)
        raise
    session.journal, session.version = journal, version
    sent = {categories.DECISION_CATEGORY, categories.HISTORY_CATEGORY} | _sibling_categories(assistant, siblings)
    sent_log = _SentLog(user, sent)

    async def work(emit: Emit) -> None:
        emit({"type": "decision", "status": "declined" if status == "discarded" else status})
        await _drive(session, client, first, history, history, sent_log, emit)

    return _launch(work)


@router.post("/proposals/{proposal_id}/record")
async def record(proposal_id: str, user: auth.User = Depends(me.guard)):
    return await _decide(user, proposal_id, True)


@router.post("/proposals/{proposal_id}/discard")
async def discard(proposal_id: str, user: auth.User = Depends(me.guard)):
    return await _decide(user, proposal_id, False)


# --- closing a conversation ----------------------------------------------------------------


@router.post("/conversations/{conversation_id}/close", status_code=204)
def close(conversation_id: str, user: auth.User = Depends(me.guard)):
    identifier = _identifier(conversation_id, "conversation id")
    with me.account(user) as store:
        if store.conversation(identifier) is None:
            raise HTTPException(status_code=404, detail=NO_CONVERSATION)
        store.close_conversation(identifier)
    return Response(status_code=204)
