# Blue Ledger

Beancount-backed multi-currency investment tracker with a web dashboard and an LLM
agent. The plan of record is `docs/ROADMAP.md`: work through its phases in order, check each
phase's acceptance criteria before moving on, and stop only at the checkpoints it lists.

## Working mode

- Work autonomously inside a phase. Pick the conventional option when a detail is not covered
  by the roadmap and note it in the phase's commit message.
- Stop and ask only at a roadmap checkpoint, or when a choice would change a locked decision.
- At the end of each phase, report what was built and how each acceptance criterion was
  verified.

## Privacy

This repository is public. It must never contain real financial data, names of real people,
the brokers the owner uses, or anything from the owner's private repository other than
generalized code.

- `scripts/privacy_guard.py` and the pre-commit hook enforce the git-ignored
  `.privacy-denylist`. Run the guard before every commit.
- Data enters only through env vars; defaults point to `demo/`.

## Conventions

- Run Python through `uv run`.
- Everything in English: code, comments, UI, docs, commit messages.
- Comments document the code as it is and the reason for each rule. They do not narrate how
  the code got there, what it replaced, or which alternative was discarded; history belongs in
  commits.
- Funding model: instrument buys and sells settle against `Equity:Funding:<Broker>`; cash
  moves through `Assets:Broker:<Broker>:Cash:<CCY>` only for FX, funds and dividends.
- Sells use `{}` FIFO lot selection with an amount-less `Income:Capital-Gains` posting, so
  beancount computes the realized gain.
- Every append to a journal goes through a validation gate: `scripts/record.py` for journal
  files, `scripts/vault.py` (`check_draft`, `append`) for stored books, with a
  compare-and-set on the book version.
- Stored data stays under the service's trust controls
  (`docs/superpowers/specs/2026-12-05-server-assistant-and-trust-design.md`):
  - User data is encrypted at rest per value (`backend/store.py`), and the API reaches the
    database only as `bl_api` inside a per-user transaction under forced row-level security
    (`backend/db.py`). A new table gets RLS, a policy and `bl_api` grants in its migration.
  - Nothing reaches Anthropic for a person whose assistant is off or whose consent is
    outdated. A new kind of data sent to the model gets a consent category and a new
    `CONSENT_VERSION` (`backend/agent/categories.py`).
  - Only `backend/llm/anthropic_api.py` imports the provider's SDK; everything else uses the
    port (`backend/llm/port.py`). A change of provider follows `docs/architecture.md` and needs
    a new consent text, `CONSENT_PROVIDER` and `CONSENT_VERSION`.
  - The assistant only proposes; entries are written from the Record route, and the card
    is built by the engine (`vault.describe`), never from the model's words.
  - Every limit (guard, quotas, spend cap, missing configuration) fails closed.
  - Activity descriptions name categories, never values. Export and deletion cover every
    new kind of stored data.
