"""
Chart renderer for the Utilisation Report — Azure Monitor look.

Determinism contract (QA): Agg backend forced before any pyplot import,
object-oriented API only (no pyplot state — the job runs in a thread),
fixed figure size/dpi/font, savefig metadata Date stripped, mathtext
DISABLED (VM names containing '$' must never be parsed as math — security).

Visual contract (sampled from the reference images):
  - canvas 1590x440 CSS px rendered @2x (figsize 15.9x4.4in, dpi 200)
  - palette: #637cef / #e3008c / #2aa0a4 (exact legend-chip samples), then
    portal-like extras for >3 series
  - light solid gridlines, % axes fixed 0-110%, byte axes in binary units
  - x ticks weekly in IST ("Oct 04"), right-bottom "UTC+05:30" label
  - gaps: data drawn solid with real breaks; a dotted connector joins across
    missing buckets (as Azure Monitor draws the reference disk charts)
  - legend row under the plot: color chip + "name | aggregate-value"
"""
import matplotlib
matplotlib.use("Agg")  # MUST precede any other matplotlib import (headless/CI)
matplotlib.rcParams["text.parse_math"] = False
matplotlib.rcParams["font.family"] = "DejaVu Sans"
matplotlib.rcParams["svg.hashsalt"] = "finops"

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.dates import DateFormatter, WeekdayLocator, SU, date2num
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.ticker import FuncFormatter, MultipleLocator

from .collector import fmt_bytes_binary, fmt_percent
from .timewin import IST, full_grid

PALETTE = ["#637cef", "#e3008c", "#2aa0a4", "#e39c51", "#a33ebd",
           "#529ce3", "#d9b300", "#4aa564", "#c0504d", "#8064a2"]
GRID_COLOR = "#eaeaea"
TEXT_COLOR = "#605e5c"
FIG_W, FIG_H, DPI = 15.9, 4.4, 200

SEVERITY_COLORS = {"Critical": "#e81123", "Error": "#d83b01", "Warning": "#ffb900",
                   "Informational": "#0078d4", "Verbose": "#002050"}


def _fmt_axis_value(value, unit: str) -> str:
    if unit == "percent":
        return f"{value:.0f}%"
    return fmt_bytes_binary(value)


def _fmt_legend_value(value, unit: str) -> str:
    if unit == "percent":
        return fmt_percent(value)
    return fmt_bytes_binary(value)


def render_timeseries_chart(path: str, series_list: list, unit: str, window,
                            grain_seconds: int = 300) -> None:
    """series_list: [{'name','values','legend_value'}] on the full grid."""
    grid_utc = full_grid(window, grain_seconds)
    x = date2num([ts.astimezone(IST) for ts in grid_utc])

    fig = Figure(figsize=(FIG_W, FIG_H), dpi=DPI)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0.042, 0.185, 0.948, 0.775])

    y_max_seen = 0.0
    for i, series in enumerate(series_list):
        color = PALETTE[i % len(PALETTE)]
        values = np.array([np.nan if v is None else float(v) for v in series["values"]], dtype=float)
        mask = ~np.isnan(values)
        if mask.any():
            # dotted connector across gaps (under the solid line)
            if mask.sum() >= 2 and (~mask).any():
                ax.plot(x[mask], values[mask], color=color, linewidth=0.6,
                        linestyle=(0, (1.5, 2.5)), alpha=0.65, zorder=2)
            ax.plot(x, values, color=color, linewidth=0.85, zorder=3)
            y_max_seen = max(y_max_seen, float(np.nanmax(values)))

    # Axes styling
    for spine in ("top", "right", "left"):
        ax.spines[spine].set_visible(False)
    ax.spines["bottom"].set_color("#d2d0ce")
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.8, linestyle="-")
    ax.set_axisbelow(True)
    ax.tick_params(colors=TEXT_COLOR, labelsize=8, length=0)

    if unit == "percent":
        ax.set_ylim(0, 110)
        ax.yaxis.set_major_locator(MultipleLocator(10))
    else:
        upper = y_max_seen * 1.15 if y_max_seen > 0 else 1.0
        ax.set_ylim(0, upper)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p: _fmt_axis_value(v, unit)))

    ax.set_xlim(x[0], x[-1])
    ax.xaxis.set_major_locator(WeekdayLocator(byweekday=SU, tz=IST))
    ax.xaxis.set_major_formatter(DateFormatter("%b %d", tz=IST))
    fig.text(0.988, 0.115, "UTC+05:30", ha="right", fontsize=8, color=TEXT_COLOR)

    # Legend row: chip + "name | value"
    cursor_x = 0.042
    y = 0.045
    for i, series in enumerate(series_list[:8]):
        color = PALETTE[i % len(PALETTE)]
        fig.patches.append(Rectangle((cursor_x, y), 0.009, 0.045,
                                     transform=fig.transFigure, facecolor=color, edgecolor="none"))
        label = f"{series['name']} | {_fmt_legend_value(series.get('legend_value'), unit)}"
        fig.text(cursor_x + 0.012, y + 0.008, label, fontsize=8.5, color="#323130")
        cursor_x += 0.014 + max(0.052, len(label) * 0.00495)

    fig.savefig(path, format="png", dpi=DPI, metadata={"Date": None})


def render_alerts_summary(path: str, alerts: dict) -> None:
    """Counts strip replicating the portal header (Total/Critical/.../Verbose)."""
    fig = Figure(figsize=(FIG_W, 1.1), dpi=DPI)
    FigureCanvasAgg(fig)
    entries = [("Total alerts", alerts.get("total", 0), "#5c2d91")]
    entries += [(label, alerts.get("counts", {}).get(label, 0), SEVERITY_COLORS[label])
                for label in ("Critical", "Error", "Warning", "Informational", "Verbose")]
    cursor_x = 0.02
    for label, count, color in entries:
        fig.text(cursor_x, 0.68, label, fontsize=9, color=TEXT_COLOR)
        fig.patches.append(Rectangle((cursor_x, 0.18), 0.004, 0.38,
                                     transform=fig.transFigure, facecolor=color, edgecolor="none"))
        fig.text(cursor_x + 0.010, 0.22, f"{count:,}", fontsize=16, color="#201f1e")
        cursor_x += max(0.105, (len(label) + 2) * 0.0085)
    fig.savefig(path, format="png", dpi=DPI, metadata={"Date": None})


def render_placeholder(path: str, title: str, reason: str) -> None:
    """Clearly marked failure placeholder — a failed chart never aborts the run."""
    fig = Figure(figsize=(FIG_W, FIG_H), dpi=DPI)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.add_patch(Rectangle((0.01, 0.04), 0.98, 0.92, fill=False,
                           edgecolor="#d83b01", linewidth=2, linestyle="--"))
    ax.text(0.5, 0.60, "CHART UNAVAILABLE", ha="center", fontsize=22, color="#d83b01")
    ax.text(0.5, 0.42, str(title)[:120], ha="center", fontsize=11, color="#323130")
    ax.text(0.5, 0.30, str(reason)[:160], ha="center", fontsize=9, color=TEXT_COLOR)
    fig.savefig(path, format="png", dpi=DPI, metadata={"Date": None})
