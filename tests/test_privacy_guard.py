"""The privacy guard flags denylisted terms in tracked files and passes on a clean tree."""

import subprocess
from pathlib import Path

import pytest

from scripts import privacy_guard as guard


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    (tmp_path / "README.md").write_text("A clean file about bonds and funds.\n", encoding="utf-8")
    git(tmp_path, "add", "README.md")
    return tmp_path


@pytest.fixture
def denylist(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("deny") / "denylist"
    path.write_text("# comment\nZorblax\nAcme Capital\nKestrel:Fund\npingüino\n\n", encoding="utf-8")
    return path


def run(repo: Path, denylist: Path, *extra: str) -> int:
    return guard.main(["--root", str(repo), "--denylist", str(denylist), *extra])


def test_clean_tree_passes(repo, denylist):
    assert run(repo, denylist) == 0


def test_planted_term_in_tracked_file_fails(repo, denylist):
    (repo / "notes.txt").write_text("line one\nposition at zorblax\n", encoding="utf-8")
    git(repo, "add", "notes.txt")
    assert run(repo, denylist) == 1
    hits = guard.scan(repo, guard.load_terms(denylist))
    assert [(h.path, h.line, h.term) for h in hits] == [("notes.txt", 2, "Zorblax")]


def test_untracked_files_are_ignored_unless_requested(repo, denylist):
    (repo / "scratch.txt").write_text("Zorblax\n", encoding="utf-8")
    assert run(repo, denylist) == 0
    assert run(repo, denylist, "--include-untracked") == 1


def test_term_in_path_fails(repo, denylist):
    (repo / "zorblax.md").write_text("nothing here\n", encoding="utf-8")
    git(repo, "add", "zorblax.md")
    hits = guard.scan(repo, guard.load_terms(denylist))
    assert [(h.path, h.line) for h in hits] == [("zorblax.md", 0)]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Zorblaxian empire", False),  # inside a longer word
        ("prezorblax", False),
        ("ZORBLAX", True),
        ("zorblax_user = 1", True),  # identifiers still fire
        ("acme   capital", True),  # any whitespace run inside a phrase
        ("acme", False),  # partial phrase
        ("Assets:Kestrel:Fund:Cash", True),
        ("pinguino colony", True),  # diacritics ignored
        ("PINGÜINO", True),
    ],
)
def test_whole_word_matching(text, expected, denylist):
    terms = guard.load_terms(denylist)
    found = any(guard.compile_term(t).search(guard.fold(text)) for t in terms)
    assert found is expected


def test_missing_denylist_warns_and_passes(repo, tmp_path, capsys):
    (repo / "notes.txt").write_text("Zorblax\n", encoding="utf-8")
    git(repo, "add", "notes.txt")
    assert guard.main(["--root", str(repo), "--denylist", str(tmp_path / "absent")]) == 0
    assert "WARNING" in capsys.readouterr().err
