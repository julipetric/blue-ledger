"""The demo chat proxy: `POST /api/chat/v1/messages`.

The browser talks to this route with the official Anthropic SDK (base URL `/api/chat`), so
the route speaks the Messages API streaming format. It is a locked-down proxy: it reads only
`messages` from the body, and the server owns everything else about the request (model,
system prompt, tools, effort, output cap and caching). Whatever else a body carries is
ignored.

The route is disabled (503) unless `ANTHROPIC_API_KEY`, `CHAT_DAILY_USD_CAP`,
`CHAT_PRICE_INPUT`, `CHAT_PRICE_OUTPUT` and Redis are all configured. Checks run in this
order, each answering before the next costs anything: configuration (503), body size (413),
shape of the messages (422), request rate (429), daily spend (429), then the upstream call.

Limits on a conversation: a body of at most MAX_BODY bytes, at most MAX_MESSAGES messages
and at most MAX_QUESTIONS questions (user messages that are not only tool results). Roles are
`user` and `assistant`; block types are `text`, `tool_use`, `tool_result`, `thinking`,
`redacted_thinking` and `fallback`; `cache_control` appears nowhere; a `tool_use` names a tool
of agent/tools.json; a `tool_result` carries a string. The conversation ends with a user
message.

Spend: the worst case of a request is reserved before it is sent (backend/chat_limits.py)
and corrected to the usage the upstream reports when the stream ends. Prices come from
CHAT_PRICE_INPUT and CHAT_PRICE_OUTPUT (USD per million tokens); cache writes cost 1.25 times
the input price and cache reads 0.1 times. The worst case counts every byte of the request as
an input token (a token is at least one byte) and MAX_TOKENS output tokens. A request the
upstream rejects with an HTTP status, or that fails locally before anything is sent, has
generated nothing and gives its reservation back; a connection failure or a stream that ends
any other way than `message_stop` keeps its full reservation.

Errors have the Messages API shape `{"type": "error", "error": {"type", "message"}}`. Text
from the upstream is never passed on: the client gets a generic message and the details (status,
error type, request id) go to the server log, never the conversation. Once the stream has
started, a failure is an SSE `error` event followed by the end of the stream.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from functools import lru_cache
from math import ceil
from typing import Any

import anthropic
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from backend import chat_limits
from backend.compute import client_address
from scripts import config

log = logging.getLogger(__name__)

MAX_BODY = 128 * 1024
MAX_MESSAGES = 60
MAX_QUESTIONS = 10
MAX_TOKENS = 8000
EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that take server-side refusal fallbacks.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-sonnet-5-5"})
ROLES = frozenset({"user", "assistant"})
BLOCK_TYPES = frozenset({"text", "tool_use", "tool_result", "thinking", "redacted_thinking", "fallback"})
CACHE_WRITE_FACTOR = Decimal("1.25")
CACHE_READ_FACTOR = Decimal("0.1")

NOT_AVAILABLE = "the demo assistant is not available"
INVALID = "the conversation is not valid"
UPSTREAM_FAILED = "the assistant could not answer; try again later"

router = APIRouter()


def upstream() -> anthropic.AsyncAnthropic:
    """The client for the Messages API. Retries are off: a retried request would be billed
    again behind the reservation that covers one."""
    return anthropic.AsyncAnthropic(max_retries=0)


@lru_cache(maxsize=1)
def _assets() -> tuple[str, list[dict[str, Any]], frozenset[str], int]:
    """The system prompt, the tools, the tool names and the byte size of both together."""
    folder = config.REPO_ROOT / "agent"
    system = (folder / "system.md").read_text(encoding="utf-8")
    tools = json.loads((folder / "tools.json").read_text(encoding="utf-8"))
    names = frozenset(tool["name"] for tool in tools)
    size = len(system.encode()) + len(json.dumps(tools).encode())
    return system, tools, names, size


def _error_body(kind: str, message: str) -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": message}}


def _error(status: int, kind: str, message: str, retry_after: int | None = None) -> JSONResponse:
    # The SDK retries a 429 or 5xx unless told otherwise; a retry repeats the spend.
    headers = {"x-should-retry": "false"}
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(_error_body(kind, message), status_code=status, headers=headers)


def _limited(exc: chat_limits.Limited) -> JSONResponse:
    kind = "rate_limit_error" if exc.status == 429 else "api_error"
    return _error(exc.status, kind, exc.message, exc.retry_after)


async def _read_body(request: Request) -> bytes | None:
    """The request body, or None when it is larger than MAX_BODY, judged by the declared
    length and again by the bytes actually received."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            return None
    return bytes(body)


def _has_cache_control(value: Any) -> bool:
    """Whether a `cache_control` key appears at any depth of a parsed JSON value."""
    pending = [value]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if "cache_control" in node:
                return True
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    return False


def _valid_block(block: Any, tool_names: frozenset[str]) -> bool:
    if not isinstance(block, dict):
        return False
    kind = block.get("type")
    # Values come from the client: test their type before any membership test, since a JSON
    # list or object is unhashable.
    if not isinstance(kind, str) or kind not in BLOCK_TYPES:
        return False
    if kind == "text":
        return isinstance(block.get("text"), str)
    if kind == "tool_use":
        name = block.get("name")
        return (isinstance(block.get("id"), str) and isinstance(name, str) and name in tool_names
                and isinstance(block.get("input"), dict))
    if kind == "tool_result":
        return isinstance(block.get("tool_use_id"), str) and isinstance(block.get("content", ""), str)
    return True


def validate_messages(payload: Any, tool_names: frozenset[str]) -> list[dict[str, Any]] | None:
    """The messages of a request body when they meet the proxy's rules, else None."""
    if not isinstance(payload, dict):
        return None
    messages = payload.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        return None
    if _has_cache_control(messages):
        return None
    questions = 0
    for message in messages:
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            return None
        if not isinstance(message["role"], str) or message["role"] not in ROLES:
            return None
        content = message["content"]
        if isinstance(content, str):
            blocks: list[Any] = []
        elif isinstance(content, list) and content:
            blocks = content
            if not all(_valid_block(block, tool_names) for block in blocks):
                return None
        else:
            return None
        if message["role"] == "user" and not (blocks and all(b["type"] == "tool_result" for b in blocks)):
            questions += 1
    # The conversation ends with a user message: an assistant-final body is a prefill, which
    # would let a client steer the reply. The proxy offers no server tools, so the API never
    # ends a turn with `pause_turn`, and a continuation that ends with the assistant is never
    # needed on this path.
    if questions > MAX_QUESTIONS or messages[-1]["role"] != "user":
        return None
    return messages


def _cost(input_tokens: int, cache_write: int, cache_read: int, output_tokens: int,
          price_in: Decimal, price_out: Decimal) -> int:
    """Micro-USD of a usage record, rounded up."""
    total = (input_tokens * price_in + cache_write * price_in * CACHE_WRITE_FACTOR
             + cache_read * price_in * CACHE_READ_FACTOR + output_tokens * price_out)
    return ceil(total)


def _worst_case(body_bytes: int, price_in: Decimal, price_out: Decimal) -> int:
    """The most a request can cost: every request byte as a cache-write input token (system
    prompt and tools included) and a full-length reply."""
    size = body_bytes + _assets()[3]
    return ceil(size * price_in * CACHE_WRITE_FACTOR + MAX_TOKENS * price_out)


def _request_kwargs(model: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    system, tools, _, _ = _assets()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "tools": tools,
        "messages": messages,
        "output_config": {"effort": EFFORT},
        "cache_control": {"type": "ephemeral"},
        "stream": True,
    }
    if model in FALLBACK_MODELS:
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    return kwargs


class _Usage:
    """Token counts of one response, read from its `message_start` and `message_delta` events.

    The counts of a `message_delta` are cumulative and replace those of `message_start`.
    """

    def __init__(self) -> None:
        self.input = self.cache_write = self.cache_read = self.output = 0

    def observe(self, event: Any) -> None:
        if event.type == "message_start":
            usage = event.message.usage
        elif event.type == "message_delta":
            usage = event.usage
        else:
            return
        for field, value in (("input", usage.input_tokens), ("cache_write", usage.cache_creation_input_tokens),
                             ("cache_read", usage.cache_read_input_tokens), ("output", usage.output_tokens)):
            if value is not None:
                setattr(self, field, value)


def _failure(exc: BaseException) -> tuple[int, str, str]:
    """The status, Messages API error type and generic message that stand for an upstream
    failure. The upstream's own text is not used."""
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 429:
            return 429, "rate_limit_error", "the assistant is busy; try again shortly"
        if exc.status_code == 529 or exc.type == "overloaded_error":
            return 503, "overloaded_error", "the assistant is overloaded; try again shortly"
    return 502, "api_error", UPSTREAM_FAILED


def _log_failure(exc: BaseException) -> None:
    if isinstance(exc, anthropic.APIStatusError):
        log.error("chat upstream error: status=%s type=%s code=%s request_id=%s",
                  exc.status_code, exc.type, exc.error_code, exc.request_id)
    else:
        log.error("chat upstream failure: %s", type(exc).__name__)


def _reject_constant(name: str) -> None:
    raise ValueError(f"non-finite number {name}")


def _frame(name: str, data: str) -> str:
    return f"event: {name}\ndata: {data}\n\n"


async def _close(*resources: Any) -> None:
    """Close the upstream stream and client, whatever state they are in."""
    for resource in resources:
        try:
            await resource.close()
        except Exception:
            log.debug("chat upstream resource did not close cleanly", exc_info=True)


async def _relay(client: Any, stream: Any, events: Any, first: Any, reservation: chat_limits.Reservation,
                 price_in: Decimal, price_out: Decimal):
    """Yield the SSE frames of the upstream events, `first` included, and settle the
    reservation to the reported usage at `message_stop`."""
    usage = _Usage()
    stopped = False
    try:
        event = first
        while True:
            usage.observe(event)
            if event.type == "message_stop":
                stopped = True
                await run_in_threadpool(reservation.settle, _cost(
                    usage.input, usage.cache_write, usage.cache_read, usage.output, price_in, price_out))
            yield _frame(event.type, event.to_json(indent=None))
            try:
                event = await anext(events)
            except StopAsyncIteration:
                break
        if not stopped:
            log.error("chat upstream stream ended without message_stop")
            yield _frame("error", json.dumps(_error_body("api_error", UPSTREAM_FAILED)))
    except Exception as exc:
        _log_failure(exc)
        _, kind, message = _failure(exc)
        yield _frame("error", json.dumps(_error_body(kind, message)))
    finally:
        await _close(stream, client)


@router.post("/api/chat/v1/messages")
async def chat_messages(request: Request):
    price_in, price_out = config.chat_price_input(), config.chat_price_output()
    if not chat_limits.demo_enabled() or price_in is None or price_out is None:
        return _error(503, "api_error", NOT_AVAILABLE)

    body = await _read_body(request)
    if body is None:
        return _error(413, "request_too_large", f"the request is larger than {MAX_BODY // 1024} KiB")
    try:
        # NaN and Infinity are not JSON; the SDK cannot serialize them into a request.
        payload = json.loads(body, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return _error(422, "invalid_request_error", INVALID)
    messages = validate_messages(payload, _assets()[2])
    if messages is None:
        return _error(422, "invalid_request_error", INVALID)

    try:
        reservation = await run_in_threadpool(
            chat_limits.reserve, client_address(request), _worst_case(len(body), price_in, price_out))
    except chat_limits.Limited as exc:
        return _limited(exc)

    kwargs = _request_kwargs(config.chat_model(), messages)
    client = upstream()
    stream = None
    sent = False
    # A reservation is given back only when the request certainly generated nothing: the
    # upstream answered with an HTTP status error, or building the request failed locally
    # (ValueError or TypeError before anything was sent). Connection errors and timeouts keep
    # it, because the request may have reached the API and been billed.
    try:
        stream = await client.beta.messages.create(**kwargs)
        sent = True
        events = stream.__aiter__()
        first = await anext(events)
    except BaseException as exc:
        await _close(*(r for r in (stream, client) if r is not None))
        local = not sent and isinstance(exc, (ValueError, TypeError))
        if isinstance(exc, anthropic.APIStatusError) or local:
            await run_in_threadpool(reservation.release)
        if not isinstance(exc, Exception):
            raise
        _log_failure(exc)
        return _error(*_failure(exc))

    return StreamingResponse(
        _relay(client, stream, events, first, reservation, price_in, price_out),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
