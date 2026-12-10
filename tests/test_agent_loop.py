"""The assistant's conversation loop: tool round trips, rollbacks, the step limit and proposals."""

from __future__ import annotations

import asyncio
import copy

import pytest

from backend.agent import loop, tools
from scripts import vault
from tests.test_agent_tools import ENTRY, FakeBook


def text(t):
    return {"type": "text", "text": t}


def tool_use(id, name="get_book_context", tool_input=None):
    return {"type": "tool_use", "id": id, "name": name, "input": {} if tool_input is None else tool_input}


def reply(content, stop_reason="end_turn"):
    return {"content": content, "stop_reason": stop_reason}


def propose(id):
    return tool_use(id, "propose_transaction", {"draft": "raw", "summary": "Buy 1 X"})


class Script:
    """A `send` that plays `script` in order; a step is a reply or a function of the request."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests: list[list[dict]] = []
        self.on_text = None

    async def __call__(self, messages, on_text):
        self.requests.append(copy.deepcopy(messages))
        self.on_text = on_text
        if len(self.requests) > len(self.steps):
            raise AssertionError("the script ran out")
        step = self.steps[len(self.requests) - 1]
        return step(messages, on_text) if callable(step) else step


def fail_with(exc):
    def step(_messages, _on_text):
        raise exc

    return step


def question(t="q"):
    return [{"role": "user", "content": [text(t)]}]


def turn(send, messages=None, book=None, **kwargs):
    events: list[dict] = []
    result = asyncio.run(
        loop.run_turn(send, question() if messages is None else messages, book or FakeBook(),
                      events.append, **kwargs)
    )
    return result, events


def tool_use_ids(messages):
    return [b["id"] for m in messages if m["role"] == "assistant" for b in m["content"] if b["type"] == "tool_use"]


def result_ids(messages):
    return [
        b["tool_use_id"]
        for m in messages
        if m["role"] == "user" and isinstance(m["content"], list)
        for b in m["content"]
        if b["type"] == "tool_result"
    ]


def alternates(messages):
    return all(m["role"] == ("user" if i % 2 == 0 else "assistant") for i, m in enumerate(messages))


def test_a_tool_round_trip_keeps_assistant_blocks_unchanged():
    thinking = {"type": "thinking", "thinking": "hmm", "signature": "sig-abc"}
    first = [thinking, text("Let me look."), tool_use("t1")]
    send = Script(reply(first, "tool_use"), reply([text("All set.")]))
    out, events = turn(send, question("How is my book?"))
    assert out.status == "done"
    assert len(out.messages) == 4
    assert out.messages[0] == {"role": "user", "content": [text("How is my book?")]}
    assert out.messages[1] == {"role": "assistant", "content": first}
    assert out.messages[2] == {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "t1", "content": '{"today":"2026-01-01"}'}],
    }
    assert out.messages[3] == {"role": "assistant", "content": [text("All set.")]}
    assert len(send.requests) == 2 and len(send.requests[1]) == 3
    assert [e for e in events if e["type"] == "activity"] == [
        {"type": "activity", "label": "Read book context (accounts, instruments, dates)"}
    ]
    assert events[-1] == {"type": "done", "status": "done"}


def test_a_rejected_call_emits_no_read_activity():
    send = Script(reply([tool_use("x", "run_query", {})], "tool_use"), reply([text("ok")]))
    out, events = turn(send)
    assert out.messages[2]["content"][0]["is_error"] is True
    assert [e for e in events if e["type"] == "activity"] == []


def test_send_receives_a_callback_that_emits_text_events():
    def stream(_messages, on_text):
        on_text("Hel")
        on_text("lo")
        return reply([text("Hello")])

    out, events = turn(Script(stream))
    assert out.status == "done"
    assert events[:2] == [{"type": "text", "text": "Hel"}, {"type": "text", "text": "lo"}]


def test_parallel_tool_calls_answer_in_one_user_message():
    send = Script(
        reply([tool_use("a"), tool_use("b", "get_view", {"view": "holdings"})], "tool_use"),
        reply([text("done")]),
    )
    book = FakeBook()
    out, _ = turn(send, book=book)
    assert len(out.messages) == 4
    assert [b["tool_use_id"] for b in out.messages[2]["content"]] == ["a", "b"]
    assert [c[0] for c in book.calls] == ["context", "view"]


def test_a_tool_error_is_flagged_with_is_error():
    send = Script(reply([tool_use("x", "nope")], "tool_use"), reply([text("ok")]))
    out, _ = turn(send)
    block = out.messages[2]["content"][0]
    assert block["is_error"] is True and block["type"] == "tool_result"
    assert "Unknown tool" in block["content"]


def test_a_successful_result_has_no_is_error_key():
    out, _ = turn(Script(reply([tool_use("x")], "tool_use"), reply([text("ok")])))
    assert "is_error" not in out.messages[2]["content"][0]


def test_refusal_rolls_the_question_back():
    out, events = turn(Script(reply([], "refusal")))
    assert out.status == "refused"
    assert out.messages == []
    assert events[-1] == {"type": "done", "status": "refused"}
    history = [*question("q1"), {"role": "assistant", "content": [text("a")]}]
    out, _ = turn(Script(reply([], "refusal")), history + question("q2"))
    assert out.messages == history


def test_a_refusal_after_tool_rounds_removes_the_whole_question():
    send = Script(reply([tool_use("t1")], "tool_use"), reply([], "refusal"))
    out, _ = turn(send, question("buy"))
    assert out.status == "refused"
    assert out.messages == []


def test_max_tokens_with_a_tool_use_runs_nothing():
    book = FakeBook()
    out, _ = turn(Script(reply([propose("p1")], "max_tokens")), book=book)
    assert out.status == "truncated"
    assert out.messages == [] and out.pending is None
    assert book.calls == []


def test_max_tokens_without_a_tool_use_keeps_the_partial_answer():
    out, _ = turn(Script(reply([text("partial")], "max_tokens")))
    assert out.status == "truncated"
    assert out.messages[1] == {"role": "assistant", "content": [text("partial")]}


def test_pause_turn_appends_the_content_and_asks_again():
    paused = [{"type": "server_tool_use", "id": "s1", "name": "x", "input": {}}]
    send = Script(reply(paused, "pause_turn"), reply([text("done")]))
    out, _ = turn(send)
    assert out.status == "done"
    assert send.requests[1][1] == {"role": "assistant", "content": paused}
    assert len(out.messages) == 3


def test_an_unknown_stop_reason_without_a_tool_use_ends_the_turn():
    out, _ = turn(Script(reply([text("stopped")], "stop_sequence")))
    assert out.status == "done"
    assert len(out.messages) == 2


def test_only_a_tool_use_stop_reason_runs_tools():
    book = FakeBook()
    out, _ = turn(Script(reply([tool_use("t1")], "end_turn")), book=book)
    assert out.status == "truncated"
    assert out.messages == []
    assert book.calls == []


def test_a_send_error_propagates_and_leaves_the_history_untouched():
    boom = RuntimeError("network down")
    history = question("q")
    before = copy.deepcopy(history)
    send = Script(reply([tool_use("t1")], "tool_use"), fail_with(boom))
    with pytest.raises(RuntimeError, match="network down"):
        turn(send, history)
    assert history == before


def test_stops_after_eight_steps():
    assert loop.MAX_STEPS == 8
    send = Script(*[reply([tool_use(f"t{i}")], "tool_use") for i in range(20)])
    out, events = turn(send)
    assert out.status == "limit"
    assert len(send.requests) == 8
    assert result_ids(out.messages) == tool_use_ids(out.messages)
    assert len(tool_use_ids(out.messages)) == 8
    last = out.messages[-1]
    assert last["role"] == "user" and last["content"][0]["is_error"] is True
    assert alternates(out.messages)
    assert events[-1] == {"type": "done", "status": "limit"}


def test_after_the_limit_the_next_question_joins_the_pending_user_message():
    send = Script(*[reply([tool_use(f"t{i}")], "tool_use") for i in range(8)])
    at_limit, _ = turn(send)
    history = loop.open_question(at_limit.messages, "continue")
    assert len(history) == len(at_limit.messages)
    merged = history[-1]
    assert merged["role"] == "user"
    assert merged["content"][-1] == text("continue")
    assert merged["content"][:-1] == at_limit.messages[-1]["content"]
    assert at_limit.messages[-1]["content"][-1] != text("continue")
    resumed, _ = turn(Script(reply([text("continuing")])), history, base=at_limit.messages)
    assert resumed.status == "done"
    assert alternates(resumed.messages)
    failed, _ = turn(Script(reply([], "refusal")), history, base=at_limit.messages)
    assert failed.messages == at_limit.messages


def test_open_question_adds_a_user_message_after_an_assistant_one():
    history = [*question("a"), {"role": "assistant", "content": [text("b")]}]
    assert loop.open_question(history, "c") == [*history, *question("c")]
    assert len(history) == 2
    assert loop.open_question([], "c") == question("c")


def test_run_turn_does_not_modify_the_history_it_is_given():
    history = question("q")
    before = copy.deepcopy(history)
    out, _ = turn(Script(reply([text("a")])), history)
    assert history == before
    assert len(out.messages) == 2 and out.messages is not history


def test_an_empty_reply_is_no_answer_and_the_conversation_goes_on():
    empties = [
        reply([], "end_turn"),
        reply([], "max_tokens"),
        reply([], "pause_turn"),
        reply([text("")], "end_turn"),
        reply([text("  \n"), text("")], "max_tokens"),
    ]
    for empty in empties:
        first, _ = turn(Script(reply([text("first")])), question("q1"))
        second, _ = turn(Script(empty), loop.open_question(first.messages, "q2"), base=first.messages)
        assert second.status == "truncated"
        assert second.messages == first.messages
        third, _ = turn(Script(reply([text("third")])), loop.open_question(second.messages, "q3"))
        assert third.status == "done"
        assert [m["role"] for m in third.messages] == ["user", "assistant", "user", "assistant"]


def test_a_reply_with_a_block_other_than_empty_text_is_kept():
    thinking = {"type": "thinking", "thinking": "", "signature": "s"}
    out, _ = turn(Script(reply([thinking, text("")])))
    assert out.status == "done"
    assert len(out.messages) == 2


def test_proposal_ends_the_turn():
    thinking = {"type": "thinking", "thinking": "hm", "signature": "s"}
    content = [thinking, text("Here it is."), propose("p1")]
    send = Script(reply(content, "tool_use"))
    book = FakeBook()
    out, events = turn(send, question("buy"), book)
    assert out.status == "proposal"
    assert len(send.requests) == 1
    assert out.pending == tools.Proposed(entry=ENTRY, summary=vault.describe(ENTRY))
    assert out.tool_use_id == "p1"
    assert out.messages[-1] == {"role": "assistant", "content": content}
    assert tool_use_ids(out.messages) == ["p1"] and result_ids(out.messages) == []
    proposals = [e for e in events if e["type"] == "proposal"]
    assert proposals == [{"type": "proposal", "id": None, "summary": vault.describe(ENTRY), "entry": ENTRY}]
    assert events[-1] == {"type": "done", "status": "proposal"}
    assert [c[0] for c in book.calls] == ["preview"]


def test_a_proposal_that_fails_the_gate_goes_back_to_the_model():
    book = FakeBook(preview={"errors": ["does not balance"], "entry": ""})
    send = Script(reply([propose("p1")], "tool_use"), reply([text("fixing")]))
    out, events = turn(send, book=book)
    assert out.status == "done" and out.pending is None
    block = send.requests[1][-1]["content"][0]
    assert block["is_error"] is True and "does not balance" in block["content"]
    assert not any(e["type"] == "proposal" for e in events)


def test_tools_beside_a_proposal_are_answered_and_handed_back():
    send = Script(reply([tool_use("a"), propose("p1"), tool_use("b", "get_view", {"view": "goals"})], "tool_use"))
    book = FakeBook()
    out, _ = turn(send, book=book)
    assert out.status == "proposal" and out.tool_use_id == "p1"
    assert [b["tool_use_id"] for b in out.results] == ["a", "b"]
    assert out.result_categories == {"book context (accounts, instruments, dates)", "goals view"}
    assert out.sent_categories == set()
    assert [c[0] for c in book.calls] == ["context", "preview", "view"]


def test_a_second_proposal_in_one_message_is_refused_without_a_gate_call():
    send = Script(reply([propose("p1"), propose("p2")], "tool_use"))
    book = FakeBook()
    out, _ = turn(send, book=book)
    assert out.status == "proposal" and out.tool_use_id == "p1"
    assert [b["tool_use_id"] for b in out.results] == ["p2"]
    assert out.results[0]["is_error"] is True
    assert [c[0] for c in book.calls] == ["preview"]


def test_a_proposal_at_the_step_limit_is_not_run():
    steps = [reply([tool_use(f"t{i}")], "tool_use") for i in range(7)] + [reply([propose("p1")], "tool_use")]
    book = FakeBook()
    out, _ = turn(Script(*steps), book=book)
    assert out.status == "limit" and out.pending is None
    assert "preview" not in [c[0] for c in book.calls]


def test_sent_categories_lists_each_tool_result_once():
    send = Script(
        reply([tool_use("a"), tool_use("b", "get_view", {"view": "drift"})], "tool_use"),
        reply([tool_use("c", "get_view", {"view": "drift"}), tool_use("d", "run_query", {"bql": "SELECT 1"})], "tool_use"),
        reply([text("done")]),
    )
    out, _ = turn(send)
    assert out.status == "done"
    assert out.sent_categories == {
        "book context (accounts, instruments, dates)",
        "drift view",
        "query results",
    }


def test_sent_categories_counts_only_results_that_were_sent():
    steps = [reply([tool_use("a")], "tool_use")]
    steps += [reply([tool_use(f"q{i}", "get_view", {"view": "drift"})], "tool_use") for i in range(6)]
    steps += [reply([tool_use("last", "run_query", {"bql": "SELECT 1"})], "tool_use")]
    out, _ = turn(Script(*steps))
    assert out.status == "limit"
    assert "query results" not in out.sent_categories
    assert out.sent_categories == {"book context (accounts, instruments, dates)", "drift view"}


def test_sent_categories_skip_calls_that_failed_validation():
    send = Script(reply([tool_use("x", "get_view", {"view": "secrets"})], "tool_use"), reply([text("ok")]))
    out, _ = turn(send)
    assert out.sent_categories == set()


def test_the_caller_set_is_updated_before_each_request_even_when_a_request_fails():
    sent: set[str] = set()
    send = Script(reply([tool_use("a")], "tool_use"), fail_with(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        turn(send, sent=sent)
    assert sent == {"book context (accounts, instruments, dates)"}


def test_a_seeded_set_is_returned_with_the_new_categories_added():
    sent = {"transactions"}
    out, _ = turn(Script(reply([tool_use("a")], "tool_use"), reply([text("ok")])), sent=sent)
    assert out.sent_categories is sent
    assert sent == {"transactions", "book context (accounts, instruments, dates)"}


def test_a_book_that_raises_becomes_a_tool_error_and_the_turn_goes_on():
    book = FakeBook(context=lambda: (_ for _ in ()).throw(RuntimeError("down")))
    out, _ = turn(Script(reply([tool_use("a")], "tool_use"), reply([text("sorry")])), book=book)
    assert out.status == "done"
    assert out.messages[2]["content"][0]["is_error"] is True


def test_a_reply_without_content_is_an_error():
    with pytest.raises(ValueError):
        turn(Script({"stop_reason": "end_turn"}))
