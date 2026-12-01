"""
Time-window math for the Utilisation Report.

Contracts (team-mandated, Data engineering):
- Month boundaries are IST (UTC+05:30, fixed offset, no DST). The window is
  HALF-OPEN: [01 <month> 00:00 IST, 01 <next month> 00:00 IST) — converted to
  UTC for every API call. Calendar-month arithmetic (never +30 days).
- Chunks: [start + k*7d, min(start + (k+1)*7d, end)) — non-overlapping,
  half-open, their union exactly equals the window.
- All bucket timestamps must be grain-aligned to the WINDOW START phase:
  (ts - window_start) % grain == 0. 7d % 5min == 0, so every chunk shares
  the month-start phase.
- Metrics retention is ~93 days: refuse older months with a clear error.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
CHUNK = timedelta(days=7)
RETENTION_DAYS = 93


class ReportWindowError(ValueError):
    pass


@dataclass(frozen=True)
class MonthWindow:
    month: str                 # "YYYY-MM"
    start_utc: datetime        # inclusive
    end_utc: datetime          # exclusive
    start_ist: datetime
    end_ist: datetime

    @property
    def label(self) -> str:
        """Display range like '01-Oct-2026 to 31-Oct-2026' (IST, inclusive last day)."""
        last_day = self.end_ist - timedelta(days=1)
        return f"{self.start_ist.strftime('%d-%b-%Y')} to {last_day.strftime('%d-%b-%Y')}"


def month_window(month: str, now_utc: datetime = None) -> MonthWindow:
    """'2026-10' -> IST calendar month as a half-open UTC window."""
    try:
        year_s, month_s = month.strip().split("-")
        year, mon = int(year_s), int(month_s)
        if not (1 <= mon <= 12 and 2000 <= year <= 2100):
            raise ValueError
    except (ValueError, AttributeError):
        raise ReportWindowError(f"month must be 'YYYY-MM', got {month!r}")

    start_ist = datetime(year, mon, 1, tzinfo=IST)
    end_ist = datetime(year + 1, 1, 1, tzinfo=IST) if mon == 12 else datetime(year, mon + 1, 1, tzinfo=IST)

    start_utc = start_ist.astimezone(timezone.utc)
    end_utc = end_ist.astimezone(timezone.utc)

    now_utc = now_utc or datetime.now(timezone.utc)
    if end_utc > now_utc + timedelta(days=1):
        raise ReportWindowError(f"month {month} has not finished yet")
    if start_utc < now_utc - timedelta(days=RETENTION_DAYS):
        raise ReportWindowError(
            f"month {month} starts more than {RETENTION_DAYS} days ago — Azure Monitor "
            "platform metrics are retained ~93 days, so this report cannot be generated."
        )
    return MonthWindow(month=month, start_utc=start_utc, end_utc=end_utc,
                       start_ist=start_ist, end_ist=end_ist)


def chunks(window: MonthWindow) -> list:
    """Half-open 7-day chunks covering the window exactly, last one partial."""
    out = []
    cursor = window.start_utc
    while cursor < window.end_utc:
        upper = min(cursor + CHUNK, window.end_utc)
        out.append((cursor, upper))
        cursor = upper
    return out


def assert_grain_aligned(ts_utc: datetime, window: MonthWindow, grain_seconds: int = 300):
    """Every returned bucket must sit on the window-start phase."""
    delta = (ts_utc - window.start_utc).total_seconds()
    if delta % grain_seconds != 0:
        raise ReportWindowError(
            f"timestamp {ts_utc.isoformat()} is not aligned to {grain_seconds}s "
            f"from window start {window.start_utc.isoformat()} — aborting run (drift)"
        )


def full_grid(window: MonthWindow, grain_seconds: int = 300) -> list:
    """Every expected bucket timestamp in the window (UTC). ~8,928 for 31d@5min."""
    n = int((window.end_utc - window.start_utc).total_seconds() // grain_seconds)
    return [window.start_utc + timedelta(seconds=i * grain_seconds) for i in range(n)]
