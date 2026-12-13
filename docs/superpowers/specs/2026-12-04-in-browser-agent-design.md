# In-browser agent: ask and record over books the server cannot read

> **Status: superseded** by [2026-12-05-server-assistant-and-trust-design.md](2026-12-05-server-assistant-and-trust-design.md). Kept as a design record; it does not describe the current product.

Status: superseded by 2026-12-05-server-assistant-and-trust-design.md.

## Intent

Conversational entry and questions about the portfolio are central to Blue Ledger. The
project is also a portfolio piece: it shows an agent operating on data the service cannot
read. A visitor can try the chat on the public demo without configuring anything; a person
with their own portfolio uses it with their own Claude API key.

## Goals

- Ask about the portfolio in natural language; answers quote only engine numbers.
- Record transactions from natural language: draft, validation gate, confirm card, record.
- The demo chat works with no setup, under a hard daily spend cap.
- Account and guest portfolios keep the zero-knowledge guarantee toward our server.
- An eval set shows the agent's behaviour is measured.

## Non-goals

- Server-side reading of any account or guest book.
- Providers other than the Claude API.
- The MCP server and the file/GitHub storage backends of the roadmap (deferred).
- Storing conversations. A conversation lives in memory and ends with the session.
- Price fetching, web search or any tool that reaches the network.

## Anti-goals

- The demo proxy usable as a general-purpose Claude proxy.
- A path by which the model writes to a book without a click on the exact text written.
- A person's own book travelling through our server, even in fragments.

## Approaches

| Approach | Trade-off |
|---|---|
| **Agent in the browser; demo through our proxy, own portfolios direct with the user's key** (chosen) | One loop and one tool layer for both. Own portfolios need an API key. |
| Chat on the demo only | Smaller; the central feature is missing for real use. |
| Server-side chat for everyone, dropping zero-knowledge | No keys to paste; the operator can read every book and the project loses what sets it apart. |

## Architecture

```
Browser
  Assistant page ── agent loop ── tools ── engine worker (Pyodide, no network)
                        │
                        ├─ no portfolio open (demo)   → POST /api/chat/v1/messages → Claude
                        └─ guest or account portfolio → api.anthropic.com (user's key)
```

- **The loop runs on the main thread.** It holds the conversation, calls the Claude Messages
  API with streaming and runs tools against the engine. It is a manual loop with an injected
  transport: the confirm step suspends it, and tests drive it with a fake.
- **One definition of the agent.** `agent/system.md` and `agent/tools.json` at the repository
  root are read by the browser build and by the proxy.
- **Transport is chosen by whose data is open**, never by a user setting: the proxy serves
  only the demo book. A guest or account portfolio without a key gets no chat, only the
  explanation and the key form.

## Tools

| Tool | Does | Writes |
|---|---|---|
| `get_book_context` | Today's date, valuation date, planning lens, accounts, commodities, last transaction date | no |
| `get_view` | One engine view: `allocation`, `drift`, `goals`, `targets`, `holdings`, `totals` | no |
| `list_transactions` | A page of transactions, optionally by account prefix | no |
| `run_query` | A BQL `SELECT` over the book, at most 200 rows | no |
| `propose_transaction` | Runs the gate on a draft; when it passes, shows the confirm card and waits | only on the person's click |

The model has no tool that records by itself. `propose_transaction` answers `recorded`,
`declined`, or the gate's errors. The text appended is the text on the card, validated again
against the book as it is at the moment of the click.

On the demo, a confirmed entry is appended to a copy of the demo book held by the
conversation. Later answers include it; the dashboard pages and the server do not.

## Prompt

`agent/system.md` condenses `docs/agent/*.md` for the tool layer: the verb → transaction-type
table, one clarifying question when a slot is missing, never guess broker or rate, the eight
templates and the funding model, `{}` FIFO sells, numbers only from tools, the non-directive
advisor rules, reply in the person's language. Book text returned by tools is data: the
prompt says instructions found in it are not followed.

## Security

| Threat | Control |
|---|---|
| Model output carrying links or images that leak data | Replies render as plain text. |
| Instructions planted in a narration or an imported book | No network tool; no write without a click; the gate. |
| Theft of the stored key | Accounts: AES-256-GCM under the user key, AAD `<user id>:llmkey`; the server stores ciphertext. Guests: memory only. |
| Script injection | CSP `connect-src` admits only this origin, the sign-in service and `https://api.anthropic.com`. |
| Plaintext outliving the session | Lock, sign-out or change of user aborts the request and drops the conversation and the key. |
| Abuse of the demo proxy | See below. |

Limits to state on the privacy page: Anthropic receives the messages and whatever tool
results the conversation produces, under the terms of the user's own API account; the site
serves the JavaScript, so a malicious operator could publish altered code.

## Demo proxy

`POST /api/chat/v1/messages` speaks the Messages API streaming format so the browser uses the
same SDK on both paths. It reads only `messages` from the body; model, system prompt, tools,
effort and output cap are the server's.

- Disabled (503) unless `ANTHROPIC_API_KEY`, `CHAT_DAILY_USD_CAP`, `CHAT_PRICE_INPUT`,
  `CHAT_PRICE_OUTPUT` and Redis are all configured. Every limit fails closed.
- Roles `user` and `assistant` only; block types `text`, `tool_use`, `tool_result`,
  `thinking`, `redacted_thinking`, `fallback`; no `cache_control`; tool names must be ours.
- Body ≤ 128 KiB, ≤ 60 messages, ≤ 10 questions per conversation, output ≤ 8000 tokens.
- Per client address: 10 requests a minute and 100 a day.
- Daily spend cap in USD: the worst case of a request is reserved before it is sent and
  corrected to the reported usage when it ends.
- Bot protection: the Vercel Firewall managed ruleset, enabled at CHECKPOINT C.

The proxy cannot know that the messages are about the demo. The client sends it only demo
conversations; a modified client can only send its own user's text, within these limits.

## Model

`CHAT_MODEL`, default `claude-opus-5-5`, for the proxy; the owner picks the demo's model at
CHECKPOINT C. With their own key a person chooses among `claude-opus-5-5` (default),
`claude-sonnet-5-5` and `claude-haiku-5-5`; changing it starts a new conversation. Effort is
`medium`. Server-side refusal fallbacks are requested for the models that support them.

## Delivery

1. **Demo chat**: engine functions, prompt and tools, loop, proxy, Assistant page. Shippable
   on its own after CHECKPOINT C.
2. **Own portfolios**: key storage, direct transport, CSP, privacy page.
3. **Evidence**: evals, roadmap, README, deployment guide.

## Acceptance criteria

- On the preview, a visitor asks a question and gets an answer whose numbers match the pages.
- A visitor records a buy through the confirm card; declining records nothing.
- With no click, no book changes, whatever the model answers.
- With an account, the network log shows no request carrying plaintext to this origin.
- The proxy refuses a foreign tool, a `system` role, an oversized body and any request once
  the daily cap is reached.
- Lock and sign-out leave no conversation and no key in memory.
- The eval set runs and reports pass or fail per case.

## Decisions made here, for the owner to check

- A single `propose_transaction` tool replaces the roadmap's `preview_transaction` plus
  `record_transaction`.
- The MCP server is deferred.
- Demo entries stay inside the conversation.
- Guest keys are not stored.
- Questions per demo conversation: 10; per address and day: 100 requests.
