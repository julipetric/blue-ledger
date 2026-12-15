# Model provider port

## Intent

The assistant and its guard reach a language model through one small interface, so that moving
to another provider means writing one adapter and changing configuration and consent text. The
routes, the conversation loop, the guard's rules, the quotas and the spend cap stay as they are.

Goals

- One module imports the provider's SDK; a test enforces it.
- Requests to the current provider are the same, byte for byte, and cost the same.
- The trust controls hold for any provider: consent names the recipient, spend is reserved
  before each request, every missing or unknown setting fails closed.

Non-goals

- A second adapter, switching providers per request or per user, failover between providers.
- Rewriting stored conversations or changing the database.

## Coupling to the provider

| Concern | Where it belongs |
|---|---|
| Client, request parameters, streaming, structured output | adapter |
| Refusal fallbacks and the models that take them | adapter |
| Cache and fallback price factors, usage records | adapter, reported as billable tokens |
| Upstream exceptions and whether a failed request was billed | adapter, reported as `ProviderError` |
| Prompt, tools, limits, effort, guard schema and verdicts | application |
| Conversation history | application, in the port's message format |
| Recipient's name in the activity record, consent text | configuration and consent module |

## Approaches

1. **An own port with one adapter (chosen).** The application needs two calls and two cost
   ceilings. The adapter keeps what matters about each provider: signed thinking blocks,
   refusal fallbacks, prompt caching, per-attempt billing.
2. **A multi-provider library (LiteLLM and similar).** Many providers at once, at the price of a
   large dependency inside the one component that handles personal financial data, and of a
   common format that hides the usage detail the spend cap settles on.
3. **An OpenAI-compatible endpoint or a gateway.** One wire format, but the gateway is another
   recipient of personal data, which the consent text would have to name, and the features of
   approach 1 are only partly available through it.

## Design

### `backend/llm/port.py`: the interface, no SDK

- `Usage(input_tokens, output_tokens, billable_input, billable_output)`. The first two count
  what was read and written. The billable pair is in units of one token at the model's list
  price, so cache and fallback factors are already applied and
  `usage.cost(price_in, price_out)` is the same arithmetic for every provider.
- `Completion(text, stop_reason, usage)`: a short structured answer. `text` is None unless the
  reply holds exactly one text block.
- `Reply(content, stop_reason, usage)`: one assistant message of the conversation.
- `ProviderError(reason, billable)` with reason `busy`, `overloaded`, `failed` or
  `invalid_request`. `billable` is False only when the request certainly generated nothing; the
  reservation is then given back. Any other exception keeps the reservation.
- `Provider`, a protocol: `complete`, `stream_reply`, `completion_ceiling`, `reply_ceiling`,
  `close`. The ceilings return the `Usage` of the worst case for a request of a given size.
  Creating a provider opens no connection and needs no key, so ceilings can be computed alone.

### Message format

A message is `{"role": "user" | "assistant", "content": [blocks]}`. Three block types belong to
the port: `text`, `tool_use` (`id`, `name`, `input`) and `tool_result` (`tool_use_id`, `content`,
`is_error`). Any other block is opaque: it belongs to the adapter that produced it, is stored and
sent back untouched, and nothing else reads it. An adapter leaves out opaque blocks of other
providers. Stop reasons are `end_turn`, `tool_use`, `max_tokens`, `refusal` and `pause_turn`.
Tool definitions are `name`, `description`, `input_schema` and `strict`, as in `agent/tools.json`.
Stored conversations already have this shape, so no migration is needed.

### `backend/llm/anthropic_api.py`: the adapter

Holds the SDK client (created on the first request), the request parameters, the fallback rules,
the price factors, the usage translation and the mapping of exceptions.

### `backend/llm/__init__.py`: the registry

`provider()` returns the adapter named by `LLM_PROVIDER`. Adapters are imported on use, so a
deployment loads only the SDK it runs on.

### Configuration

`scripts/config.py` holds `LLM_PROVIDERS`: per provider its display name, the variable of its key
and its default assistant and guard models. `LLM_PROVIDER` (default `anthropic`) selects one and
`GUARD_MODEL` joins `CHAT_MODEL`. The default guard prices belong to the default guard model; any
other guard model needs both prices set. Existing deployments need no change.

### Consent

`categories.CONSENT_PROVIDER` is the provider the consent text names. The assistant is available
only when the configured provider is that one: an environment variable alone cannot send data to
a company nobody agreed to. The activity record takes the recipient's name from the configuration.

## Changing provider

1. Write `backend/llm/<name>.py` and register it in `backend/llm/__init__.py` and
   `config.LLM_PROVIDERS`; add its SDK to `pyproject.toml` and `api/requirements.txt`.
2. Rewrite the texts that name the recipient (`assistant.consent.*` and `privacy.*` in both
   locales), then set `CONSENT_PROVIDER` and raise `CONSENT_VERSION`. Everyone is asked again.
3. Run `scripts/agent_eval.py` against the new models: the prompt and the guard are tuned per model.
4. Set the key, `CHAT_MODEL`, `GUARD_MODEL` and the four prices, then `LLM_PROVIDER`.

## Verification

- The existing suite passes with its fakes at the SDK level, behind the adapter: same requests,
  same spend, same errors.
- The assistant completes a turn, a tool call and a proposal on a provider that is not Anthropic.
- A test walks the imports of `backend/`, `scripts/` and `api/`: only the adapter imports the SDK.
- In production, an anonymous sandbox asks a question and gets an answer.
