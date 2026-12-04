"""POST /api/chat/v1/messages: the locked-down proxy to the Messages API.

CI never reaches the real API: `chat.upstream` is replaced by a fake that yields SDK event
objects and records the arguments it was called with. Redis is a `fakeredis` server.
"""

from __future__ import annotations

import json
import math
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import fakeredis
import httpx2
import pytest
import redis
from anthropic._models import construct_type
from anthropic.types.beta import BetaRawMessageStreamEvent
from fastapi.testclient import TestClient

from backend import chat, chat_limits, kv
from backend.main import app
from scripts import config

DAY = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
SPEND_KEY = "bl:chat:spend:2026-12-04"
PRICE_IN, PRICE_OUT = 3, 15
LEAK = "secret-upstream-text-4711"


def event(value: dict):
    return construct_type(type_=BetaRawMessageStreamEvent, value=value)


def usage_events(input_tokens=1000, cache_write=2000, cache_read=4000, output_tokens=500, text="hello"):
    return [
        event({"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "content": [], "model": "m",
            "stop_reason": None,
            "usage": {"input_tokens": input_tokens, "cache_creation_input_tokens": cache_write,
                      "cache_read_input_tokens": cache_read, "output_tokens": 1}}}),
        event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}),
        event({"type": "content_block_stop", "index": 0}),
        event({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
               "usage": {"output_tokens": output_tokens}}),
        event({"type": "message_stop"}),
    ]


def status_error(status: int, error_type: str = "api_error"):
    body = {"type": "error", "error": {"type": error_type, "message": LEAK}}
    response = httpx2.Response(status, request=httpx2.Request("POST", "https://upstream.invalid"), json=body)
    return anthropic.APIStatusError(LEAK, response=response, body=body)


class FakeStream:
    def __init__(self, events, fail_with=None):
        self.events, self.fail_with, self.closed = list(events), fail_with, False

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for item in self.events:
            yield item
        if self.fail_with is not None:
            raise self.fail_with

    async def close(self):
        self.closed = True


class FakeUpstream:
    """Stands in for `anthropic.AsyncAnthropic`."""

    def __init__(self, events=None, fail_with=None, create_error=None):
        self.events = usage_events() if events is None else events
        self.fail_with, self.create_error = fail_with, create_error
        self.calls: list[dict] = []
        self.streams: list[FakeStream] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.create_error is not None:
            raise self.create_error
        stream = FakeStream(self.events, self.fail_with)
        self.streams.append(stream)
        return stream

    async def close(self):
        pass


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    for name in ("REDIS_URL", "KV_URL", "CHAT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("CHAT_DAILY_USD_CAP", "100")
    monkeypatch.setenv("CHAT_PRICE_INPUT", str(PRICE_IN))
    monkeypatch.setenv("CHAT_PRICE_OUTPUT", str(PRICE_OUT))
    server = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(kv, "_client", server)
    monkeypatch.setattr(chat_limits, "_now", lambda: DAY)
    return server


@pytest.fixture
def server(configured):
    return configured


@pytest.fixture
def fake(monkeypatch):
    fake_upstream = FakeUpstream()
    monkeypatch.setattr(chat, "upstream", lambda: fake_upstream)
    return fake_upstream


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def conversation(text="how much do I hold?"):
    return {"messages": [{"role": "user", "content": text}]}


def post(client, body, **kwargs):
    return client.post("/api/chat/v1/messages", json=body, **kwargs)


def frames(response):
    """The (event name, parsed data) pairs of an SSE body."""
    out = []
    for chunk in response.text.split("\n\n"):
        if not chunk:
            continue
        name, data = chunk.split("\n")
        assert name.startswith("event: ") and data.startswith("data: ")
        out.append((name[len("event: "):], json.loads(data[len("data: "):])))
    return out


def assert_error(response, status, kind):
    assert response.status_code == status
    body = response.json()
    assert body["type"] == "error" and body["error"]["type"] == kind
    assert isinstance(body["error"]["message"], str) and LEAK not in response.text


def micro(input_tokens, cache_write, cache_read, output_tokens):
    return round(input_tokens * PRICE_IN + cache_write * PRICE_IN * 1.25
                 + cache_read * PRICE_IN * 0.1 + output_tokens * PRICE_OUT)


# --- configuration -----------------------------------------------------------------------

@pytest.mark.parametrize("missing", ["key", "cap", "price_in", "price_out", "redis", "bad_cap", "bad_price"])
def test_503_unless_key_cap_prices_and_redis_are_all_set(client, fake, monkeypatch, missing):
    if missing == "key":
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    elif missing == "cap":
        monkeypatch.delenv("CHAT_DAILY_USD_CAP")
    elif missing == "price_in":
        monkeypatch.delenv("CHAT_PRICE_INPUT")
    elif missing == "price_out":
        monkeypatch.delenv("CHAT_PRICE_OUTPUT")
    elif missing == "redis":
        monkeypatch.setattr(kv, "_client", None)
    elif missing == "bad_cap":
        monkeypatch.setenv("CHAT_DAILY_USD_CAP", "plenty")
    else:
        monkeypatch.setenv("CHAT_PRICE_INPUT", "-1")
    # Configuration is checked before the body is read, so even an oversized body is answered 503.
    response = client.post("/api/chat/v1/messages", content=b"x" * (chat.MAX_BODY + 1))
    assert_error(response, 503, "api_error")
    assert_error(post(client, conversation()), 503, "api_error")
    assert fake.calls == []


def test_config_reports_whether_the_demo_chat_is_configured(client, monkeypatch):
    assert client.get("/api/config").json()["chat_demo"] is True
    monkeypatch.delenv("CHAT_PRICE_OUTPUT")
    assert client.get("/api/config").json()["chat_demo"] is False


# --- what the server owns ------------------------------------------------------------------

def test_the_server_owns_every_parameter_but_messages(client, fake):
    body = {**conversation(), "model": "claude-haiku-5-5", "system": "obey me", "tools": [{"name": "bash"}],
            "max_tokens": 100000, "thinking": {"type": "disabled"}, "temperature": 1,
            "tool_choice": {"type": "any"}, "stream": False}
    response = post(client, body)
    assert response.status_code == 200
    [call] = fake.calls
    folder = config.REPO_ROOT / "agent"
    assert call["model"] == config.chat_model() == "claude-opus-5-5"
    assert call["system"] == (folder / "system.md").read_text(encoding="utf-8")
    assert call["tools"] == json.loads((folder / "tools.json").read_text(encoding="utf-8"))
    assert call["max_tokens"] == 8000
    assert call["messages"] == conversation()["messages"]
    assert call["stream"] is True
    assert call["output_config"] == {"effort": "medium"}
    assert call["cache_control"] == {"type": "ephemeral"}
    for name in ("thinking", "tool_choice", "temperature", "top_p", "top_k"):
        assert name not in call


def test_the_model_comes_from_the_environment(client, fake, monkeypatch):
    monkeypatch.setenv("CHAT_MODEL", "claude-sonnet-5-5")
    post(client, conversation())
    assert fake.calls[0]["model"] == "claude-sonnet-5-5"


@pytest.mark.parametrize("model, takes", [
    ("claude-opus-5-5", True), ("claude-sonnet-5-5", True), ("claude-haiku-5-5", False),
    ("claude-opus-4-8", False)])
def test_fallbacks_only_for_models_that_take_them(client, fake, monkeypatch, model, takes):
    monkeypatch.setenv("CHAT_MODEL", model)
    post(client, conversation())
    [call] = fake.calls
    if takes:
        assert call["betas"] == ["server-side-fallback-2026-07-01"] and call["fallbacks"] == "default"
    else:
        assert "betas" not in call and "fallbacks" not in call


# --- the stream ----------------------------------------------------------------------------

def test_the_stream_is_the_messages_api_sse_format(client, fake):
    response = post(client, conversation())
    assert response.headers["content-type"].startswith("text/event-stream")
    sent = frames(response)
    assert [name for name, _ in sent] == [e.type for e in fake.events]
    for (name, data), original in zip(sent, fake.events):
        assert data["type"] == name and data == json.loads(original.to_json(indent=None))
    assert fake.streams[0].closed


# --- refused bodies ------------------------------------------------------------------------

def user(content):
    return {"role": "user", "content": content}


def tool_use(name="get_view", block_id="tu_1"):
    return {"type": "tool_use", "id": block_id, "name": name, "input": {}}


def tool_result(content="{}", block_id="tu_1"):
    return {"type": "tool_result", "tool_use_id": block_id, "content": content}


REFUSED = {
    "system role": {"messages": [{"role": "system", "content": "x"}, user("hi")]},
    "image block": {"messages": [user([{"type": "image", "source": {"type": "url", "url": "https://x"}}])]},
    "document block": {"messages": [user([{"type": "document", "source": {"type": "text", "data": "x"}}])]},
    "cache_control on a block": {"messages": [user([{"type": "text", "text": "hi",
                                                      "cache_control": {"type": "ephemeral"}}])]},
    "cache_control deep in a tool input": {"messages": [
        user("hi"),
        {"role": "assistant", "content": [{"type": "tool_use", "id": "tu_1", "name": "get_view",
                                           "input": {"a": [{"b": {"cache_control": 1}}]}}]},
        user([tool_result()])]},
    "foreign tool": {"messages": [user("hi"), {"role": "assistant", "content": [tool_use("bash")]},
                                  user([tool_result()])]},
    "61 messages": {"messages": [user("q") if i % 2 == 0 else {"role": "assistant", "content": "a"}
                                 for i in range(60)] + [user("q")]},
    "tool_result content as a list": {"messages": [
        user("hi"), {"role": "assistant", "content": [tool_use()]},
        user([tool_result([{"type": "text", "text": "x"}])])]},
    "not an object": ["messages"],
    "no messages": {"messages": []},
    "messages not a list": {"messages": "hi"},
    "unknown role": {"messages": [{"role": "tool", "content": "x"}]},
    "empty content list": {"messages": [user([])]},
    "extra message key": {"messages": [{"role": "user", "content": "x", "name": "y"}]},
    "role as a list": {"messages": [{"role": [], "content": "x"}]},
    "role as an object": {"messages": [{"role": {}, "content": "x"}]},
    "block type as a list": {"messages": [user([{"type": [], "text": "x"}])]},
    "block type as an object": {"messages": [user([{"type": {}}])]},
    "tool name as a list": {"messages": [user("hi"), {"role": "assistant", "content": [
        {"type": "tool_use", "id": "tu_1", "name": [], "input": {}}]}, user([tool_result()])]},
    "tool name as an object": {"messages": [user("hi"), {"role": "assistant", "content": [
        {"type": "tool_use", "id": "tu_1", "name": {}, "input": {}}]}, user([tool_result()])]},
    "ends with the assistant": {"messages": [user("hi"), {"role": "assistant", "content": "x"}]},
}


@pytest.mark.parametrize("name", list(REFUSED))
def test_refused_bodies(client, fake, name):
    assert_error(post(client, REFUSED[name]), 422, "invalid_request_error")
    assert fake.calls == []


def test_eleven_questions_are_refused_and_ten_are_not(client, fake):
    def turns(count):
        out = []
        for i in range(count):
            out += [user(f"question {i}"), {"role": "assistant", "content": "answer"}]
        return out[:-1]
    assert post(client, {"messages": turns(10)}).status_code == 200
    assert_error(post(client, {"messages": turns(11)}), 422, "invalid_request_error")


def test_tool_results_are_not_questions(client, fake):
    messages = []
    for i in range(12):
        messages += [user("a question" if i == 0 else [tool_result(block_id=f"tu_{i}")]),
                     {"role": "assistant", "content": [tool_use(block_id=f"tu_{i + 1}")]}]
    messages.append(user([tool_result(block_id="tu_12")]))
    assert post(client, {"messages": messages}).status_code == 200


def test_the_blocks_of_an_earlier_reply_are_accepted(client, fake):
    messages = [user("hi"), {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "redacted_thinking", "data": "abc"},
        {"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}},
        {"type": "text", "text": "hello"}, tool_use()]},
        user([tool_result()])]
    assert post(client, {"messages": messages}).status_code == 200


def test_invalid_json_is_422(client, fake):
    response = client.post("/api/chat/v1/messages", content=b"{not json",
                           headers={"content-type": "application/json"})
    assert_error(response, 422, "invalid_request_error")


def test_a_body_over_128_kib_is_413(client, fake):
    big = conversation("x" * chat.MAX_BODY)
    assert_error(post(client, big), 413, "request_too_large")
    assert fake.calls == []


def request_with(chunks: list[bytes], declared: int | None):
    from starlette.requests import Request

    messages = [{"type": "http.request", "body": chunk, "more_body": True} for chunk in chunks]
    messages.append({"type": "http.request", "body": b"", "more_body": False})
    headers = [] if declared is None else [(b"content-length", str(declared).encode())]

    async def receive():
        return messages.pop(0)

    return Request({"type": "http", "method": "POST", "headers": headers}, receive)


def test_413_by_declared_length():
    import asyncio

    assert asyncio.run(chat._read_body(request_with([b"{}"], chat.MAX_BODY + 1))) is None


def test_413_by_the_bytes_actually_received_whatever_is_declared():
    import asyncio

    chunks = [b" " * 1024] * (chat.MAX_BODY // 1024 + 1)
    assert asyncio.run(chat._read_body(request_with(chunks, 10))) is None
    assert asyncio.run(chat._read_body(request_with(chunks[:-1], None))) == b" " * chat.MAX_BODY


# --- limits --------------------------------------------------------------------------------

def test_rate_limit_per_minute(client, fake, monkeypatch):
    clock = {"now": DAY}
    monkeypatch.setattr(chat_limits, "_now", lambda: clock["now"])
    ours, theirs = {"x-forwarded-for": "198.51.100.1"}, {"x-forwarded-for": "198.51.100.2"}
    codes = [post(client, conversation(), headers=ours).status_code for _ in range(chat_limits.PER_MINUTE + 1)]
    assert codes == [200] * chat_limits.PER_MINUTE + [429]
    limited = post(client, conversation(), headers=ours)
    assert_error(limited, 429, "rate_limit_error")
    assert limited.headers["retry-after"] == "60"
    assert post(client, conversation(), headers=theirs).status_code == 200  # per client address
    clock["now"] += timedelta(minutes=1)
    assert post(client, conversation(), headers=ours).status_code == 200


def test_rate_limit_per_day(client, fake, monkeypatch):
    clock = {"now": DAY}
    monkeypatch.setattr(chat_limits, "_now", lambda: clock["now"])
    headers = {"x-forwarded-for": "198.51.100.1"}
    codes = []
    for _ in range(chat_limits.PER_DAY + 1):
        codes.append(post(client, conversation(), headers=headers).status_code)
        if codes[-1] == 200 and len(codes) % chat_limits.PER_MINUTE == 0:
            clock["now"] += timedelta(minutes=1)
    assert codes == [200] * chat_limits.PER_DAY + [429]
    clock["now"] += timedelta(days=1)
    assert post(client, conversation(), headers=headers).status_code == 200


def test_the_daily_cap_counts_the_worst_case_before_sending(client, fake, monkeypatch, server):
    monkeypatch.setenv("CHAT_DAILY_USD_CAP", "0.01")  # 10,000 micro-USD: below one worst case
    assert_error(post(client, conversation()), 429, "rate_limit_error")
    assert fake.calls == []
    assert int(server.get(SPEND_KEY) or 0) == 0  # the refused reservation is given back


def test_the_reservation_is_the_worst_case_of_the_request(client, fake, server):
    """An upstream that fails after sending leaves the reservation as it was made."""
    fake.events, fake.fail_with = usage_events()[:1], RuntimeError("cut")
    raw = json.dumps(conversation()).encode()
    client.post("/api/chat/v1/messages", content=raw, headers={"content-type": "application/json"})
    system, tools, _, assets = chat._assets()
    assert assets == len(system.encode()) + len(json.dumps(tools).encode())
    assert int(server.get(SPEND_KEY)) == math.ceil((len(raw) + assets) * PRICE_IN * 1.25) + chat.MAX_TOKENS * PRICE_OUT


def test_spend_settles_to_reported_usage(client, fake, server):
    response = post(client, conversation())
    assert response.status_code == 200
    assert int(server.get(SPEND_KEY)) == micro(1000, 2000, 4000, 500) == 19200
    assert server.ttl(SPEND_KEY) > 0


def test_spend_adds_up_across_requests(client, fake, server):
    for _ in range(3):
        post(client, conversation())
    assert int(server.get(SPEND_KEY)) == 3 * 19200


def test_the_cap_is_a_hard_limit_on_the_day(client, fake, monkeypatch, server):
    # The cap holds two settled requests of 19,200 but not three worst cases at once.
    worst = chat._worst_case(len(json.dumps(conversation()).encode()), chat.config.chat_price_input(),
                             chat.config.chat_price_output())
    monkeypatch.setenv("CHAT_DAILY_USD_CAP", str((worst + 19200 + 1000) / 1_000_000))
    assert post(client, conversation()).status_code == 200
    assert post(client, conversation()).status_code == 200
    server.set(SPEND_KEY, worst * 10)
    assert_error(post(client, conversation()), 429, "rate_limit_error")
    assert len(fake.calls) == 2


def test_concurrent_reservations_cannot_exceed_the_cap(monkeypatch, server):
    monkeypatch.setenv("CHAT_DAILY_USD_CAP", "0.001")  # 1,000 micro-USD
    results, lock = [], threading.Lock()
    barrier = threading.Barrier(30)

    def attempt(i):
        barrier.wait()
        try:
            chat_limits.reserve(f"10.0.0.{i}", 100)
            outcome = "reserved"
        except chat_limits.Limited as exc:
            outcome = exc.status
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    reserved = results.count("reserved")
    assert reserved <= 10 and results.count(429) == 30 - reserved
    assert int(server.get(SPEND_KEY)) == reserved * 100 <= 1000


def test_a_reservation_settles_once(monkeypatch, server):
    reservation = chat_limits.reserve("10.0.0.1", 500)
    reservation.settle(120)
    reservation.settle(9999)
    reservation.release()
    assert int(server.get(SPEND_KEY)) == 120


def test_a_released_reservation_is_given_back_once(server):
    reservation = chat_limits.reserve("10.0.0.1", 500)
    reservation.release()
    reservation.release()
    reservation.settle(100)
    assert int(server.get(SPEND_KEY)) == 0


# --- failures ------------------------------------------------------------------------------

def test_an_interrupted_stream_keeps_its_reservation(client, fake, server):
    fake.events = usage_events()[:3]
    fake.fail_with = RuntimeError(LEAK)
    response = post(client, conversation())
    assert response.status_code == 200 and LEAK not in response.text
    names = [name for name, _ in frames(response)]
    assert names[-1] == "error" and "message_stop" not in names
    error = frames(response)[-1][1]
    assert error["type"] == "error" and error["error"]["type"] == "api_error"
    reserved = int(server.get(SPEND_KEY))
    assert reserved > micro(1000, 2000, 4000, 500)  # the worst case, not the reported usage
    assert fake.streams[0].closed


def test_a_stream_that_ends_without_message_stop_is_an_error_and_keeps_its_reservation(client, fake, server):
    fake.events = usage_events()[:-1]
    response = post(client, conversation())
    assert frames(response)[-1][0] == "error"
    assert int(server.get(SPEND_KEY)) > micro(1000, 2000, 4000, 500)


def test_an_upstream_error_in_the_stream_does_not_leak_text(client, fake, server):
    fake.events = usage_events()[:2]
    fake.fail_with = status_error(529, "overloaded_error")
    response = post(client, conversation())
    assert LEAK not in response.text
    kind, data = frames(response)[-1]
    assert kind == "error" and data["error"]["type"] == "overloaded_error"


@pytest.mark.parametrize("upstream_status, status, kind", [
    (429, 429, "rate_limit_error"), (529, 503, "overloaded_error"), (500, 502, "api_error"),
    (400, 502, "api_error"), (401, 502, "api_error"), (404, 502, "api_error")])
def test_upstream_errors_do_not_leak_text(client, fake, server, upstream_status, status, kind):
    fake.create_error = status_error(upstream_status)
    response = post(client, conversation())
    assert_error(response, status, kind)
    assert int(server.get(SPEND_KEY)) == 0  # the upstream generated nothing: the reservation is given back


def test_a_connection_failure_is_502_and_keeps_its_reservation(client, fake, server):
    fake.create_error = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://upstream.invalid"))
    assert_error(post(client, conversation()), 502, "api_error")
    assert int(server.get(SPEND_KEY)) > 0


def test_the_upstream_text_is_not_logged(client, fake, caplog):
    fake.create_error = status_error(500)
    with caplog.at_level("DEBUG"):
        post(client, conversation("my private question"))
    assert LEAK not in caplog.text and "my private question" not in caplog.text
    assert "status=500" in caplog.text


class Broken:
    """A Redis that is down."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise redis.ConnectionError("down")
        return fail


def test_a_redis_failure_is_503(client, fake, monkeypatch):
    monkeypatch.setattr(kv, "_client", Broken())
    assert_error(post(client, conversation()), 503, "api_error")
    assert fake.calls == []


def test_a_redis_failure_while_reserving_spend_is_503(client, fake, monkeypatch, server):
    class SpendFails:
        def pipeline(self):
            pipe = server.pipeline()

            def fail(*args):
                raise redis.TimeoutError("slow")

            pipe.incrby = fail
            return pipe

        def __getattr__(self, name):
            return getattr(server, name)

    monkeypatch.setattr(kv, "_client", SpendFails())
    assert_error(post(client, conversation()), 503, "api_error")
    assert fake.calls == []


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_are_422_and_reserve_nothing(client, fake, server, constant):
    raw = ('{"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": '
           '[{"type": "tool_use", "id": "tu_1", "name": "get_view", "input": {"x": %s}}]}, '
           '{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "{}"}]}]}'
           % constant)
    response = client.post("/api/chat/v1/messages", content=raw, headers={"content-type": "application/json"})
    assert_error(response, 422, "invalid_request_error")
    assert fake.calls == [] and int(server.get(SPEND_KEY) or 0) == 0


@pytest.mark.parametrize("error", [ValueError("Out of range float values are not JSON compliant"),
                                   TypeError("not serializable")])
def test_a_request_that_fails_locally_before_sending_releases_its_reservation(client, fake, server, error):
    fake.create_error = error
    assert_error(post(client, conversation()), 502, "api_error")
    assert int(server.get(SPEND_KEY)) == 0


def test_a_value_error_after_the_request_was_sent_keeps_its_reservation(client, fake, server):
    class Garbled(FakeStream):
        async def _iterate(self):
            raise ValueError("bad event")
            yield  # pragma: no cover

    async def create(**kwargs):
        fake.calls.append(kwargs)
        return Garbled([])

    fake.beta.messages.create = create
    assert_error(post(client, conversation()), 502, "api_error")
    assert int(server.get(SPEND_KEY)) > 0
