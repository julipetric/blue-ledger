"""The Anthropic adapter of the provider port (backend/llm/port.py): the Messages API through
the official SDK. It is the only module that imports the SDK.

The client is created on the first request, without retries (a retried request would be billed
again behind the reservation that covers one), with the key of `config.llm_api_key()`.

Prices: cache writes bill at CACHE_WRITE_FACTOR times the input price and cache reads at
CACHE_READ_FACTOR. A model in FALLBACK_MODELS takes server-side refusal fallbacks: a declined
attempt is billed and then the fallback model's attempt, which may cost more than the model the
prices describe, so whatever a fallback model produced bills at FALLBACK_PRICE_FACTOR. A reply
that reports `usage.iterations` is billed entry by entry, except compactions; the entry of a
fallback model's attempt (`fallback_message`, or a `message` of a model other than the one
requested) carries the factor. Without iterations the usage bills as a whole, at the factor when
a fallback model produced any of the reply.

Errors: an HTTP status error is `busy` (429), `overloaded` (529 or an `overloaded_error`) or
`failed`, and is billable only once the stream has opened; any other SDK error is `failed` and
billable; a ValueError or TypeError raised while the request is built, before anything was
sent, is `invalid_request` and not billable. Anything else propagates unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import anthropic

from backend.llm.port import Completion, ProviderError, Reply, Usage
from scripts import config

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that take server-side refusal fallbacks.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-sonnet-5-5"})
CACHE_WRITE_FACTOR = Decimal("1.25")
CACHE_READ_FACTOR = Decimal("0.1")
FALLBACK_PRICE_FACTOR = Decimal("1.25")
# Attempts that read the request when a model has fallbacks: a declined one and the fallback's.
FALLBACK_ATTEMPTS = 2


def request_kwargs(model: str, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]],
                   max_tokens: int, effort: str) -> dict[str, Any]:
    """The arguments of the streaming request of a reply."""
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "tools": tools,
        "messages": messages,
        "output_config": {"effort": effort},
        "cache_control": {"type": "ephemeral"},
    }
    if model in FALLBACK_MODELS:
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    return kwargs


def _count(record: Any, name: str) -> int:
    return getattr(record, name, None) or 0


def _billable(record: Any, factor: Decimal) -> tuple[Decimal, Decimal]:
    """The billable input and output of a usage record at `factor`; counts the upstream did not
    report are zero."""
    billable_input = (_count(record, "input_tokens")
                      + _count(record, "cache_creation_input_tokens") * CACHE_WRITE_FACTOR
                      + _count(record, "cache_read_input_tokens") * CACHE_READ_FACTOR)
    return billable_input * factor, _count(record, "output_tokens") * factor


def _usage(record: Any, factor: Decimal = Decimal(1)) -> Usage:
    billable_input, billable_output = _billable(record, factor)
    return Usage(
        _count(record, "input_tokens") + _count(record, "cache_creation_input_tokens")
        + _count(record, "cache_read_input_tokens"),
        _count(record, "output_tokens"), billable_input, billable_output)


def _fell_back(final: Any) -> bool:
    """Whether a fallback model produced any of the reply."""
    if any(getattr(block, "type", None) == "fallback" for block in final.content):
        return True
    iterations = getattr(final.usage, "iterations", None) or []
    return any(getattr(entry, "type", None) == "fallback_message" for entry in iterations)


def _reply_usage(final: Any, model: str) -> Usage:
    """The usage of the final message, billed as the module docstring describes."""
    entries = [e for e in getattr(final.usage, "iterations", None) or []
               if getattr(e, "type", None) != "compaction"]
    reported = _usage(final.usage)
    if not entries:
        billable_input, billable_output = _billable(
            final.usage, FALLBACK_PRICE_FACTOR if _fell_back(final) else Decimal(1))
        return Usage(reported.input_tokens, reported.output_tokens, billable_input, billable_output)
    billable_input = billable_output = Decimal(0)
    for entry in entries:
        served_by = getattr(entry, "model", None)
        dearer = getattr(entry, "type", None) == "fallback_message" or (
            served_by is not None and served_by != model)
        entry_input, entry_output = _billable(entry, FALLBACK_PRICE_FACTOR if dearer else Decimal(1))
        billable_input += entry_input
        billable_output += entry_output
    return Usage(reported.input_tokens, reported.output_tokens, billable_input, billable_output)


def _error(exc: Exception, opened: bool) -> ProviderError | None:
    """The `ProviderError` that stands for `exc`, or None for an exception that is not the
    provider's. `opened` says whether the stream had opened."""
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 429:
            reason = "busy"
        elif exc.status_code == 529 or exc.type == "overloaded_error":
            reason = "overloaded"
        else:
            reason = "failed"
        return ProviderError(reason, opened, str(exc))
    if isinstance(exc, anthropic.APIError):
        return ProviderError("failed", True, str(exc))
    if isinstance(exc, (ValueError, TypeError)) and not opened:
        return ProviderError("invalid_request", False, str(exc))
    return None


class AnthropicProvider:
    """`backend.llm.port.Provider` over the Anthropic Messages API.

    `client` is an `anthropic.AsyncAnthropic`; without one it is created on the first request."""

    def __init__(self, client: Any = None):
        self._client = client

    def _sdk(self) -> Any:
        if self._client is None:
            self._client = anthropic.AsyncAnthropic(max_retries=0, api_key=config.llm_api_key())
        return self._client

    async def complete(
        self, *, model: str, system: str, text: str, schema: dict[str, Any], max_tokens: int,
        effort: str, timeout: float,
    ) -> Completion:
        client = self._sdk()
        try:
            response = await client.with_options(max_retries=0, timeout=timeout).messages.create(
                model=model,
                max_tokens=max_tokens,
                thinking={"type": "disabled"},
                system=system,
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": text}],
            )
        except Exception as exc:
            mapped = _error(exc, False)
            if mapped is None:
                raise
            raise mapped from exc
        blocks = [block for block in response.content if block.type == "text"]
        return Completion(blocks[0].text if len(blocks) == 1 else None, response.stop_reason,
                          _usage(getattr(response, "usage", None)))

    async def stream_reply(
        self, *, model: str, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]],
        max_tokens: int, effort: str, on_text: Callable[[str], None],
    ) -> Reply:
        client = self._sdk()
        opened = False
        try:
            async with client.beta.messages.stream(
                    **request_kwargs(model, system, tools, messages, max_tokens, effort)) as stream:
                opened = True
                async for chunk in stream.text_stream:
                    on_text(chunk)
                final = await stream.get_final_message()
        except Exception as exc:
            mapped = _error(exc, opened)
            if mapped is None:
                raise
            raise mapped from exc
        return Reply([block.to_dict(mode="json") for block in final.content], final.stop_reason,
                     _reply_usage(final, model))

    def completion_ceiling(self, model: str, request_bytes: int, max_tokens: int) -> Usage:
        """Every byte of the request is an input token (a token is at least one byte) written to
        the cache, and the output cap is all output."""
        return Usage(request_bytes, max_tokens, request_bytes * CACHE_WRITE_FACTOR, Decimal(max_tokens))

    def reply_ceiling(self, model: str, request_bytes: int, max_tokens: int) -> Usage:
        """As `completion_ceiling`; a model with fallbacks has its request read by
        FALLBACK_ATTEMPTS attempts and bills at FALLBACK_PRICE_FACTOR."""
        fallbacks = model in FALLBACK_MODELS
        attempts = FALLBACK_ATTEMPTS if fallbacks else 1
        factor = FALLBACK_PRICE_FACTOR if fallbacks else Decimal(1)
        return Usage(attempts * request_bytes, max_tokens,
                     attempts * request_bytes * CACHE_WRITE_FACTOR * factor, max_tokens * factor)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
