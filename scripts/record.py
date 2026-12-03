#!/usr/bin/env python3
"""The validation gate: the only code path that appends to a journal.

A draft is validated against the full ledger in-process: a temporary root file includes
the live ledger first (so every open, price and earlier entry is in scope) and then the
draft. Zero loader errors is the only pass. On a pass the draft is appended to the year
journal with an atomic rename; the ledger is then loaded again with the draft in its final
position, and any error there rolls the journal back to its exact previous bytes. A
rejected draft leaves the journal byte-for-byte unchanged.

The draft text is read once; the same string is validated and appended, so the draft
file cannot change between the check and the write.

Library use (the agent tools):
    preview(draft_text)  -> GateResult   validate only
    record(draft_text)   -> GateResult   validate and append

CLI:
    uv run python scripts/record.py [DRAFT_FILE] [--check-only]

    DRAFT_FILE     default: <PENDING_DIR>/draft.beancount
    --check-only   validate without appending

Exit codes: 0 valid (appended unless --check-only), 1 rejected, 2 usage error.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from beancount import loader

from scripts import config


@dataclass
class GateResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    appended_to: str | None = None
    message: str = ""


def format_error(error) -> str:
    source = getattr(error, "source", None)
    if isinstance(source, dict):
        return f"{source.get('filename', '?')}:{source.get('lineno', '?')}: {error.message}"
    return str(error)


def root_directives(ledger: Path) -> list[str]:
    """The `option` and `plugin` lines of the ledger's root file, in order."""
    return [
        line.strip() + "\n"
        for line in ledger.read_text(encoding="utf-8").splitlines()
        if line.startswith(("option ", "plugin "))
    ]


def validate(draft_text: str, ledger_file: Path | None = None) -> list[str]:
    """Return the loader errors of the ledger with `draft_text` appended (empty when valid)."""
    ledger = Path(ledger_file or config.ledger_file()).resolve()
    if not ledger.exists():
        return [f"ledger file not found: {ledger}"]
    with tempfile.TemporaryDirectory(prefix="blue-ledger-gate-") as tmp:
        draft_path = Path(tmp) / "draft.beancount"
        root_path = Path(tmp) / "root.beancount"
        draft_path.write_text(draft_text, encoding="utf-8")
        # beancount reads `option` and `plugin` directives only from the root file, so the
        # temporary root repeats the ledger's own; without them the draft would be booked
        # under default options (STRICT lot matching instead of FIFO, for one).
        # Includes use absolute paths: they resolve relative to the including file.
        root_path.write_text(
            "".join(root_directives(ledger))
            + f'include "{ledger.as_posix()}"\ninclude "{draft_path.as_posix()}"\n',
            encoding="utf-8",
        )
        try:
            _, errors, _ = loader.load_file(str(root_path))
        except Exception as exc:  # a loader crash is a rejection, never a pass
            return [f"loader raised: {exc}"]
    return [format_error(e) for e in errors]


def _atomic_write(path: Path, content: str) -> None:
    """Replace `path` with `content` via a same-directory temp file and os.replace."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


def preview(draft_text: str, ledger_file: Path | None = None) -> GateResult:
    errors = validate(draft_text, ledger_file)
    if errors:
        return GateResult(False, errors, message=f"REJECTED: {len(errors)} error(s)")
    return GateResult(True, message="OK: draft validates against the ledger")


def record(draft_text: str, ledger_file: Path | None = None, year_file: Path | None = None) -> GateResult:
    """Validate `draft_text` and append it to the year journal; roll back on any error."""
    ledger = Path(ledger_file or config.ledger_file())
    year_path = Path(year_file or config.year_file())

    errors = validate(draft_text, ledger)
    if errors:
        return GateResult(False, errors, message=f"REJECTED: {len(errors)} error(s); {year_path} unchanged")
    if not year_path.exists():
        return GateResult(False, [f"year file not found: {year_path}"], message="REJECTED: no year file")

    existing = year_path.read_text(encoding="utf-8")
    new_content = existing
    if new_content and not new_content.endswith("\n"):
        new_content += "\n"
    new_content += "\n" + draft_text
    if not new_content.endswith("\n"):
        new_content += "\n"
    _atomic_write(year_path, new_content)

    # The draft was checked as a trailing include; order-sensitive directives (balance,
    # pad, same-day lot selection) can still fail once it sits inside the year file.
    try:
        _, final_errors, _ = loader.load_file(str(ledger))
        final = [format_error(e) for e in final_errors]
    except Exception as exc:
        final = [f"loader raised: {exc}"]
    if final:
        _atomic_write(year_path, existing)
        return GateResult(
            False, final,
            message=f"REJECTED: draft broke the journal in its final position; {year_path} rolled back",
        )
    return GateResult(True, appended_to=str(year_path), message=f"APPENDED to {year_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a beancount draft and optionally append it.")
    parser.add_argument("draft", nargs="?", default=None, help="draft file (default: <PENDING_DIR>/draft.beancount)")
    parser.add_argument("--check-only", action="store_true", help="validate without appending")
    args = parser.parse_args(argv)

    draft_path = Path(args.draft) if args.draft else config.pending_dir() / "draft.beancount"
    if not draft_path.exists():
        print(f"ERROR: draft file not found: {draft_path}", file=sys.stderr)
        return 2
    if not config.ledger_file().exists():
        print(f"ERROR: ledger file not found: {config.ledger_file()}", file=sys.stderr)
        return 2
    draft_text = draft_path.read_text(encoding="utf-8")

    result = preview(draft_text) if args.check_only else record(draft_text)
    stream = sys.stdout if result.ok else sys.stderr
    print(result.message, file=stream)
    for err in result.errors:
        print(f"  {err}", file=stream)
    if result.ok and not args.check_only:
        draft_path.unlink(missing_ok=True)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
