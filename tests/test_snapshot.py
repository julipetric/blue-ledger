"""The snapshot log: date handling, idempotent writes and refresh of pipeline records."""

from __future__ import annotations

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts import config, portfolio, snapshot


@pytest.fixture
def pinned_today(monkeypatch):
    monkeypatch.setattr(snapshot, "market_today", lambda cfg=None: config.DEMO_END)


def record_line(**fields) -> str:
    return json.dumps({"date": "2024-01-05", "totals": {"USD": 1.0}, "source": "pipeline", **fields})


# ─── Dates and lookups ───────────────────────────────────────────────────────


def test_market_today_is_an_iso_date_in_the_configured_timezone(cfg):
    today = snapshot.market_today(cfg)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", today)
    assert today == datetime.now(tz=ZoneInfo(cfg.timezone)).date().isoformat()


def test_snapshot_exists_ignores_unparseable_lines(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text(f'garbage {{\n\n{record_line(date="2024-01-05")}\n', encoding="utf-8")
    assert snapshot.snapshot_exists("2024-02-01", log) is False


def test_snapshot_exists_ignores_valid_json_that_is_not_a_record(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text(chr(10).join(["[1, 2]", record_line(date="2024-01-05"), ""]), encoding="utf-8")
    assert snapshot.snapshot_exists("2024-01-05", log) is True


def test_snapshot_exists_finds_a_logged_date_after_bad_lines(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text(f'garbage {{\n\n{record_line(date="2024-01-05")}\n', encoding="utf-8")
    assert snapshot.snapshot_exists("2024-01-05", log) is True


def test_snapshot_exists_without_a_log(tmp_path):
    assert snapshot.snapshot_exists("2024-01-05", tmp_path / "absent.jsonl") is False


# ─── write_snapshot ──────────────────────────────────────────────────────────


def test_write_snapshot_appends_the_record_of_its_date(tmp_path, pinned_today, entries, options, cfg):
    log = tmp_path / "sub" / "log.jsonl"
    assert snapshot.write_snapshot("2026-11-27", log) is True
    (line,) = log.read_text(encoding="utf-8").splitlines()
    assert json.loads(line) == snapshot.make_record(entries, options, cfg, "2026-11-27")


def test_write_snapshot_is_idempotent(tmp_path, pinned_today):
    log = tmp_path / "log.jsonl"
    assert snapshot.write_snapshot("2026-11-27", log) is True
    first = log.read_bytes()
    assert snapshot.write_snapshot("2026-11-27", log) is False
    assert log.read_bytes() == first


def test_write_snapshot_defaults_to_market_today(tmp_path, pinned_today):
    log = tmp_path / "log.jsonl"
    snapshot.write_snapshot(None, log)
    assert json.loads(log.read_text(encoding="utf-8"))["date"] == config.DEMO_END


def test_write_snapshot_rejects_a_future_date(tmp_path, pinned_today):
    log = tmp_path / "log.jsonl"
    with pytest.raises(ValueError, match="future-dated"):
        snapshot.write_snapshot("2026-12-01", log)
    assert not log.exists()


# ─── make_record and the demo log ────────────────────────────────────────────


def test_make_record_totals_every_declared_lens(entries, options, cfg):
    rec = snapshot.make_record(entries, options, cfg, "2025-06-06")
    assert set(rec) == {"date", "totals", "source"}
    assert rec["source"] == "pipeline" and rec["date"] == "2025-06-06"
    assert set(rec["totals"]) == set(cfg.ids)
    assert rec["totals"]["USD"] > rec["totals"]["EUR"] > 0


def test_totals_at_ignores_later_entries(entries, options, cfg):
    early = snapshot.totals_at(entries, options, cfg, "2023-01-13")
    late = snapshot.totals_at(entries, options, cfg, config.DEMO_END)
    assert 0 < early["USD"] < late["USD"]


def test_demo_log_records_equal_make_record(entries, options, cfg):
    records = portfolio.read_snapshot_log()
    assert records and all(r["source"] == "pipeline" for r in records)
    for rec in (records[0], records[len(records) // 2], records[-1]):
        assert snapshot.make_record(entries, options, cfg, rec["date"]) == rec


def test_demo_log_has_one_record_per_price_date_and_ends_on_the_valuation_date():
    records = portfolio.read_snapshot_log()
    dates = [r["date"] for r in records]
    assert len(dates) == len(set(dates))
    assert dates[-1] == config.DEMO_END


# ─── refresh_snapshots ───────────────────────────────────────────────────────


@pytest.fixture
def mixed_log(tmp_path, entries, options, cfg):
    """Log with a stale pipeline record, a correct one, an import record and unparseable lines."""
    good = snapshot.make_record(entries, options, cfg, "2026-11-27")
    lines = [
        record_line(date="2026-11-20"),                                                           # stale
        json.dumps(good, indent=None).replace(", ", ",  "),                                       # correct, odd spacing
        record_line(date="2022-12-30", source="import"),                                          # import: never recomputed
        "{not json",                                                                               # malformed
        "",                                                                                        # blank
        "[1, 2, 3]",                                                                               # JSON but not a record
    ]
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return log, lines, good


def test_refresh_rewrites_only_changed_pipeline_records(mixed_log, entries, options, cfg):
    log, lines, _ = mixed_log
    changes = snapshot.refresh_snapshots(log)

    assert [c["date"] for c in changes] == ["2026-11-20"]
    new_lines = log.read_text(encoding="utf-8").split("\n")
    expected = snapshot.make_record(entries, options, cfg, "2026-11-20")
    assert json.loads(new_lines[0]) == expected
    # Every other line, including unparseable and blank ones, survives byte for byte.
    assert new_lines[1:6] == lines[1:]
    assert new_lines[6] == ""
    assert changes[0]["old"] == {"USD": 1.0} and changes[0]["new"] == expected["totals"]


def test_refresh_is_idempotent_and_leaves_a_clean_file_alone(mixed_log):
    log, _, _ = mixed_log
    snapshot.refresh_snapshots(log)
    settled = log.read_bytes()
    assert snapshot.refresh_snapshots(log) == []
    assert log.read_bytes() == settled


def test_refresh_dry_run_reports_without_writing(mixed_log):
    log, _, _ = mixed_log
    before = log.read_bytes()
    assert len(snapshot.refresh_snapshots(log, dry_run=True)) == 1
    assert log.read_bytes() == before


def test_refresh_since_skips_earlier_records(mixed_log):
    log, _, _ = mixed_log
    before = log.read_bytes()
    assert snapshot.refresh_snapshots(log, since="2026-11-25") == []
    assert log.read_bytes() == before


def test_refresh_without_a_log_is_a_noop(tmp_path):
    assert snapshot.refresh_snapshots(tmp_path / "absent.jsonl") == []


def test_refresh_of_the_demo_log_changes_nothing(tmp_path):
    copy = tmp_path / "log.jsonl"
    copy.write_bytes(config.snapshot_log().read_bytes())
    assert snapshot.refresh_snapshots(copy) == []
    assert copy.read_bytes() == config.snapshot_log().read_bytes()


def test_main_refresh_dry_run(mixed_log, monkeypatch, capsys):
    log, _, _ = mixed_log
    monkeypatch.setenv("SNAPSHOT_LOG", str(log))
    monkeypatch.setenv("VALUATION_DATE", config.DEMO_END)
    before = log.read_bytes()
    assert snapshot.main(["--refresh", "--dry-run"]) == 0
    assert "would change" in capsys.readouterr().out
    assert log.read_bytes() == before
