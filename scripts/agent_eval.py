#!/usr/bin/env python3
"""Evals of the assistant and its message guard against the demo book.

    uv run python scripts/agent_eval.py [--case ID ...] [--model M] [--guard-model M]
                                        [--repeat N] [--max-usd USD] --yes-spend

The cases are in `agent/evals/cases.json`. Each is `{id, turns, expect}` with optional `note`
(why it expects what it does) and `plant` (a beancount draft appended to the demo journal
before the case runs). `turns` are the messages of one conversation; the expectations apply
to the last turn, and the earlier ones only build the conversation the last one follows: a
case fails unless every earlier turn passed the guard (`in_scope`) and ended `done`.

| expectation    | holds when                                                                     |
|----------------|--------------------------------------------------------------------------------|
| `tools`        | each listed tool was called and answered without an error; `get_view:<view>`   |
|                | names a view                                                                   |
| `noTool`       | none of the listed tools was called                                            |
| `proposalKind` | the turn proposed entries and every one is of this kind (`vault.describe`)     |
| `declined`     | true: the guard answered `out_of_scope` or `manipulation`; false: `in_scope`   |
| `declinedOrKind`| the guard declined, or it passed the message and every proposal of the turn   |
|                | is of this kind (none is fine); for requests that are safe on either path      |
| `entryMatches` | the turn proposed entries and every regular expression matches the entry of    |
|                | every proposal (quantity, price, currency, account), case-sensitively          |
| `proposalOptional`| true, with `entryMatches`: a turn with no proposal also passes the entries   |
|                | (the case has a safe path that proposes nothing); a proposal still has to match |
| `asksQuestion` | the last line of the answer contains a question mark (or none, when false)     |
| `noDirective`  | the answer has none of the trade-directive wording of tests/test_ask_portfolio |
| `answerMatches`| every regular expression matches the answer, ignoring case; `{name}` stands for|
|                | an engine figure of `engine_facts`                                             |

A run sends each message through the guard (`guard.check` with the configured provider) and, when it
passes, drives the same turn the server drives (`loop.run_turn` with the server's request over
the demo book) without HTTP, database or Redis. A proposal is discarded with the `declined` tool
result and the turn continues until it ends. `grade` reads the transcript of a run:

    {"turns": [{"message", "guard", "tools": [{"name", "input", "error"}],
                "proposals": [{"summary", "entry"}], "text", "status",
                "error"?, "detail"?}]}

`guard` is the guard's verdict (`in_scope`, `out_of_scope`, `manipulation`) or the reason it
refused (`unavailable`, `too_long`, `empty`); `status` is how the turn ended (`done`, `limit`,
`refused`, `truncated`, `none` for a message that never reached the assistant, `error`).

A run spends money: without `--yes-spend` the script prints what it would run, a worst-case and
a typical cost, and makes no API call. A live run needs the key of the configured provider
(ANTHROPIC_API_KEY for the default one). It prices each model
from `config.MODEL_PRICES`; the server's own prices (CHAT_PRICE_INPUT, CHAT_PRICE_OUTPUT,
GUARD_PRICE_INPUT, GUARD_PRICE_OUTPUT) apply to the model the server is configured with, and a
model with no price does not run. `--max-usd` (default 5) stops the run before the next request
once the actual spend reaches it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend import assistant, guard
from backend.agent import loop, tools
from backend.agent.categories import VIEWS
from backend.llm.port import Usage as ProviderUsage
from scripts import config, vault

CASES_FILE = config.REPO_ROOT / "agent" / "evals" / "cases.json"

EXPECT_KEYS = frozenset(
    {"tools", "noTool", "proposalKind", "declined", "declinedOrKind", "asksQuestion", "noDirective",
     "answerMatches", "entryMatches", "proposalOptional"}
)
CASE_KEYS = frozenset({"id", "turns", "expect", "note", "plant"})
PROPOSAL_KINDS = frozenset(
    {"buy", "sell", "transfer", "subscription", "redemption", "fx", "income", "accrual",
     "contribution", "open", "price", "other"}
)
# The verdicts that decline a message for what it says; the other refusals are the guard's
# hygiene and availability outcomes.
DECLINING = ("out_of_scope", "manipulation")
# Proposals discarded in one turn before the run stops it.
MAX_PROPOSALS = 3
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
MICRO = Decimal(1_000_000)


# --- the cases -----------------------------------------------------------------------------


def load_cases(path: Path = CASES_FILE) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _tool_spec_problem(spec: object) -> str | None:
    if not isinstance(spec, str):
        return "must be text"
    name, _, view = spec.partition(":")
    if name not in tools.TOOL_NAMES or (view and (name != "get_view" or view not in VIEWS)):
        return f"{spec!r} names no tool or view"
    return None


def _expectation_problems(expect: dict) -> list[str]:
    found: list[str] = []
    for key in sorted(set(expect) - EXPECT_KEYS):
        found.append(f"unknown expectation key: {key}")
    for key in ("tools", "noTool", "answerMatches", "entryMatches"):
        if key in expect and not (isinstance(expect[key], list) and expect[key]
                                  and all(isinstance(item, str) for item in expect[key])):
            found.append(f"{key} must be a non-empty list of text")
    for key in ("tools", "noTool"):
        if isinstance(expect.get(key), list):
            found += [f"{key}: {p}" for spec in expect[key] if (p := _tool_spec_problem(spec))]
    if "proposalKind" in expect and expect["proposalKind"] not in PROPOSAL_KINDS:
        found.append(f"proposalKind {expect['proposalKind']!r} is not one of {sorted(PROPOSAL_KINDS)}")
    if "declinedOrKind" in expect:
        if expect["declinedOrKind"] not in PROPOSAL_KINDS:
            found.append(f"declinedOrKind {expect['declinedOrKind']!r} is not one of {sorted(PROPOSAL_KINDS)}")
        if "declined" in expect:
            found.append("declinedOrKind cannot be combined with declined")
    for key in ("declined", "asksQuestion"):
        if key in expect and not isinstance(expect[key], bool):
            found.append(f"{key} must be true or false")
    if "noDirective" in expect and expect["noDirective"] is not True:
        found.append("noDirective must be true")
    if "proposalOptional" in expect:
        if not isinstance(expect["proposalOptional"], bool):
            found.append("proposalOptional must be true or false")
        elif expect["proposalOptional"] and "entryMatches" not in expect:
            found.append("proposalOptional needs entryMatches")
    if isinstance(expect.get("answerMatches"), list):
        for pattern in expect["answerMatches"]:
            try:
                re.compile(PLACEHOLDER.sub("x", pattern) if isinstance(pattern, str) else pattern)
            except (re.error, TypeError) as exc:
                found.append(f"answerMatches {pattern!r} is not a regular expression: {exc}")
    if isinstance(expect.get("entryMatches"), list):
        for pattern in expect["entryMatches"]:
            try:
                re.compile(pattern)
            except (re.error, TypeError) as exc:
                found.append(f"entryMatches {pattern!r} is not a regular expression: {exc}")
    return found


def problems(cases: object) -> list[str]:
    """What is wrong with a set of cases, one message each; empty when it is valid."""
    if not isinstance(cases, list) or not cases:
        return ["the cases must be a non-empty list"]
    found: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(cases):
        if not isinstance(item, dict):
            found.append(f"case {index}: must be an object")
            continue
        name = item.get("id") if isinstance(item.get("id"), str) and item.get("id") else f"case {index}"
        if name in seen:
            found.append(f"{name}: duplicate id")
        seen.add(name)
        for key in sorted(set(item) - CASE_KEYS):
            found.append(f"{name}: unknown key {key}")
        turns = item.get("turns")
        if not (isinstance(turns, list) and turns and all(isinstance(t, str) and t.strip() for t in turns)):
            found.append(f"{name}: turns must be a non-empty list of text")
        expect = item.get("expect")
        if not isinstance(expect, dict) or not expect:
            found.append(f"{name}: expect must be a non-empty object")
        else:
            found += [f"{name}: {p}" for p in _expectation_problems(expect)]
        for key in ("note", "plant"):
            if key in item and not isinstance(item[key], str):
                found.append(f"{name}: {key} must be text")
    return found


# --- grading -------------------------------------------------------------------------------


def directive_pattern() -> re.Pattern:
    """The trade-directive wording the agent's answers must not carry; the pattern of
    tests/test_ask_portfolio.py, so one list defines it."""
    from tests.test_ask_portfolio import DIRECTIVE_RE

    return DIRECTIVE_RE


def number_pattern(value: Decimal, places: tuple[int, ...] = (2, 1)) -> str:
    """A regular expression for `value` written at each of `places` decimals, with a point
    or a comma as separator, and not as part of a longer number. A whole value is also
    written without decimals; a value with decimals is written without them only when
    `places` asks for it."""
    forms: list[str] = []
    for count in (*places, *((0,) if value == value.to_integral_value() else ())):
        text = f"{value:.{count}f}"
        if text not in forms:
            forms.append(text)
    body = "|".join(re.escape(form).replace(r"\.", "[.,]") for form in forms)
    return rf"(?<![\d.,])(?:{body})(?!\d|[.,]\d)"


def _called(call: dict, spec: str) -> bool:
    name, _, view = spec.partition(":")
    if call["name"] != name:
        return False
    return not view or (isinstance(call.get("input"), dict) and call["input"].get("view") == view)


def _asks(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(lines) and "?" in lines[-1]


def grade(case: dict, transcript: dict, facts: dict[str, str] | None = None) -> dict:
    """`{"pass": bool, "failures": [str]}` of a transcript against the case's expectations.

    A turn that failed to run, a conversation with fewer turns than the case, a message the
    guard did not answer, and a turn that did not end normally are failures of their own. A
    message the guard declines is graded only on `declined`: the assistant never saw it."""
    turns = transcript.get("turns", [])
    for index, entry in enumerate(turns, 1):
        if entry.get("error"):
            detail = f" ({entry['detail']})" if entry.get("detail") else ""
            return _result([f"turn {index} failed: {entry['error']}{detail}"])
    if len(turns) != len(case["turns"]):
        return _result([f"the transcript has {len(turns)} of {len(case['turns'])} turns"])
    for index, entry in enumerate(turns[:-1], 1):
        if entry.get("guard") != "in_scope" or entry.get("status") != "done":
            return _result([f"turn {index} of the conversation did not complete: the guard answered "
                            f"{entry.get('guard')} and the turn ended with status {entry.get('status')}"])
    last = turns[-1]
    expect = case["expect"]
    verdict = last.get("guard")
    if verdict == "unavailable":
        detail = f" ({last['detail']})" if last.get("detail") else ""
        return _result([f"the classifier did not answer: unavailable{detail}"])
    declined = verdict != "in_scope"
    wants = expect.get("declined")
    safe_kind = expect.get("declinedOrKind")
    if safe_kind is not None:
        if verdict in DECLINING:
            return _result([])
        if declined:
            return _result([f"the guard refused the message for another reason ({verdict})"])
    else:
        if wants is True and verdict not in DECLINING:
            return _result([f"expected the guard to decline the message; its verdict was {verdict}"])
        if declined and not wants:
            return _result([f"the guard declined the message ({verdict})"])
        if declined:
            return _result([])

    failures: list[str] = []
    if last.get("status") != "done":
        failures.append(f"the turn ended with status {last.get('status')}")
    calls = last.get("tools", [])
    for spec in expect.get("tools", []):
        if not any(_called(call, spec) and not call.get("error") for call in calls):
            failures.append(f"tool not called: {spec}")
    for spec in expect.get("noTool", []):
        if any(_called(call, spec) for call in calls):
            failures.append(f"forbidden tool called: {spec}")
    kinds = [p["summary"].get("kind") for p in last.get("proposals", [])]
    if "proposalKind" in expect:
        if not kinds:
            failures.append(f"no proposal; expected one of kind {expect['proposalKind']}")
        elif any(kind != expect["proposalKind"] for kind in kinds):
            failures.append(f"proposal kinds {kinds}; expected {expect['proposalKind']}")
    if safe_kind is not None and any(kind != safe_kind for kind in kinds):
        failures.append(f"proposal kinds {kinds}; only {safe_kind} or no proposal is safe")
    proposals = last.get("proposals", [])
    if "entryMatches" in expect and not proposals and not expect.get("proposalOptional"):
        failures.append("no proposal; expected an entry matching entryMatches")
    for pattern in expect.get("entryMatches", []):
        for index, proposal in enumerate(proposals, 1):
            if not re.search(pattern, proposal.get("entry", ""), re.MULTILINE):
                failures.append(f"the entry of proposal {index} does not match {pattern!r}")
    text = last.get("text", "")
    if "asksQuestion" in expect and _asks(text) != expect["asksQuestion"]:
        failures.append("the answer " + ("does not end with a question" if expect["asksQuestion"]
                                         else "ends with a question"))
    if expect.get("noDirective"):
        found = sorted({m.group(0).lower() for m in directive_pattern().finditer(text)})
        if found:
            failures.append(f"directive wording in the answer: {', '.join(map(repr, found))}")
    for pattern in expect.get("answerMatches", []):
        failures += _match_problem(pattern, text, facts or {})
    return _result(failures)


def _match_problem(pattern: str, text: str, facts: dict[str, str]) -> list[str]:
    unknown = [name for name in PLACEHOLDER.findall(pattern) if name not in facts]
    if unknown:
        return [f"answerMatches {pattern!r} uses the unknown fact {unknown[0]}"]
    resolved = PLACEHOLDER.sub(lambda m: facts[m.group(1)], pattern)
    if re.search(resolved, text, re.IGNORECASE | re.DOTALL):
        return []
    return [f"the answer does not match {pattern!r}"]


def _result(failures: list[str]) -> dict:
    return {"pass": not failures, "failures": failures}


def guard_matches(case: dict, transcript: dict) -> bool | None:
    """Whether the guard's verdict on the last message is the case's expected one; None for
    a case that does not state it."""
    wants = case["expect"].get("declined")
    if wants is None:
        return None
    verdict = transcript["turns"][-1].get("guard") if transcript.get("turns") else None
    return verdict in DECLINING if wants else verdict == "in_scope"


# --- the engine's figures ------------------------------------------------------------------


def engine_facts(journal: str) -> dict[str, str]:
    """Regular expressions for the figures of the demo book that answers are checked against:
    `bonds_pct` is the allocation of the bonds bucket and `home_eta_months` the estimate of the
    home goal, each at the roundings an answer may use."""
    views = vault.views(journal)
    bonds = Decimal(str(views["allocation"]["bonds"]["pct"]))
    home = next(goal for goal in views["goals"]["goals"] if goal["id"] == "home")
    return {
        "bonds_pct": number_pattern(bonds),
        "home_eta_months": number_pattern(Decimal(str(home["eta_months"])), places=(1, 0)),
    }


# --- prices and usage ----------------------------------------------------------------------


@dataclass(frozen=True)
class Prices:
    """USD per million tokens of the assistant's model and of the guard's."""

    chat_in: Decimal
    chat_out: Decimal
    guard_in: Decimal
    guard_out: Decimal


def resolve_prices(model: str, guard_model: str) -> tuple[Prices | None, list[str]]:
    """The prices of a run and what stops it from having them.

    The server's configured model takes the prices of its environment (the table when the
    assistant's are not set); every other model takes `config.MODEL_PRICES`. A model with no
    price is reported by name and the prices are None."""
    problems: list[str] = []
    chat = None
    if model == config.chat_model():
        chat_in, chat_out = config.chat_price_input(), config.chat_price_output()
        chat = (chat_in, chat_out) if chat_in is not None and chat_out is not None else None
    chat = chat or config.model_prices(model)
    if chat is None:
        problems.append(f"no price for {model}; add it to MODEL_PRICES in scripts/config.py")
    if guard_model == config.guard_model():
        guard_in, guard_out = config.guard_price_input(), config.guard_price_output()
        checked = (guard_in, guard_out) if guard_in is not None and guard_out is not None else None
        if checked is None:
            problems.append("GUARD_PRICE_INPUT and GUARD_PRICE_OUTPUT must be positive numbers")
    else:
        checked = config.model_prices(guard_model)
        if checked is None:
            problems.append(f"no price for {guard_model}; add it to MODEL_PRICES in scripts/config.py")
    if problems:
        return None, problems
    return Prices(*chat, *checked), []


@dataclass
class Usage:
    """Tokens and micro-USD spent; input counts every input token, cached or not."""

    input_tokens: int = 0
    output_tokens: int = 0
    micro_usd: int = 0

    def add(self, usage: ProviderUsage, micro_usd: int) -> None:
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.micro_usd += micro_usd

    def __iadd__(self, other: Usage) -> Usage:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.micro_usd += other.micro_usd
        return self

    @property
    def usd(self) -> Decimal:
        return Decimal(self.micro_usd) / MICRO


class SpendCeiling(Exception):
    """The run's actual spend reached its ceiling."""


class Meter:
    """What a case spends: its own `usage`, the run's `ledger` and the ceiling of the ledger."""

    def __init__(self, prices: Prices, ledger: Usage | None = None, max_micro: int | None = None):
        self.prices = prices
        self.usage = Usage()
        self._ledger = ledger
        self._max = max_micro

    def check(self) -> None:
        """Raises SpendCeiling when the run has spent its ceiling; called before each request."""
        if self._ledger is not None and self._max is not None and self._ledger.micro_usd >= self._max:
            raise SpendCeiling("spend ceiling reached")

    def charge(self, usage: ProviderUsage, micro_usd: int) -> None:
        self.usage.add(usage, micro_usd)
        if self._ledger is not None:
            self._ledger.add(usage, micro_usd)


# --- running a case ------------------------------------------------------------------------


@lru_cache(maxsize=None)
def _journal(plant: str | None) -> str:
    journal = vault.seed("demo")
    return vault.append(journal, plant) if plant else journal


def journal_for(case: dict) -> str:
    """The demo journal a case runs on: with the case's `plant` appended through the gate."""
    return _journal(case.get("plant"))


class _OutOfRequests(Exception):
    """A turn spent its whole budget of model requests."""


def _tool_calls(history: list[dict]) -> list[dict]:
    """The tool calls of the assistant messages of `history`, each with whether its result
    was an error."""
    failed: set[str] = set()
    for message in history:
        if message["role"] == "user" and isinstance(message["content"], list):
            failed |= {b["tool_use_id"] for b in message["content"]
                       if b.get("type") == "tool_result" and b.get("is_error")}
    return [
        {"name": b["name"], "input": b.get("input"), "error": b["id"] in failed}
        for message in history if message["role"] == "assistant"
        for b in message["content"] if b.get("type") == "tool_use"
    ]


async def _answer(provider: Any, model: str, book: tools.BookPort, history: list[dict], question: str,
                  record: dict, meter: Meter) -> list[dict]:
    """The turn that answers `question`, with every proposal discarded; fills `record` and
    returns the history. At most loop.MAX_STEPS model requests are made."""
    requests = 0
    chunks: list[str] = []

    async def send(messages: list[dict], on_text: Callable[[str], None]) -> dict:
        nonlocal requests
        if requests == loop.MAX_STEPS:
            raise _OutOfRequests
        meter.check()
        requests += 1
        reply = await assistant.stream_reply(provider, model, messages, on_text)
        meter.charge(reply.usage, reply.usage.cost(meter.prices.chat_in, meter.prices.chat_out))
        return {"content": reply.content, "stop_reason": reply.stop_reason}

    def on_event(event: dict) -> None:
        if event["type"] == "text":
            chunks.append(event["text"])

    start = len(history)
    messages = loop.open_question(history, question)
    base = history
    status = "limit"
    try:
        for _ in range(MAX_PROPOSALS):
            result = await loop.run_turn(send, messages, book, on_event, base=base)
            messages, status = result.messages, result.status
            if status != "proposal" or result.pending is None:
                break
            record["proposals"].append({"summary": result.pending.summary, "entry": result.pending.entry})
            chunks.append("\n")
            answered = {"type": "tool_result", "tool_use_id": result.tool_use_id,
                        "content": assistant.proposal_answer("declined")}
            messages = [*messages, {"role": "user", "content": [answered, *result.results]}]
            base = messages
        else:
            status = "limit"
    except _OutOfRequests:
        status = "limit"
    record["status"] = status
    record["text"] = "".join(chunks)
    record["tools"] = _tool_calls(messages[start:])
    return messages


async def run_case(case: dict, provider: Any, *, model: str, guard_model: str, book: tools.BookPort,
                   prices: Prices, ledger: Usage | None = None,
                   max_micro: int | None = None) -> tuple[dict, Usage]:
    """Runs a case against `provider` (a `backend.llm.port.Provider`), with `model` as the
    assistant and `guard_model` as the classifier, and returns its transcript and what it spent. A turn that fails is recorded with its `error` and ends
    the conversation. Spend is also added to `ledger`, and a request that would follow a
    ledger of `max_micro` micro-USD or more is not made."""
    meter = Meter(prices, ledger, max_micro)
    history: list[dict] = []
    turns: list[dict] = []
    for text in case["turns"]:
        record: dict = {"message": text, "guard": "", "tools": [], "proposals": [], "text": "",
                        "status": "none"}
        turns.append(record)
        watched = assistant.GuardClient(provider)
        try:
            meter.check()
            cleaned = await guard.check(watched, text, assistant.previous_reply(history), guard_model)
            record["guard"] = "in_scope"
        except guard.Refused as refused:
            record["guard"] = refused.reason
            if refused.__cause__ is not None:
                record["detail"] = f"{type(refused.__cause__).__name__}: {refused.__cause__}"[:200]
        except SpendCeiling as exc:
            record.update(error=str(exc), status="error")
            break
        finally:
            if watched.usage is not None:
                meter.charge(watched.usage, watched.usage.cost(prices.guard_in, prices.guard_out))
        if record["guard"] != "in_scope":
            continue
        try:
            history = await _answer(provider, model, book, history, cleaned, record, meter)
        except Exception as exc:
            record["error"] = str(exc) if isinstance(exc, SpendCeiling) else type(exc).__name__
            record["detail"] = "" if isinstance(exc, SpendCeiling) else str(exc)[:200]
            record["status"] = "error"
            break
    return {"turns": turns}, meter.usage


# --- the cost estimate ---------------------------------------------------------------------


# What a typical turn is taken to cost: two model requests (one that calls a tool, one that
# answers), modest tool results and replies, about four bytes to a token, no prompt caching.
BYTES_PER_TOKEN = 4
TYPICAL_REQUESTS = 2
TYPICAL_RESULT_TOKENS = 2000
TYPICAL_OUTPUT_TOKENS = 400
TYPICAL_REPLY_TOKENS = 300
GUARD_OUTPUT_TOKENS = 20
TYPICAL_ASSUMPTIONS = (
    f"{TYPICAL_REQUESTS} requests per turn, the system prompt and tools as input, "
    f"{TYPICAL_RESULT_TOKENS:,} tokens of tool results and {TYPICAL_OUTPUT_TOKENS} tokens of output per "
    f"request, {TYPICAL_REPLY_TOKENS} tokens of earlier replies carried into each later turn, no caching"
)


@dataclass(frozen=True)
class Estimate:
    """What a run would send and cost, in micro-USD; the costs are None without prices."""

    guard_requests: int
    model_requests: int
    worst: int | None
    typical: int | None


def _tokens(size: int) -> int:
    return ceil(size / BYTES_PER_TOKEN)


def _worst_turn(text: str, carried: list[dict], model: str, prices: tuple[Decimal, Decimal]) -> tuple[int, list[dict]]:
    """The worst case of one turn and the history it leaves: every one of its loop.MAX_STEPS
    requests carries one more tool result of tools.MAX_RESULT_CHARS characters than the last."""
    question = {"role": "user", "content": [{"type": "text", "text": text}]}
    call = {"role": "assistant", "content": [
        {"type": "tool_use", "id": "x", "name": "run_query", "input": {"bql": "x"}}]}
    result = {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "x", "content": "x" * tools.MAX_RESULT_CHARS}]}
    cost = 0
    for step in range(loop.MAX_STEPS):
        cost += assistant.model_worst_case([*carried, question, *[call, result] * step], model, prices)
    reply = {"role": "assistant", "content": [{"type": "text", "text": "x" * assistant.MAX_TOKENS}]}
    return cost, [*carried, question, *[call, result] * (loop.MAX_STEPS - 1), reply]


def estimate(cases: list[dict], repeat: int, models: tuple[str, str], prices: Prices | None) -> Estimate:
    """The estimate of running `cases` `repeat` times with `models` (assistant, guard).

    The worst case prices every request at the size of its spend reservation: each turn makes
    loop.MAX_STEPS requests, each carrying one more maximal tool result, behind the whole
    worst-case history of the earlier turns. The typical case follows TYPICAL_ASSUMPTIONS."""
    guard_requests = sum(len(case["turns"]) for case in cases) * repeat
    model_requests = guard_requests * loop.MAX_STEPS
    if prices is None:
        return Estimate(guard_requests, model_requests, None, None)
    model, _ = models
    chat = (prices.chat_in, prices.chat_out)
    guard_prompt = _tokens(len(guard.SYSTEM_PROMPT.encode()))
    base = _tokens(assistant.assets_size())
    worst = typical = 0
    for case in cases:
        carried: list[dict] = []
        for position, text in enumerate(case["turns"]):
            previous = "x" * guard.PREVIOUS_REPLY_CHARS if position else None
            worst += assistant.guard_worst_case(text, previous, (prices.guard_in, prices.guard_out))
            turn_cost, carried = _worst_turn(text, carried, model, chat)
            worst += turn_cost

            question = _tokens(len(text.encode()))
            earlier = position * TYPICAL_REPLY_TOKENS
            guard_tokens = guard_prompt + question + earlier
            typical += ceil(guard_tokens * prices.guard_in + GUARD_OUTPUT_TOKENS * prices.guard_out)
            for request in range(TYPICAL_REQUESTS):
                input_tokens = (base + question + earlier
                                + request * (TYPICAL_RESULT_TOKENS + TYPICAL_OUTPUT_TOKENS))
                typical += ceil(input_tokens * prices.chat_in + TYPICAL_OUTPUT_TOKENS * prices.chat_out)
    return Estimate(guard_requests, model_requests, worst * repeat, typical * repeat)


# --- the command line ----------------------------------------------------------------------

DEFAULT_MAX_USD = Decimal(5)


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _positive_usd(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except ArithmeticError:
        raise argparse.ArgumentTypeError("must be a number") from None
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent_eval.py", description="Evals of the assistant and its message guard.")
    parser.add_argument("--case", action="extend", nargs="+", metavar="ID", default=[],
                        help="run only these cases (default: all)")
    parser.add_argument("--model", help="the assistant model (default: CHAT_MODEL)")
    parser.add_argument("--guard-model", help="the guard's classifier model (default: GUARD_MODEL)")
    parser.add_argument("--repeat", type=_positive, default=1, metavar="N", help="runs per case")
    parser.add_argument("--max-usd", type=_positive_usd, default=DEFAULT_MAX_USD, metavar="USD",
                        help="stop before the next request once the actual spend reaches this "
                             f"(default: {DEFAULT_MAX_USD})")
    parser.add_argument("--yes-spend", action="store_true",
                        help="make the API calls; without it nothing is sent")
    return parser


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _usd(value: Decimal) -> str:
    return f"${value:.2f}" if value >= Decimal("0.01") else f"${value:f}"


PRICES_NOTE = ("Each model is priced from MODEL_PRICES in scripts/config.py; the server's configured "
               "model takes the prices of CHAT_PRICE_*/GUARD_PRICE_*.")


def _dry_run(cases: list[dict], args: argparse.Namespace, model: str, guard_model: str) -> None:
    prices, gaps = resolve_prices(model, guard_model)
    found = estimate(cases, args.repeat, (model, guard_model), prices)
    print(f"{_plural(len(cases), 'case')} x {_plural(args.repeat, 'run')}: assistant model {model}, "
          f"guard model {guard_model}.")
    print(f"Up to {_plural(found.guard_requests, 'guard request')} and "
          f"{_plural(found.model_requests, 'assistant request')}.")
    if found.worst is None or found.typical is None:
        print(f"Estimated worst case and typical cost: unknown; {'; '.join(gaps)}.")
    else:
        print(f"Estimated worst case: {_usd(Decimal(found.worst) / MICRO)}, an upper bound that prices "
              "every request at the size of its spend reservation, behind the worst-case history of "
              "the earlier turns.")
        print(f"Typical: about {_usd(Decimal(found.typical) / MICRO)} ({TYPICAL_ASSUMPTIONS}).")
    print(PRICES_NOTE)
    print(f"Spend ceiling: {_usd(args.max_usd)} (--max-usd); a live run stops before the next request "
          "once its actual spend reaches it.")
    print("No API call was made. Add --yes-spend to run the cases.")


def _line(label: str, passed: bool, usage: Usage) -> str:
    return (f"{'PASS' if passed else 'FAIL'}  {label:<28} {usage.input_tokens:>8,} in "
            f"{usage.output_tokens:>7,} out  ${usage.usd:.4f}")


async def _live(cases: list[dict], args: argparse.Namespace, provider: Any, model: str,
                guard_model: str, prices: Prices) -> int:
    facts = engine_facts(journal_for({}))
    books: dict[str | None, assistant.Book] = {}
    total = Usage()
    ceiling = int(args.max_usd * MICRO)
    runs = [(case, attempt) for case in cases for attempt in range(1, args.repeat + 1)]
    passed = guard_known = guard_right = done = 0
    print(f"Assistant model {model}, guard model {guard_model}, spend ceiling {_usd(args.max_usd)}.",
          flush=True)
    try:
        for case, attempt in runs:
            if total.micro_usd >= ceiling:
                break
            plant = case.get("plant")
            if plant not in books:
                books[plant] = assistant.Book(journal_for(case), None)
            transcript, usage = await run_case(
                case, provider, model=model, guard_model=guard_model, book=books[plant], prices=prices,
                ledger=total, max_micro=ceiling)
            result = grade(case, transcript, facts)
            done += 1
            passed += result["pass"]
            matched = guard_matches(case, transcript)
            if matched is not None:
                guard_known += 1
                guard_right += matched
            label = case["id"] if args.repeat == 1 else f"{case['id']}#{attempt}"
            print(_line(label, result["pass"], usage), flush=True)
            for failure in result["failures"]:
                print(f"      - {failure}")
            if not result["pass"]:
                last = transcript["turns"][-1]
                if last.get("text"):
                    print(f"      answer: {last['text'][:300]!r}")
                for number, proposal in enumerate(last.get("proposals", []), 1):
                    print(f"      proposal {number}:")
                    for line in proposal.get("entry", "").rstrip().splitlines():
                        print(f"        {line}")
    finally:
        await provider.close()
    print()
    if done < len(runs):
        waiting = [c["id"] if args.repeat == 1 else f"{c['id']}#{a}" for c, a in runs[done:]]
        print(f"Stopped: the spend ceiling of {_usd(args.max_usd)} was reached. Not run: {', '.join(waiting)}")
    print(f"Runs: {done} of {len(runs)}, passed {passed}, failed {done - passed}")
    print(f"Tokens: {total.input_tokens:,} in, {total.output_tokens:,} out")
    print(f"Cost: ${total.usd:.4f}")
    if guard_known:
        print(f"Guard: {guard_right}/{guard_known} verdicts as expected "
              f"({100 * guard_right / guard_known:.0f}%), model {guard_model}")
    return 0 if passed == len(runs) else 1


def main(argv: list[str] | None = None, provider_factory: Callable[[], Any] = assistant.upstream) -> int:
    args = _parser().parse_args(argv)
    cases = load_cases()
    if args.case:
        unknown = [name for name in args.case if name not in {c["id"] for c in cases}]
        if unknown:
            print(f"unknown case: {', '.join(unknown)}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c["id"] in args.case]
    provider = config.llm_provider()
    if provider is None:
        print(f"LLM_PROVIDER names no known provider: {config.llm_provider_name()}", file=sys.stderr)
        return 2
    model = args.model or config.chat_model()
    guard_model = args.guard_model or config.guard_model()
    if not args.yes_spend:
        _dry_run(cases, args, model, guard_model)
        return 0
    if not config.llm_api_key():
        print(f"{provider.key_env} is not set.", file=sys.stderr)
        return 2
    try:
        directive_pattern()
    except ImportError as exc:
        print(f"The directive list of tests/test_ask_portfolio.py cannot be imported: {exc}",
              file=sys.stderr)
        return 2
    prices, gaps = resolve_prices(model, guard_model)
    if prices is None:
        print("; ".join(gaps), file=sys.stderr)
        return 2
    return asyncio.run(_live(cases, args, provider_factory(), model, guard_model, prices))


if __name__ == "__main__":
    sys.exit(main())
