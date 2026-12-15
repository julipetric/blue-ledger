# Model Provider Port Implementation Plan

**Goal:** Isolate the language model provider behind one interface, with no change in behaviour.

**Spec:** `docs/superpowers/specs/2026-12-15-model-provider-port-design.md`.

## Global constraints

- Product code is written by Sonnet or Haiku subagents only.
- Everything in English. Comments state the current rule and its reason: no history, no
  rejected alternatives.
- `uv run` for Python; `uv run python scripts/privacy_guard.py` before every commit.
- Requests to the current provider keep exactly the same parameters. The suite proves it: its
  assertions on request parameters, spend and public errors are not weakened.
- No new dependency, no migration, no new required environment variable.

## Task 1: port, adapter and registry

- [ ] `backend/llm/port.py`: `Usage` (with `cost`, rounded up to a whole micro-USD), `Completion`,
  `Reply`, `ProviderError`, `Provider`.
- [ ] `backend/llm/anthropic_api.py`: `AnthropicProvider(client=None)`. Moves here from
  `backend/assistant.py`: `_request_kwargs`, `_fell_back`, the streaming request, `reply_dict`,
  `reply_cost`, the cache and fallback factors, `FALLBACK_BETA`, `FALLBACK_MODELS`, the attempts of
  the worst case; and from `backend/guard.py`: the structured request.
- [ ] `backend/llm/__init__.py`: `provider()`; an unknown name raises `ValueError`.
- [ ] `tests/test_llm.py`: usage arithmetic, error mapping, ceilings, registry, import boundary.

## Task 2: configuration

- [ ] `scripts/config.py`: `LLM_PROVIDERS`, `llm_provider()`, `llm_api_key()`, `guard_model()`;
  `chat_model()` takes its default from the provider. Default guard prices apply only to the
  default guard model.
- [ ] `backend/agent/categories.py`: `CONSENT_PROVIDER`. `chat_limits.enabled()` requires a known
  provider, equal to it, with its key.

## Task 3: callers

- [ ] `backend/guard.py`: `classify(provider, text, previous_reply, model=None)`; no SDK types.
- [ ] `backend/assistant.py`: `upstream()` returns the provider; spend, release and public errors
  work on the port's types; the activity record names the configured provider.
- [ ] `scripts/agent_eval.py`: same path as the server; the guard model is an argument.
- [ ] Existing tests wrap their SDK fakes in `AnthropicProvider`. A neutral fake provider runs a
  turn with a tool call and a proposal through the routes.

## Task 4: documentation and release

- [ ] `docs/architecture.md`, `docs/deploy.md`, `docs/security.md`, `CLAUDE.md`.
- [ ] Full suite, privacy guard, review, PR, CI, merge, production smoke test.
