"""Queries leave the process able to write, however many of them it runs."""

from __future__ import annotations

import sys

from scripts import portfolio


def test_queries_do_not_wrap_the_standard_streams(entries, options, cfg):
    streams = sys.stdout, sys.stderr
    for _ in range(3):
        portfolio.compute_lens_totals(entries, options, cfg.ids)
    assert (sys.stdout, sys.stderr) == streams
