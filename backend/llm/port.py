"""The interface between the assistant and a language model provider. Standard library only.

The application needs two requests, `Provider.complete` (a short structured answer, used by the
message guard) and `Provider.stream_reply` (one assistant message of a conversation, streamed),
and the worst-case cost of each before it is sent. Everything that depends on a provider lives
behind it: the SDK, the request parameters, retries, refusal fallbacks, prompt caching, price
factors and the mapping of the provider's exceptions to `ProviderError`.

Messages
    A message is `{"role": "user" | "assistant", "content": [blocks]}`. Three block types
    belong to the port:

    - `{"type": "text", "text": str}`
    - `{"type": "tool_use", "id": str, "name": str, "input": dict}`
    - `{"type": "tool_result", "tool_use_id": str, "content": str, "is_error"?: True}`

    Any other block is opaque: it belongs to the adapter that produced it, is stored with the
    conversation and sent back untouched, and nothing else reads it (signed reasoning is one).
    An adapter leaves out the opaque blocks of other providers.

Stop reasons
    `end_turn`, `tool_use`, `max_tokens`, `refusal` and `pause_turn`. An adapter maps its
    provider's values onto these.

Tool definitions
    `{"name", "description", "input_schema", "strict"}`, as in `agent/tools.json`.

Usage
    `Usage` reports what a request read and wrote, and what it is billed for in units of one
    token at the model's list price, so that cache and fallback factors are already applied and
    `Usage.cost` is the same arithmetic for every provider.

Errors
    A request that fails raises `ProviderError`. `billable` is False only when the request
    certainly generated nothing, and the spend reserved for it is then given back; every other
    failure keeps the reservation. Exceptions that are not `ProviderError` propagate unchanged
    and also keep it.

Constructing a provider opens no connection and needs no key, so the ceilings can be computed
without either.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from math import ceil
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class Usage:
    """What a request read and wrote, and what it is billed for.

    `input_tokens` counts every input token, cached or not; `output_tokens` every output token.
    `billable_input` and `billable_output` are those counts weighted by the price factors, in
    units of one token at the model's list price."""

    input_tokens: int = 0
    output_tokens: int = 0
    billable_input: Decimal = Decimal(0)
    billable_output: Decimal = Decimal(0)

    def cost(self, price_in: Decimal, price_out: Decimal) -> int:
        """Micro-USD, rounded up to a whole one, at `price_in` and `price_out` (USD per million
        input and output tokens, which is also the micro-USD cost of one token)."""
        return ceil(self.billable_input * price_in + self.billable_output * price_out)

    def __add__(self, other: Usage) -> Usage:
        return Usage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens,
                     self.billable_input + other.billable_input, self.billable_output + other.billable_output)


@dataclass(frozen=True)
class Completion:
    """A short structured answer. `text` is None unless the reply holds exactly one text block."""

    text: str | None
    stop_reason: str | None
    usage: Usage


@dataclass(frozen=True)
class Reply:
    """One assistant message: its blocks as the provider returned them, and how it ended."""

    content: list[dict]
    stop_reason: str | None
    usage: Usage


Reason = Literal["busy", "overloaded", "failed", "invalid_request"]


class ProviderError(Exception):
    """A request the provider did not answer.

    `reason` is `busy` (rate limited), `overloaded`, `failed` or `invalid_request` (the request
    could not be built). `billable` says whether the request may have been billed. `detail`
    carries the provider's own text for the server log; it is never shown to people."""

    def __init__(self, reason: Reason, billable: bool, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.billable = billable
        self.detail = detail


class Provider(Protocol):
    async def complete(
        self, *, model: str, system: str, text: str, schema: dict[str, Any], max_tokens: int,
        effort: str, timeout: float,
    ) -> Completion:
        """One request without reasoning that answers `text` with a JSON object of `schema`
        (a JSON Schema), at most `timeout` seconds and never retried."""
        ...

    async def stream_reply(
        self, *, model: str, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]],
        max_tokens: int, effort: str, on_text: Callable[[str], None],
    ) -> Reply:
        """One assistant message over `messages`, calling `on_text(chunk)` for each piece of
        text as it arrives."""
        ...

    def completion_ceiling(self, model: str, request_bytes: int, max_tokens: int) -> Usage:
        """The most a `complete` request can bill, for a request of `request_bytes` bytes."""
        ...

    def reply_ceiling(self, model: str, request_bytes: int, max_tokens: int) -> Usage:
        """The most a `stream_reply` request can bill, for a request of `request_bytes` bytes."""
        ...

    async def close(self) -> None:
        """Release the connections the provider holds; nothing happens when it holds none."""
        ...
