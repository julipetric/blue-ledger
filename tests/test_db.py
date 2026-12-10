"""Connections of the signed-in API: every connect has a timeout."""

from __future__ import annotations

import psycopg

from backend import db


def test_a_connection_attempt_gives_up_after_ten_seconds(monkeypatch):
    seen = {}

    def connect(conninfo, **kwargs):
        seen.update(conninfo=conninfo, **kwargs)
        raise psycopg.OperationalError("stopped")

    monkeypatch.setattr(psycopg, "connect", connect)
    for url, variable in (("postgresql://u@h/d", "DATABASE_URL"), ("postgresql://u@h/d", "DATABASE_ADMIN_URL")):
        try:
            db._connect(url, variable)
        except psycopg.OperationalError:
            pass
        assert seen["connect_timeout"] == db.CONNECT_TIMEOUT_SECONDS == 10
        assert seen["prepare_threshold"] is None
