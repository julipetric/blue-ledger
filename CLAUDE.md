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
  files, `scripts/vault.py` (`check_draft`, `append`) for browser books. Whole-book writes
  (backup import, guest upload) store a book the engine loads behind the same parse-level
  directive guard before computing anything from it.
- Signed-in books are zero-knowledge: plaintext, passwords and keys never reach the server.
  Any feature that would need them server-side is out of scope for accounts.
