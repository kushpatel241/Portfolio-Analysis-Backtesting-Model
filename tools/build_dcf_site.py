"""Build the DCF valuation website data from the Excel models and Word summaries.

Usage:
    python tools/build_dcf_site.py

Reads every <Name>_DCF_Model.xlsx (and the optional <Name>_DCF_Summary.docx)
in dcf-models/, and writes one data file per company to docs/data/ plus a copy
of each source file to docs/files/ for download. Re-run it whenever a model
changes; the site (docs/index.html) picks the new numbers up automatically.
"""

import datetime as dt
import html
import json
import re
import shutil
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

try:
    import docx
    from docx.oxml.ns import qn
except ImportError:  # Word summaries are optional
    docx = None

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "dcf-models"
OUT = ROOT / "docs"

# Sheets rendered as full tables. The first group is shown in the main page,
# the second in the "Full model" drawer.
CORE_SHEETS = ["Unlevered FCF", "DCF", "WACC", "Scenarios"]
MODEL_SHEETS = ["Assumptions", "2026 Bridge", "Income Statement", "Balance Sheet",
                "Cash Flow", "Operating Build", "Debt & Equity", "Ratios"]

SECTION_FILL = "00DDEBF7"   # light-blue section title rows
HEADER_FILL = "001F3864"    # navy column-header rows
OUTPUT_FILL = "00E2EFDA"    # green key-output cells


# --------------------------------------------------------------------------
# Number formatting (mirrors the Excel formats used in the models)
# --------------------------------------------------------------------------
def fmt_number(v, f):
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return f"{v:%b} {v.day}, {v.year}"
    if not isinstance(v, (int, float)):
        return "" if v is None else str(v)
    f = f or "General"
    if f.startswith('"OK"'):
        return "OK" if abs(v) < 1e-6 else "ERROR"
    first = f.split(";")[0]
    if abs(v) < 1e-9 and '"–"' in f:
        return "–"
    neg = v < 0
    a = abs(v)
    m = re.search(r"0\.(0+)", first)
    dec = len(m.group(1)) if m else 0
    if "%" in first:
        s = f"{a * 100:,.{dec}f}%"
    elif ',"B"' in first:
        s = f"{a / 1000:,.{dec}f}B"
    else:
        s = f"{a:,.{dec}f}" if "#,##" in first else f"{a:.{dec}f}"
    if first.startswith("$") or first.startswith('"$') or "$" in first.split("0")[0]:
        s = "$" + s
    suffix = re.findall(r'"([^"]*)"', first)
    for t in suffix:
        if t not in ("–", "B") and not t.startswith("$"):
            s += t
    if f == "General":
        s = f"{a:,.4g}" if a < 1000 else f"{a:,.0f}"
    if f == "0" and 1900 < a < 2200:
        s = str(int(a))
    if neg:
        s = f"({s})" if "(" in f else "-" + s
    return s


def raw(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()[:10]
    if isinstance(v, float):
        return round(v, 6)
    return v


def cell_rgb(color):
    try:
        return color.rgb if isinstance(color.rgb, str) else None
    except Exception:
        return None


# --------------------------------------------------------------------------
# Workbook helpers
# --------------------------------------------------------------------------
class Book:
    def __init__(self, path):
        self.v = openpyxl.load_workbook(path, data_only=True)

    def sheet(self, name):
        return self.v[name] if name in self.v.sheetnames else None

    def find(self, sheet, label, start=1, exact=False):
        """Row number of the first column-B label that starts with `label`."""
        ws = self.v[sheet]
        for r in range(start, ws.max_row + 1):
            t = ws.cell(r, 2).value
            if isinstance(t, str) and (t.strip() == label if exact else t.strip().startswith(label)):
                return r
        raise KeyError(f"{sheet}: '{label}' not found")

    def val(self, sheet, label, col="D", **kw):
        ws = self.v[sheet]
        return ws[f"{col}{self.find(sheet, label, **kw)}"].value

    def cell(self, sheet, ref):
        c = self.v[sheet][ref]
        return {"v": raw(c.value), "f": fmt_number(c.value, c.number_format)}


def sheet_blocks(ws):
    """Split a sheet into titled sections of formatted rows."""
    title = ws["B1"].value
    subtitle = ws["B2"].value
    max_col = ws.max_column
    sections, cur = [], None
    for r in range(3, ws.max_row + 1):
        b = ws.cell(r, 2)
        values = [ws.cell(r, c) for c in range(3, max_col + 1)]
        has_any = b.value is not None or any(c.value is not None for c in values)
        if not has_any:
            continue
        fill = cell_rgb(b.fill.fgColor)
        if fill == SECTION_FILL and not any(c.value is not None for c in values[1:]):
            cur = {"title": str(b.value), "rows": []}
            sections.append(cur)
            continue
        if cur is None:
            cur = {"title": "", "rows": []}
            sections.append(cur)
        row = {"label": "" if b.value is None else fmt_number(b.value, b.number_format),
               "cells": []}
        if fill == HEADER_FILL:
            row["head"] = 1
        if b.font.b:
            row["bold"] = 1
        if b.alignment.indent:
            row["indent"] = int(b.alignment.indent)
        note = None
        for c in values:
            v = c.value
            if isinstance(v, str) and len(v) > 48 and not row.get("head"):
                note = v if note is None else note + " " + v
                row["cells"].append("")
                continue
            s = fmt_number(v, c.number_format)
            if cell_rgb(c.fill.fgColor) == OUTPUT_FILL and s:
                s = "★" + s
            row["cells"].append(s)
        if note:
            row["note"] = note
        texts = [c for c in row["cells"] if c]
        if not row["label"] and texts and all(t.startswith(("Historical", "Projected")) for t in texts):
            continue  # "Historical | Projected" banner above the year header
        cur["rows"].append(row)

    # give sections without their own column headers the sheet's year header,
    # and drop sections that hold only header rows
    year_head = None
    kept = []
    for sec in sections:
        heads = [r for r in sec["rows"] if r.get("head")]
        if heads:
            cand = [r for r in heads if sum(1 for c in r["cells"] if re.match(r"^(Q\d )?20\d\d[AE]", c)) >= 3]
            if cand:
                year_head = cand[-1]
        elif year_head is not None and any(sum(1 for c in r["cells"] if c) >= 3 for r in sec["rows"]):
            sec["rows"].insert(0, dict(year_head))
        numeric = any(re.search(r"\d", c) and not re.match(r"^(Q\d )?20\d\d[AE]", c)
                      for r in sec["rows"] for c in r["cells"])
        if not sec["title"] and not numeric:
            continue
        kept.append(sec)
    sections = kept

    # drop columns that are empty within a section
    for sec in sections:
        n = max((len(r["cells"]) for r in sec["rows"]), default=0)
        keep = [i for i in range(n) if any(i < len(r["cells"]) and r["cells"][i] for r in sec["rows"])]
        for r in sec["rows"]:
            r["cells"] = [r["cells"][i] if i < len(r["cells"]) else "" for i in keep]
    return {"title": title, "subtitle": subtitle, "sections": sections}


def grid_after(book, sheet, title_row):
    """Read a sensitivity grid whose title is at title_row."""
    ws = book.v[sheet]
    hr = title_row + 1
    cols = []
    c = 4
    while ws.cell(hr, c).value is not None and isinstance(ws.cell(hr, c).value, (int, float)):
        cols.append(c)
        c += 1
    head = [fmt_number(ws.cell(hr, c).value, ws.cell(hr, c).number_format) for c in cols]
    rows = []
    r = hr + 1
    while isinstance(ws.cell(r, 3).value, (int, float)):
        rc = ws.cell(r, 3)
        rows.append({
            "h": fmt_number(rc.value, rc.number_format),
            "v": [raw(ws.cell(r, c).value) for c in cols],
            "f": [fmt_number(ws.cell(r, c).value, ws.cell(r, c).number_format) for c in cols],
        })
        r += 1
    return {
        "title": re.sub(r"^Table \d+ — ", "", ws.cell(title_row, 2).value),
        "axes": ws.cell(hr, 2).value,
        "cols": head,
        "rows": rows,
    }


# --------------------------------------------------------------------------
# Company extraction
# --------------------------------------------------------------------------
def extract(xlsx, summary):
    b = Book(xlsx)
    cover = b.v["Cover"]
    dash = b.v["Dashboard"]
    name_line = cover["B2"].value                     # "AltaGas Ltd. (TSX: ALA)"
    m = re.match(r"(.+?) \((\w+): (\w+)\)", name_line)
    name, exchange, ticker = m.groups()

    meta = {}
    for r in range(5, 10):
        k, v = cover.cell(r, 2).value, cover.cell(r, 3).value
        if k:
            meta[k] = v
    conventions = [cover.cell(r, 2).value.lstrip("• ").strip()
                   for r in range(b.find("Cover", "Key modelling conventions") + 1, cover.max_row + 1)
                   if isinstance(cover.cell(r, 2).value, str) and cover.cell(r, 2).value.startswith("•")]
    disclaimer = cover.cell(cover.max_row, 2).value

    currency = "US$" if "US dollars" in meta.get("Currency & units", "") else "C$"

    # Headline numbers
    price = dash["B5"].value
    dcf = "DCF"
    vrow = b.find(dcf, "Implied value per share")
    urow = b.find(dcf, "Implied upside")
    head = {
        "price": price,
        "range": dash["B6"].value.replace("52-week range: ", ""),
        "pgm": b.v[dcf][f"D{vrow}"].value,
        "emm": b.v[dcf][f"E{vrow}"].value,
        "pgmUp": b.v[dcf][f"D{urow}"].value,
        "emmUp": b.v[dcf][f"E{urow}"].value,
        "pw": dash["H5"].value,
        "pwUp": dash["H5"].value / price - 1,
        "wacc": b.val("WACC", "Weighted average cost of capital"),
        "g": b.val(dcf, "Terminal growth rate"),
        "ronic": b.val(dcf, "RONIC in perpetuity"),
        "exit": b.val(dcf, "Exit"),
        "exitLabel": b.v[dcf][f"B{b.find(dcf, 'Exit')}"].value,
        "tvShare": b.val(dcf, "Terminal value as % of enterprise value"),
        "impliedG": b.val(dcf, "Market-implied perpetuity growth"),
        "impliedExit": b.val(dcf, "Market-implied exit multiple"),
        "ev": b.val(dcf, "Enterprise value", start=b.find(dcf, "Enterprise value to equity") + 1),
        "valuationDate": b.val("WACC", "Valuation date").date().isoformat(),
        "coe": b.val("WACC", "Cost of equity ="),
        "beta": b.val("WACC", "Equity beta used"),
        "rf": b.val("WACC", "Risk-free rate"),
        "erp": b.val("WACC", "Equity risk premium"),
    }

    # Key financials (Dashboard)
    kr = b.find("Dashboard", "Key financials")
    hdr = kr + 1
    years, c = [], 4
    while dash.cell(hdr, c).value:
        years.append(dash.cell(hdr, c).value)
        c += 1
    fin = []
    r = hdr + 1
    while dash.cell(r, 2).value:
        lab = dash.cell(r, 2).value
        cells = [dash.cell(r, 4 + i) for i in range(len(years))]
        fin.append({"label": lab, "bold": 1 if dash.cell(r, 2).font.b else 0,
                    "v": [raw(x.value) for x in cells],
                    "f": [fmt_number(x.value, x.number_format) for x in cells]})
        r += 1

    # Scenario summary (Dashboard)
    sr = b.find("Dashboard", "Scenario summary") + 2
    scen = []
    while dash.cell(sr, 2).value:
        scen.append({"name": dash.cell(sr, 2).value, "p": dash.cell(sr, 4).value,
                     "value": dash.cell(sr, 5).value, "up": dash.cell(sr, 6).value})
        sr += 1

    # Integrity checks
    cr = b.find("Dashboard", "Model integrity checks") + 1
    checks = []
    while cr <= dash.max_row and dash.cell(cr, 2).value:
        checks.append({"label": dash.cell(cr, 2).value, "ok": abs(dash.cell(cr, 4).value or 0) < 1e-6})
        cr += 1

    # EV -> equity bridge (perpetuity growth column)
    ws = b.v[dcf]
    br0 = b.find(dcf, "Enterprise value to equity value bridge")
    bridge = []
    r = br0 + 1
    while not str(ws.cell(r, 2).value or "").startswith("Implied value per share"):
        lab = str(ws.cell(r, 2).value or "")
        v = ws.cell(r, 4).value
        if isinstance(v, (int, float)) and (lab.startswith(("Plus", "Less", "PV of", "Enterprise value",
                                                            "Equity value"))):
            bridge.append({"label": lab, "v": v})
        r += 1

    # PV of discrete cash flows
    pvr = b.find(dcf, "Present value of unlevered FCF")
    yr_row = b.find(dcf, "Discounted unlevered free cash flows") + 1
    pv = []
    for c in range(5, ws.max_column + 1):
        y = ws.cell(yr_row, c).value
        if y:
            pv.append({"year": str(y), "ufcf": ws.cell(yr_row + 1, c).value, "pv": ws.cell(pvr, c).value})

    # Sensitivity
    sens_ws = b.v["Sensitivity"]
    grids = []
    for r in range(1, sens_ws.max_row + 1):
        t = sens_ws.cell(r, 2).value
        if isinstance(t, str) and t.startswith("Table") and "Upside / (downside)" not in t:
            grids.append(grid_after(b, "Sensitivity", r))
    ff_row = b.find("Sensitivity", "Methodology")
    football = []
    r = ff_row + 1
    while sens_ws.cell(r, 2).value:
        football.append({"label": sens_ws.cell(r, 8).value or sens_ws.cell(r, 2).value,
                         "detail": sens_ws.cell(r, 2).value,
                         "lo": sens_ws.cell(r, 4).value, "hi": sens_ws.cell(r, 5).value,
                         "mid": sens_ws.cell(r, 7).value})
        r += 1

    # Sources
    src_ws = b.v["Sources"]
    sources, group = [], None
    for r in range(5, src_ws.max_row + 1):
        n, t = src_ws.cell(r, 2).value, src_ws.cell(r, 3).value
        if n and not t:
            group = {"group": n, "items": []}
            sources.append(group)
        elif n and t and group is not None:
            group["items"].append({
                "n": n, "title": t, "by": src_ws.cell(r, 4).value, "date": src_ws.cell(r, 5).value,
                "use": src_ws.cell(r, 6).value, "url": src_ws.cell(r, 7).value})

    data = {
        "name": name, "exchange": exchange, "ticker": ticker, "currency": currency,
        "meta": meta, "conventions": conventions, "disclaimer": disclaimer,
        "head": head, "years": years, "fin": fin, "scenarios": scen, "checks": checks,
        "bridge": bridge, "pv": pv, "grids": grids, "football": football, "sources": sources,
        "sheets": {s: sheet_blocks(b.v[s]) for s in CORE_SHEETS + MODEL_SHEETS if s in b.v.sheetnames},
        "files": {"model": xlsx.name},
    }
    if summary is not None and docx is not None:
        data["summary"] = read_summary(summary)
        data["files"]["summary"] = summary.name
    return data


# --------------------------------------------------------------------------
# Word summary
# --------------------------------------------------------------------------
def run_html(p):
    """Paragraph text as HTML: bold kept, superscript tie-out references dropped."""
    out = []
    for r in p.runs:
        if r.font.superscript or not r.text:
            continue
        t = html.escape(r.text)
        out.append(f"<strong>{t}</strong>" if r.bold and t.strip() else t)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def read_summary(path):
    d = docx.Document(path)
    paras = list(d.paragraphs)
    subtitle = paras[1].text.split("\t")[-1] if len(paras) > 1 else ""
    sections, cur = [], None
    for el in d.element.body.iterchildren():
        if el.tag == qn("w:p"):
            p = docx.text.paragraph.Paragraph(el, d)
            text = p.text.strip()
            if not text:
                continue
            plain = re.sub(r"\d+$", "", text)
            if text.startswith("Appendix"):
                break
            if plain.isupper() and len(plain) > 6:
                cur = {"title": plain.title().replace("Dcf", "DCF").replace("(C$ Millions, Except Per-Share Data)", "")
                       .replace("(Base Case)", "(base case)").strip(), "items": []}
                sections.append(cur)
                continue
            if cur is None:
                continue
            kind = "li" if p.style.name.startswith("List") else "p"
            cur["items"].append({"t": kind, "h": run_html(p)})
        elif el.tag == qn("w:tbl") and cur is not None:
            t = docx.table.Table(el, d)
            rows = [[" ".join(run_html(p) for p in c.paragraphs).strip() for c in r.cells] for r in t.rows]
            if len(rows) > 1:
                # drop the "Model" link column of the financial summary
                if rows[0] and re.sub("<[^>]+>", "", rows[0][-1]).strip() == "Model":
                    rows = [r[:-1] for r in rows]
                cur["items"].append({"t": "table", "rows": rows})
    keep = {"Valuation Conclusion", "Business Overview", "Investment Considerations",
            "Key Forecast And Valuation Assumptions (base case)", "Key Risks", "Methodology Notes"}
    return {"subtitle": subtitle, "sections": [s for s in sections if s["title"] in keep and s["items"]]}


# --------------------------------------------------------------------------
def main():
    OUT.joinpath("data").mkdir(parents=True, exist_ok=True)
    OUT.joinpath("files").mkdir(parents=True, exist_ok=True)
    index = []
    for xlsx in sorted(SRC.glob("*_DCF_Model.xlsx")):
        key = xlsx.name.split("_")[0].lower()
        summary = xlsx.with_name(xlsx.name.replace("_Model.xlsx", "_Summary.docx"))
        data = extract(xlsx, summary if summary.exists() else None)
        data["id"] = key
        shutil.copy(xlsx, OUT / "files" / xlsx.name)
        if summary.exists():
            shutil.copy(summary, OUT / "files" / summary.name)
        js = "window.DCF=window.DCF||{};window.DCF[%s]=%s;\n" % (
            json.dumps(key), json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str))
        (OUT / "data" / f"{key}.js").write_text(js, encoding="utf-8")
        index.append(key)
        print(f"{key}: {len(js) / 1024:.0f} KB, value/share {data['head']['pgm']:.2f} vs price {data['head']['price']}")
    (OUT / "data" / "index.js").write_text("window.DCF_IDS=%s;\n" % json.dumps(index), encoding="utf-8")

    # keep the <script> tags in index.html in step with the companies found
    page = OUT / "index.html"
    tags = "\n".join(f'<script src="data/{k}.js"></script>' for k in index)
    text = re.sub(r"(<!-- data:start -->\n).*?(\n<!-- data:end -->)", lambda m: m.group(1) + tags + m.group(2),
                  page.read_text(encoding="utf-8"), flags=re.S)
    page.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
