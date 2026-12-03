"""Fail when a tracked file contains a term from the privacy denylist.

The denylist is a git-ignored text file with one term per line; blank lines and lines
starting with ``#`` are skipped. A term matches case-insensitively and only as a whole word
or phrase: the characters on either side of a match must not be letters or digits, so a
short name does not fire inside a longer English word. Underscores, hyphens and dots count as
separators, so a term embedded in an identifier such as ``term_user`` still fires. Whitespace
inside a phrase matches any run of whitespace. Diacritics are ignored on both sides, so an
accented term also catches its unaccented spelling.

File paths are scanned as well as file contents.

When the denylist file is absent the guard prints a warning and exits 0, so CI and
contributors without the owner's list are not blocked.

Usage:
    uv run python scripts/privacy_guard.py [--denylist PATH] [--root PATH] [--include-untracked]
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DENYLIST = ".privacy-denylist"


@dataclass(frozen=True)
class Hit:
    path: str
    line: int  # 0 means the hit is in the path itself
    term: str


def fold(text: str) -> str:
    """Lowercase and strip diacritics, keeping one output character per input character."""
    out = []
    for ch in text:
        base = unicodedata.normalize("NFKD", ch)
        stripped = "".join(c for c in base if not unicodedata.combining(c))
        out.append(stripped[:1] if stripped else ch)
    return "".join(out).casefold()


def load_terms(path: Path) -> list[str]:
    terms = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        term = raw.strip()
        if term and not term.startswith("#"):
            terms.append(term)
    return terms


def compile_term(term: str) -> re.Pattern[str]:
    parts = [re.escape(p) for p in fold(term).split()]
    body = r"\s+".join(parts)
    # A boundary is any character that is not a letter or digit (underscore included).
    return re.compile(rf"(?<![^\W_]){body}(?![^\W_])")


def list_files(root: Path, include_untracked: bool) -> list[str]:
    cmd = ["git", "-C", str(root), "ls-files", "-z", "--cached"]
    if include_untracked:
        cmd += ["--others", "--exclude-standard"]
    result = subprocess.run(cmd, capture_output=True, check=True)
    names = [n for n in result.stdout.decode("utf-8").split("\0") if n]
    return sorted(set(names))


def read_text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return None
    if b"\0" in data[:8192]:
        return None  # binary
    return data.decode("utf-8", errors="replace")


def scan(root: Path, terms: list[str], include_untracked: bool = False) -> list[Hit]:
    patterns = [(t, compile_term(t)) for t in terms]
    hits: list[Hit] = []
    for name in list_files(root, include_untracked):
        folded_name = fold(name)
        for term, pat in patterns:
            if pat.search(folded_name):
                hits.append(Hit(name, 0, term))
        text = read_text(root / name)
        if text is None:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            folded = fold(line)
            for term, pat in patterns:
                if pat.search(folded):
                    hits.append(Hit(name, lineno, term))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=None, help="repository root (default: git toplevel)")
    parser.add_argument("--denylist", type=Path, default=None, help=f"denylist file (default: <root>/{DEFAULT_DENYLIST})")
    parser.add_argument("--include-untracked", action="store_true", help="also scan untracked, non-ignored files")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    root = args.root
    if root is None:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True)
        root = Path(top.stdout.strip())
    denylist = args.denylist or root / DEFAULT_DENYLIST

    if not denylist.is_file():
        print(f"privacy-guard: WARNING: {denylist} not found; skipping scan.", file=sys.stderr)
        return 0

    terms = load_terms(denylist)
    hits = scan(root, terms, include_untracked=args.include_untracked)
    if not hits:
        print(f"privacy-guard: OK ({len(terms)} terms, no hits)")
        return 0

    for hit in hits:
        where = f"{hit.path} (path)" if hit.line == 0 else f"{hit.path}:{hit.line}"
        print(f"privacy-guard: {where}: denylisted term {hit.term!r}", file=sys.stderr)
    print(f"privacy-guard: FAIL ({len(hits)} hits)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
