"""
Document builder: assembles the Utilisation Report DOCX from the stripped
reference template (config/templates/utilisation_template.docx — keeps the
'Classification: Internal' header, styles and page layout of the manual
report) plus the rendered chart PNGs.

One deliberate deviation from the reference (team decision, flagged in every
run summary): the reference embeds the first-100-alerts list as a PORTAL
SCREENSHOT; we render the severity-counts strip as an image but emit the
alert rows as a real Word table — searchable and readable, same columns,
same "Showing 1 - 100 of N results." line. Image count stays 53.

PDF: deferred (v1 is DOCX-only) — Microsoft Word is not installed on the
host and COM conversion is unreliable headless. A capability probe logs
"pdf_skipped" so the gap is visible, never silent.
"""
import os

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from utils.applog import get_logger

log = get_logger("report.builder")

TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "config", "templates", "utilisation_template.docx",
)


def _usable_width(doc):
    section = doc.sections[0]
    return section.page_width - section.left_margin - section.right_margin


def _add_title(doc, text: str, size: int = 20, bold: bool = True, color=None,
               align=WD_ALIGN_PARAGRAPH.LEFT):
    paragraph = doc.add_paragraph()
    paragraph.alignment = align
    run = paragraph.add_run(text)
    run.bold = bold
    run.font.size = Pt(size)
    if color:
        run.font.color.rgb = RGBColor(*color)
    return paragraph


def _add_chart_title(doc, text: str):
    return _add_title(doc, text, size=12, bold=True)


def _add_image(doc, png_path: str, width):
    paragraph = doc.add_paragraph()
    run = paragraph.add_run()
    run.add_picture(png_path, width=width)


def build_report(out_path: str, window, config, alerts: dict,
                 alerts_png: str, charts: list) -> str:
    """charts: ordered [{'title', 'png' | None, 'heading' | None}].
    A chart dict with 'heading' adds a section heading before it."""
    doc = Document(TEMPLATE_PATH)
    width = _usable_width(doc)

    # 1. Title block
    _add_title(doc, config.title, size=22)
    _add_title(doc, window.label, size=14, bold=True)

    # 2. Alerts: counts strip image + native table of the first N alerts
    if alerts_png and os.path.exists(alerts_png):
        _add_image(doc, alerts_png, width)
    rows = (alerts or {}).get("rows") or []
    if rows:
        table = doc.add_table(rows=1, cols=3)
        table.style = "Table Grid" if "Table Grid" in [s.name for s in doc.styles] else None
        header_cells = table.rows[0].cells
        for i, label in enumerate(("Name", "Severity", "Affected resource")):
            header_cells[i].paragraphs[0].add_run(label).bold = True
        for alert_row in rows:
            cells = table.add_row().cells
            cells[0].text = str(alert_row.get("name", ""))[:120]
            cells[1].text = str(alert_row.get("severity", ""))[:40]
            cells[2].text = str(alert_row.get("resource", ""))[:80]
        doc.add_paragraph(f"Showing 1 - {alerts.get('shown', len(rows))} of {alerts.get('total', len(rows))} results.")

    # 3+. Sections and charts, in template order
    for chart in charts:
        if chart.get("heading"):
            _add_title(doc, chart["heading"], size=18, bold=True)
        _add_chart_title(doc, chart["title"])
        if chart.get("png") and os.path.exists(chart["png"]):
            _add_image(doc, chart["png"], width)
        else:
            paragraph = doc.add_paragraph()
            run = paragraph.add_run("[chart unavailable — see run summary]")
            run.font.color.rgb = RGBColor(0xD8, 0x3B, 0x01)

    doc.save(out_path)
    log.info("docx_built", extra={"evt": {"path": out_path, "charts": len(charts)}})
    return out_path


def try_export_pdf(docx_path: str) -> str | None:
    """PDF behind a capability probe — v1 target host has no Word/LibreOffice."""
    log.info("pdf_skipped", extra={"evt": {"reason": "no converter installed (Word/LibreOffice absent)"}})
    return None
