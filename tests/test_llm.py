"""The model provider port and its Anthropic adapter: usage arithmetic, the mapping of errors, the
ceilings, the registry and the rule that only the adapter imports the SDK.

CI never reaches the real API: the adapter runs over a fake SDK client.
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from anthropic._models import construct_type
from anthropic.types.beta import BetaMessage

from backend import guard, llm
from backend.llm import anthropic_api
from backend.llm.anthropic_api import AnthropicProvider
from backend.llm.port import Completion, ProviderError, Reply, Usage

ROOT = Path(__file__).resolve().parent.parent
TURN_USAGE = {"input_tokens": 1000, "cache_creation_input_tokens": 2000,
              "cache_read_input_tokens": 4000, "output_tokens": 500}
PRICES = (Decimal(3), Decimal(15))
CALL = dict(model="claude-opus-5-5", system="rules", tools=[], messages=[], max_tokens=100, effort="medium")
COMPLETE = dict(model="claude-haiku-5-5", system="rules", text="hi", schema={"type": "object"},
                max_tokens=50, effort="low", timeout=10.0)


def run(coro):
    return asyncio.run(coro)


def message(*blocks, usage=None, stop_reason="end_turn"):
    return construct_type(type_=BetaMessage, value={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "m", "content": list(blocks),
        "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": 0, **(usage or TURN_USAGE)}})


def text(value):
    return {"type": "text", "text": value}


def status_error(status, error_type="api_error"):
    body = {"type": "error", "error": {"type": error_type, "message": "upstream words"}}
    response = httpx2.Response(status, request=httpx2.Request("POST", "https://upstream.invalid"), json=body)
    return anthropic.APIStatusError("upstream words", response=response, body=body)


def connection_error():
    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://upstream.invalid"))


class Stream:
    def __init__(self, final, chunk_error=None, final_error=None):
        self.final, self.chunk_error, self.final_error = final, chunk_error, final_error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def text_stream(self):
        async def chunks():
            for block in self.final.content:
                if block.type == "text":
                    yield block.text
            if self.chunk_error:
                raise self.chunk_error
        return chunks()

    async def get_final_message(self):
        if self.final_error:
            raise self.final_error
        return self.final


class Sdk:
    """A fake `anthropic.AsyncAnthropic`: `stream_error` is raised when the stream is requested
    (before it opens), `reply` is what the stream returns, `answer` what `messages.create` returns."""

    def __init__(self, reply=None, answer=None, stream_error=None, create_error=None, **stream_faults):
        self.reply, self.answer = reply, answer
        self.stream_error, self.create_error, self.stream_faults = stream_error, create_error, stream_faults
        self.requests, self.options, self.closed = [], [], False
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.requests.append(kwargs)
        if self.stream_error:
            raise self.stream_error
        return Stream(self.reply or message(text("ok")), **self.stream_faults)

    def with_options(self, **options):
        self.options.append(options)
        return SimpleNamespace(messages=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.requests.append(kwargs)
        if self.create_error:
            raise self.create_error
        return self.answer

    async def close(self):
        self.closed = True


def answer(*blocks, stop_reason="end_turn", usage=None):
    return SimpleNamespace(stop_reason=stop_reason, content=list(blocks), usage=usage)


def reply_of(sdk):
    return run(AnthropicProvider(sdk).stream_reply(on_text=lambda chunk: None, **CALL))


# --- usage ---------------------------------------------------------------------------------


def test_the_cost_of_a_usage_is_rounded_up_to_a_micro_usd():
    assert Usage().cost(*PRICES) == 0
    assert Usage(10, 2, Decimal("10.5"), Decimal(2)).cost(Decimal(1), Decimal(1)) == 13
    assert Usage(0, 0, Decimal("0.001"), Decimal(0)).cost(Decimal(1), Decimal(1)) == 1
    assert Usage(0, 0, Decimal(2), Decimal(1)).cost(Decimal("0.1"), Decimal("0.5")) == 1  # 0.7


def test_usages_add_up():
    total = Usage(1, 2, Decimal(3), Decimal(4)) + Usage(10, 20, Decimal("0.5"), Decimal(1))
    assert total == Usage(11, 22, Decimal("3.5"), Decimal(5))


def test_a_reply_bills_cache_writes_and_reads_at_their_factors_and_reports_every_token():
    usage = reply_of(Sdk(message(text("ok")))).usage
    assert (usage.input_tokens, usage.output_tokens) == (7000, 500)
    assert (usage.billable_input, usage.billable_output) == (Decimal(3900), Decimal(500))
    assert usage.cost(*PRICES) == 1000 * 3 + 2000 * 3 * 1.25 + 4000 * 3 * 0.1 + 500 * 15


def test_a_reply_a_fallback_model_produced_bills_at_the_fallback_factor():
    fallback = {"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}}
    usage = reply_of(Sdk(message(fallback, text("ok")))).usage
    assert (usage.billable_input, usage.billable_output) == (Decimal(3900) * Decimal("1.25"), Decimal(625))
    declined = {"type": "fallback_message", "model": "m", "input_tokens": 10, "output_tokens": 10}
    iterations = message(text("ok"), usage={**TURN_USAGE, "iterations": [declined]})
    assert reply_of(Sdk(iterations)).usage.billable_output == Decimal("12.5")


def entry(kind, model, tokens_in, tokens_out):
    return {"type": kind, "model": model, "input_tokens": tokens_in, "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0, "output_tokens": tokens_out}


def test_iterations_bill_entry_by_entry_and_compactions_are_skipped():
    iterations = [entry("compaction", None, 90000, 900),
                  entry("message", "claude-opus-5-5", 3000, 50),
                  entry("fallback_message", "claude-sonnet-5-5", 3000, 400),
                  entry("message", "claude-sonnet-5-5", 1000, 100)]  # a loop step of another model
    usage = reply_of(Sdk(message(text("ok"), usage={**TURN_USAGE, "iterations": iterations}))).usage
    assert usage.billable_input == 3000 + (3000 + 1000) * Decimal("1.25")
    assert usage.billable_output == 50 + (400 + 100) * Decimal("1.25")
    # What the request read and wrote is the top-level record's, whatever the entries say.
    assert (usage.input_tokens, usage.output_tokens) == (7000, 500)


def test_a_completion_bills_at_the_plain_price_and_reads_one_text_block():
    usage = SimpleNamespace(input_tokens=200, output_tokens=20, cache_creation_input_tokens=None,
                            cache_read_input_tokens=None)
    sdk = Sdk(answer=answer(SimpleNamespace(type="thinking", thinking=""),
                            SimpleNamespace(type="text", text="{}"), usage=usage))
    completion = run(AnthropicProvider(sdk).complete(**COMPLETE))
    assert completion == Completion("{}", "end_turn", Usage(200, 20, Decimal(200), Decimal(20)))
    two = Sdk(answer=answer(SimpleNamespace(type="text", text="a"), SimpleNamespace(type="text", text="b")))
    assert run(AnthropicProvider(two).complete(**COMPLETE)).text is None
    assert run(AnthropicProvider(Sdk(answer=answer())).complete(**COMPLETE)).text is None


# --- requests ------------------------------------------------------------------------------


def test_a_completion_is_the_structured_request_of_the_guard():
    sdk = Sdk(answer=answer(SimpleNamespace(type="text", text="{}")))
    run(AnthropicProvider(sdk).complete(**COMPLETE))
    assert sdk.options == [{"max_retries": 0, "timeout": 10.0}]
    assert sdk.requests == [{
        "model": "claude-haiku-5-5", "max_tokens": 50, "thinking": {"type": "disabled"}, "system": "rules",
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}},
        "messages": [{"role": "user", "content": "hi"}]}]


def test_a_reply_request_carries_the_fallback_beta_only_for_models_that_take_it():
    sdk = Sdk()
    run(AnthropicProvider(sdk).stream_reply(on_text=lambda chunk: None, **CALL))
    run(AnthropicProvider(sdk).stream_reply(on_text=lambda chunk: None, **{**CALL, "model": "claude-haiku-5-5"}))
    taking, not_taking = sdk.requests
    assert taking == {
        "model": "claude-opus-5-5", "max_tokens": 100, "system": "rules", "tools": [], "messages": [],
        "output_config": {"effort": "medium"}, "cache_control": {"type": "ephemeral"},
        "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    assert "betas" not in not_taking and "fallbacks" not in not_taking
    assert anthropic_api.request_kwargs("claude-opus-5-5", "rules", [], [], 100, "medium") == taking


def test_a_reply_streams_its_text_and_returns_its_blocks_exactly_as_the_sdk_gave_them():
    thinking = {"type": "thinking", "thinking": "", "signature": "sig-1"}
    chunks = []
    final = message(thinking, text("Hello"), stop_reason="end_turn")
    reply = run(AnthropicProvider(Sdk(final)).stream_reply(on_text=chunks.append, **CALL))
    assert chunks == ["Hello"]
    assert reply.content == [thinking, text("Hello")] and reply.stop_reason == "end_turn"
    assert isinstance(reply, Reply)


# --- errors --------------------------------------------------------------------------------


@pytest.mark.parametrize("error, reason", [
    (status_error(429, "rate_limit_error"), "busy"),
    (status_error(529, "overloaded_error"), "overloaded"),
    (status_error(500, "overloaded_error"), "overloaded"),
    (status_error(500), "failed"),
    (status_error(400), "failed"),
    (status_error(401), "failed"),
])
def test_a_status_error_before_the_stream_opens_is_not_billable(error, reason):
    with pytest.raises(ProviderError) as caught:
        reply_of(Sdk(stream_error=error))
    assert (caught.value.reason, caught.value.billable) == (reason, False)
    assert caught.value.__cause__ is error
    assert "upstream words" in str(caught.value) and caught.value.detail == str(error)


@pytest.mark.parametrize("fault", ["chunk_error", "final_error"])
def test_a_status_error_after_the_stream_opened_is_billable(fault):
    with pytest.raises(ProviderError) as caught:
        reply_of(Sdk(**{fault: status_error(500)}))
    assert (caught.value.reason, caught.value.billable) == ("failed", True)
    with pytest.raises(ProviderError) as caught:
        reply_of(Sdk(**{fault: status_error(429, "rate_limit_error")}))
    assert (caught.value.reason, caught.value.billable) == ("busy", True)


def test_any_other_sdk_error_is_billable():
    error = connection_error()
    for sdk in (Sdk(stream_error=error), Sdk(chunk_error=error)):
        with pytest.raises(ProviderError) as caught:
            reply_of(sdk)
        assert (caught.value.reason, caught.value.billable, caught.value.__cause__) == ("failed", True, error)
    with pytest.raises(ProviderError) as caught:
        run(AnthropicProvider(Sdk(create_error=error)).complete(**COMPLETE))
    assert (caught.value.reason, caught.value.billable) == ("failed", True)


@pytest.mark.parametrize("error", [ValueError("Out of range float values are not JSON compliant"), TypeError("x")])
def test_a_request_that_cannot_be_built_is_an_invalid_request_that_is_not_billable(error):
    for call in (lambda: reply_of(Sdk(stream_error=error)),
                 lambda: run(AnthropicProvider(Sdk(create_error=error)).complete(**COMPLETE))):
        with pytest.raises(ProviderError) as caught:
            call()
        assert (caught.value.reason, caught.value.billable, caught.value.__cause__) == ("invalid_request", False, error)


def test_a_complete_request_that_fails_with_a_status_is_not_billable():
    with pytest.raises(ProviderError) as caught:
        run(AnthropicProvider(Sdk(create_error=status_error(529, "overloaded_error"))).complete(**COMPLETE))
    assert (caught.value.reason, caught.value.billable) == ("overloaded", False)


def test_other_exceptions_propagate_unchanged():
    failure = RuntimeError("boom")
    with pytest.raises(RuntimeError) as caught:
        reply_of(Sdk(stream_error=failure))
    assert caught.value is failure
    after_opening = ValueError("raised by the consumer of the stream")
    with pytest.raises(ValueError) as caught:
        reply_of(Sdk(chunk_error=after_opening))
    assert caught.value is after_opening
    with pytest.raises(asyncio.CancelledError):
        reply_of(Sdk(stream_error=asyncio.CancelledError()))
    with pytest.raises(RuntimeError):
        run(AnthropicProvider(Sdk(create_error=failure)).complete(**COMPLETE))


def test_a_malformed_completion_is_not_an_invalid_request_and_the_guard_still_fails_closed():
    sdk = Sdk(answer=SimpleNamespace(stop_reason="end_turn", content=None, usage=None))
    with pytest.raises(TypeError):
        run(AnthropicProvider(sdk).complete(**COMPLETE))
    with pytest.raises(guard.Refused) as refused:
        run(guard.classify(AnthropicProvider(sdk), "How is my portfolio doing?", None))
    assert refused.value.reason == "unavailable"


# --- ceilings ------------------------------------------------------------------------------


def test_a_completion_ceiling_counts_every_byte_as_a_cache_write_and_the_whole_output_cap():
    ceiling = AnthropicProvider().completion_ceiling("claude-haiku-5-5", 1000, 512)
    assert ceiling == Usage(1000, 512, Decimal(1250), Decimal(512))
    assert ceiling.cost(Decimal("0.1"), Decimal("0.5")) == 125 + 256
    assert AnthropicProvider().completion_ceiling("claude-opus-5-5", 1000, 512) == ceiling


def test_a_reply_ceiling_of_a_model_with_fallbacks_counts_two_attempts_at_the_fallback_factor():
    with_fallbacks = AnthropicProvider().reply_ceiling("claude-opus-5-5", 1000, 8000)
    assert with_fallbacks.input_tokens == 2000 and with_fallbacks.output_tokens == 8000
    assert with_fallbacks.cost(*PRICES) == (2 * 1000 * 3 * 5 + 8000 * 15 * 4) * 5 // 16
    plain = AnthropicProvider().reply_ceiling("claude-haiku-5-5", 1000, 8000)
    assert plain == Usage(1000, 8000, Decimal(1250), Decimal(8000))
    assert AnthropicProvider().reply_ceiling("claude-sonnet-5-5", 10, 10) == AnthropicProvider().reply_ceiling(
        "claude-opus-5-5", 10, 10)


# --- the registry and the client -----------------------------------------------------------


def test_the_registry_returns_the_configured_provider(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert isinstance(llm.provider(), AnthropicProvider)
    assert isinstance(llm.provider("anthropic"), AnthropicProvider)
    assert llm.provider() is not llm.provider()


@pytest.mark.parametrize("name", ["", "no-such-provider", "Anthropic"])
def test_an_unknown_provider_name_is_an_error(name):
    with pytest.raises(ValueError):
        llm.provider(name)


def test_an_unknown_configured_provider_is_an_error(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "no-such-provider")
    with pytest.raises(ValueError):
        llm.provider()


def test_a_provider_needs_no_key_and_opens_no_client_until_the_first_request(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    provider = llm.provider("anthropic")
    assert provider._client is None
    provider.completion_ceiling("claude-haiku-5-5", 1, 1)
    provider.reply_ceiling("claude-opus-5-5", 1, 1)
    run(provider.close())
    assert provider._client is None


def test_the_client_is_created_on_first_use_without_retries_and_with_the_configured_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key-from-the-environment")
    provider = AnthropicProvider()
    client = provider._sdk()
    assert client.api_key == "key-from-the-environment" and client.max_retries == 0
    assert provider._sdk() is client
    run(provider.close())


def test_close_closes_the_client_it_holds():
    sdk = Sdk()
    run(AnthropicProvider(sdk).close())
    assert sdk.closed


# --- only the adapter imports the SDK ------------------------------------------------------


def _importers_of(package: str) -> set[str]:
    found = set()
    for folder in ("backend", "scripts", "api"):
        for path in (ROOT / folder).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level
                         else [])
                if any(name == package or name.startswith(package + ".") for name in names):
                    found.add(path.relative_to(ROOT).as_posix())
    return found


def test_only_the_adapter_imports_the_sdk():
    assert _importers_of("anthropic") == {"backend/llm/anthropic_api.py"}


def test_importing_the_application_does_not_load_the_sdk():
    code = ("import sys\n"
            "import backend.llm\n"
            "assert 'anthropic' not in sys.modules, 'backend.llm loaded the SDK'\n"
            "import backend.main\n"
            "print('anthropic' in sys.modules)\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "False", "backend.main loaded the SDK"
