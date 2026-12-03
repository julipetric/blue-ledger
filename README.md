# Blue Ledger

A local-first, beancount-backed investment tracker for the Argentine market. Plain-text
double-entry books are the source of truth; holdings are valued through four currency lenses
(ARS nominal, inflation-adjusted ARS, USD MEP, USD CCL); a plan sets allocation targets and
raises drift alerts; a web dashboard shows it all; and an LLM agent records trades from natural
language through a validation gate.

All data in this repository is synthetic (`demo/`). Real books live elsewhere and reach the
engine only through environment variables.

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the plan of record.

## Development

```bash
uv sync                      # install Python dependencies
sh scripts/install_hooks.sh  # install the privacy-guard pre-commit hook
uv run pytest                # run the test suite
```

## License

MIT — see [`LICENSE`](LICENSE).
