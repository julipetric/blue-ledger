"""The lens report and the ledger health gate pass on the demo and fail on a broken one."""

from __future__ import annotations

import pytest

from scripts import check, lens_check
from tests import argentina


@pytest.mark.parametrize("gate, verdict", [(lens_check, "ALL ASSERTIONS PASSED"), (check, "RESULT: PASS")])
def test_passes_on_the_demo(gate, verdict, capsys):
    assert gate.main() == 0
    out = capsys.readouterr().out
    assert verdict in out and "[FAIL]" not in out


@pytest.mark.parametrize("gate, verdict", [(lens_check, "ALL ASSERTIONS PASSED"), (check, "RESULT: PASS")])
def test_passes_on_the_argentine_fixture(gate, verdict, tmp_path, monkeypatch, capsys):
    for key, value in argentina.build(tmp_path).items():
        monkeypatch.setenv(key, value)
    status = gate.main()
    out = capsys.readouterr().out
    assert status == 0 and verdict in out, out


def test_check_covers_every_documented_row(capsys):
    check.main()
    out = capsys.readouterr().out
    for row in ("LOAD", "COST BASIS", "TOTAL VALUE", "PLUG", "INVENTORY", "TRAJECTORY", "P/L", "FRESHNESS"):
        assert f"[PASS] {row}" in out


@pytest.mark.parametrize("gate, message", [(lens_check, "ERROR"), (check, "ledger does not load")])
def test_reports_a_ledger_that_does_not_load(gate, message, monkeypatch, tmp_path, capsys):
    broken = tmp_path / "broken.beancount"
    broken.write_text('2024-01-01 * "x"\n  Assets:Nope  1 USD\n  Equity:Nope\n', encoding="utf-8")
    monkeypatch.setenv("LEDGER_FILE", str(broken))
    assert gate.main() == 1
    assert message in capsys.readouterr().out


def test_check_fails_when_prices_are_stale(monkeypatch, capsys):
    monkeypatch.setenv("VALUATION_DATE", "2026-12-20")
    assert check.main() == 1
    assert "[FAIL] FRESHNESS" in capsys.readouterr().out
