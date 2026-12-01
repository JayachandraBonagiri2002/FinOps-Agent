"""Utilisation Report: time windows, config validation, aggregation/gap
contracts, collector with mocked Azure, renderer determinism, golden DOCX
structure, API lifecycle. All offline (QA checklist, red-first)."""
import gzip
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from services.reporting import collector
from services.reporting.config import ConfigError, load_config
from services.reporting.timewin import (
    IST, ReportWindowError, assert_grain_aligned, chunks, full_grid, month_window,
)

FIXED_NOW = datetime(2026, 11, 13, tzinfo=timezone.utc)


# ------------------------------------------------------------ time windows

def test_month_window_ist_to_utc_half_open():
    w = month_window("2026-10", now_utc=FIXED_NOW)
    assert w.start_utc == datetime(2026, 9, 30, 18, 30, tzinfo=timezone.utc)
    assert w.end_utc == datetime(2026, 10, 31, 18, 30, tzinfo=timezone.utc)
    assert w.label == "01-Oct-2026 to 31-Oct-2026"


def test_month_window_december_rollover_and_errors():
    w = month_window("2025-12", now_utc=datetime(2026, 1, 15, tzinfo=timezone.utc))
    assert w.end_ist.year == 2026 and w.end_ist.month == 1
    with pytest.raises(ReportWindowError):
        month_window("2026-13", now_utc=FIXED_NOW)
    with pytest.raises(ReportWindowError):
        month_window("not-a-month", now_utc=FIXED_NOW)
    with pytest.raises(ReportWindowError):   # future month
        month_window("2027-01", now_utc=FIXED_NOW)
    with pytest.raises(ReportWindowError) as e:  # outside ~93-day retention
        month_window("2026-06", now_utc=FIXED_NOW)
    assert "93" in str(e.value)


def test_chunks_cover_window_exactly_non_overlapping():
    w = month_window("2026-10", now_utc=FIXED_NOW)
    cs = chunks(w)
    assert len(cs) == 5
    assert cs[0][0] == w.start_utc and cs[-1][1] == w.end_utc
    for (s1, e1), (s2, _e2) in zip(cs, cs[1:]):
        assert e1 == s2                      # contiguous
        assert e1 - s1 == timedelta(days=7)  # full chunks are 7d
    assert cs[-1][1] - cs[-1][0] == timedelta(days=3)  # 31 days = 4*7 + 3


def test_grain_alignment_assert():
    w = month_window("2026-10", now_utc=FIXED_NOW)
    assert_grain_aligned(w.start_utc + timedelta(minutes=5), w)   # aligned OK
    with pytest.raises(ReportWindowError):
        assert_grain_aligned(w.start_utc + timedelta(minutes=3), w)


def test_full_grid_size():
    w = month_window("2026-10", now_utc=FIXED_NOW)
    assert len(full_grid(w, 300)) == 31 * 24 * 12  # 8,928


# ---------------------------------------------------------------- config

def test_config_loads_and_counts():
    cfg = load_config()
    assert len(cfg.tiers) == 4 and len(cfg.storage_accounts) == 4
    assert cfg.vm_aggregation("cpu") == "Maximum"
    assert cfg.vm_aggregation("memory") == "Minimum"
    assert cfg.vm_metric("memory") == "Available Memory Bytes"
    assert "Disk" in cfg.vm_metric("disk_app")


def test_config_rejects_forbidden_aggregations(tmp_path):
    import yaml
    base = yaml.safe_load(open(load_config.__defaults__[0] or
                               os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                            "config", "utilisation_report.yaml"), encoding="utf-8"))
    base["vm_metric_aggregations"] = {"cpu": "Average"}
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(base), encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        load_config(str(bad))
    assert "cpu" in str(e.value) and "Maximum" in str(e.value)

    base2 = yaml.safe_load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                             "config", "utilisation_report.yaml"), encoding="utf-8"))
    base2["granularity_minutes"] = 15
    bad2 = tmp_path / "bad2.yaml"
    bad2.write_text(yaml.safe_dump(base2), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(str(bad2))


def test_config_missing_title_fails_with_key_path(tmp_path):
    import yaml
    base = yaml.safe_load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                            "config", "utilisation_report.yaml"), encoding="utf-8"))
    del base["titles"]["PROD.windchill.cpu"]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(base), encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        load_config(str(bad))
    assert "PROD.windchill.cpu" in str(e.value)


# -------------------------------------------------- aggregation & gaps

def test_legend_aggregate_skips_nulls():
    assert collector.legend_aggregate([None, 5.0, None, 99.02], "Maximum") == 99.02
    assert collector.legend_aggregate([None, 4.0, 8.4, None], "Minimum") == 4.0
    assert collector.legend_aggregate([None, None], "Minimum") is None   # never 0
    assert collector.legend_aggregate([1, 2, None], "Total") == 3


def test_densify_preserves_gaps_no_zero_fill():
    grid = [datetime(2026, 10, 1, 0, m, tzinfo=timezone.utc) for m in (0, 5, 10, 15)]
    values = collector.densify({grid[0]: 1.0, grid[2]: 3.0}, grid)
    assert values == [1.0, None, 3.0, None]
    assert collector.series_is_empty([None, None]) is True
    assert collector.series_is_all_zero([0, None, 0]) is True
    assert collector.series_is_all_zero([None, None]) is False


def test_merge_chunks_later_fetch_wins():
    ts = datetime(2026, 10, 7, 18, 30, tzinfo=timezone.utc)
    merged = collector.merge_chunks([{ts: 1.0}, {ts: 2.0}])
    assert merged[ts] == 2.0


def test_byte_formatting_portal_style():
    assert collector.fmt_bytes_binary(0) == "0B"
    assert collector.fmt_bytes_binary(8.4 * 1024**3) == "8.4GiB"
    assert collector.fmt_bytes_binary(22.4 * 1024**4) == "22.4TiB"
    assert collector.fmt_bytes_binary(None) == "no data"
    assert collector.fmt_percent(99.02) == "99.02%"
