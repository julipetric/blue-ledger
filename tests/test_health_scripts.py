"""The four-lens report and the ledger health gate pass on the demo and fail on a broken one."""

from __future__ import annotations

from scripts import check, four_lens


def test_four_lens_passes_on_the_demo(capsys):
    assert four_lens.main() == 0
    out = capsys.readouterr().out
    assert "ALL ASSERTIONS PASSED" in out
    assert "0 errors" in out


def test_check_passes_on_the_demo(capsys):
    assert check.main() == 0
    out = capsys.readouterr().out
    assert "RESULT: PASS" in out
    assert "[FAIL]" not in out


def test_check_covers_every_documented_row(capsys):
    check.main()
    out = capsys.readouterr().out
    for row in ("LOAD", "COST BASIS", "TOTAL VALUE", "PLUG", "INVENTORY", "TRAJECTORY", "P/L", "FRESHNESS"):
        assert f"[PASS] {row}" in out


def test_four_lens_reports_a_ledger_that_does_not_load(monkeypatch, tmp_path, capsys):
    broken = tmp_path / "broken.beancount"
    broken.write_text('2024-01-01 * "x"\n  Assets:Nope  1 USD\n  Equity:Nope\n', encoding="utf-8")
    monkeypatch.setenv("LEDGER_FILE", str(broken))
    assert four_lens.main() == 1
    assert "ERROR" in capsys.readouterr().out


def test_check_fails_on_a_ledger_that_does_not_load(monkeypatch, tmp_path, capsys):
    broken = tmp_path / "broken.beancount"
    broken.write_text('2024-01-01 * "x"\n  Assets:Nope  1 USD\n  Equity:Nope\n', encoding="utf-8")
    monkeypatch.setenv("LEDGER_FILE", str(broken))
    assert check.main() == 1
    assert "ledger does not load" in capsys.readouterr().out


def test_check_fails_when_prices_are_stale(monkeypatch, capsys):
    monkeypatch.setenv("VALUATION_DATE", "2026-12-20")
    assert check.main() == 1
    assert "[FAIL] FRESHNESS" in capsys.readouterr().out
