"""
Portfolio risk report as a PDF (ReportLab, free).

Charts are PNGs captured from the browser's canvases and sent with the
analysis, so the PDF matches what the user saw without a server-side
plotting library.
"""

from __future__ import annotations

import base64
import io
import os
from datetime import date

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

A4_W, A4_H = A4
MARGIN = 15 * mm
PAGE_W = A4_W - 2 * MARGIN

INK = HexColor("#191919")
INK2 = HexColor("#666666")
ACCENT = HexColor("#1b64be")
GRID = HexColor("#e7e7e7")
BG = HexColor("#f6f7f9")
GOOD = HexColor("#006c10")
BAD = HexColor("#c62828")
WARN_BG = HexColor("#fff8e6")
WARN_BD = HexColor("#f2c14e")

FONT, BOLD, RUPEE = "Helvetica", "Helvetica-Bold", "Rs."


def _register_fonts() -> None:
    global FONT, BOLD, RUPEE
    candidates = [
        ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
        ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ]
    for reg, bold in candidates:
        if os.path.exists(reg):
            try:
                pdfmetrics.registerFont(TTFont("SS", reg))
                pdfmetrics.registerFont(TTFont("SS-B", bold if os.path.exists(bold) else reg))
                FONT, BOLD, RUPEE = "SS", "SS-B", "₹"
                return
            except Exception:
                continue


_register_fonts()


def _esc(v) -> str:
    return str(v if v is not None else "—").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _sty(name, **kw) -> ParagraphStyle:
    base = dict(fontName=FONT, fontSize=9, textColor=INK, leading=13)
    base.update(kw)
    return ParagraphStyle(name, **base)


S_H1 = _sty("h1", fontName=BOLD, fontSize=20, leading=24)
S_SUB = _sty("sub", fontSize=9, textColor=INK2)
S_H2 = _sty("h2", fontName=BOLD, fontSize=12, leading=16, spaceBefore=4)
S_BODY = _sty("body")
S_SMALL = _sty("small", fontSize=7.5, textColor=INK2, leading=10)
S_CELL = _sty("cell", fontSize=8, leading=10.5)
S_CELLB = _sty("cellb", fontName=BOLD, fontSize=8, leading=10.5)
S_BIG = _sty("big", fontName=BOLD, fontSize=15, leading=19)
S_LBL = _sty("lbl", fontSize=7.5, textColor=INK2, leading=10)


def _cur(v) -> str:
    if v is None:
        return "—"
    a, sign = abs(float(v)), "-" if v < 0 else ""
    if a >= 1e7:
        return f"{sign}{RUPEE}{a / 1e7:.2f} Cr"
    if a >= 1e5:
        return f"{sign}{RUPEE}{a / 1e5:.2f} L"
    return f"{sign}{RUPEE}{a:,.0f}"


def _pct(v, sign=False, digits=1) -> str:
    if v is None:
        return "—"
    return f"{'+' if sign and v >= 0 else ''}{v * 100:.{digits}f}%"


def _num(v, digits=2) -> str:
    return "—" if v is None else f"{v:.{digits}f}"


def _chart(b64: str | None, width: float = PAGE_W) -> list:
    if not b64:
        return []
    try:
        from PIL import Image as PILImage
        raw = base64.b64decode(b64.split(",", 1)[1] if "," in b64 else b64)
        w, h = PILImage.open(io.BytesIO(raw)).size
        return [Spacer(1, 4), Image(io.BytesIO(raw), width=width, height=width * h / w), Spacer(1, 6)]
    except Exception:
        return []


def _table(rows: list[list], widths: list[float], header: bool = True) -> Table:
    def cell(c, i):
        if isinstance(c, Paragraph):
            return c
        return Paragraph(_esc(c).replace("\n", "<br/>"), S_CELLB if (header and i == 0) else S_CELL)
    data = [[cell(c, i) for c in row] for i, row in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, GRID),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), BG), ("LINEBELOW", (0, 0), (-1, 0), 0.6, INK2)]
    t.setStyle(TableStyle(style))
    return t


def _section(title: str, subtitle: str = "") -> list:
    out = [Spacer(1, 8), Paragraph(_esc(title), S_H2)]
    if subtitle:
        out.append(Paragraph(_esc(subtitle), S_SMALL))
    out.append(Spacer(1, 4))
    return out


def _chrome(canvas, doc):
    canvas.saveState()
    canvas.setFont(FONT, 7)
    canvas.setFillColor(INK2)
    canvas.drawString(MARGIN, 8 * mm, "Stock Sage · Portfolio risk report · Educational use only — not investment advice")
    canvas.drawRightString(A4_W - MARGIN, 8 * mm, f"Page {doc.page}")
    canvas.setStrokeColor(GRID)
    canvas.line(MARGIN, 11 * mm, A4_W - MARGIN, 11 * mm)
    canvas.restoreState()


def generate(analysis: dict, charts: dict, insights: dict | None = None) -> bytes:
    s, risk, div = analysis["summary"], analysis["risk"], analysis["diversification"]
    health = analysis.get("health", {})
    story: list = []

    # ── Cover ────────────────────────────────────────────────────────────
    story += [Paragraph("Portfolio Risk Report", S_H1),
              Paragraph(f"{date.today().strftime('%d %B %Y')} · {s['holdings']} holdings · age {s['age']} · "
                        f"lookback {analysis.get('lookback', '1y')}", S_SUB), Spacer(1, 10)]
    pnl_col = GOOD if (s.get("pnl") or 0) >= 0 else BAD
    tiles = [
        ("Invested", _cur(s["invested"])), ("Current value", _cur(s["current"])),
        ("Profit / loss", f'<font color="{pnl_col.hexval().replace("0x", "#")}">{_cur(s["pnl"])} ({_pct(s.get("pnl_pct"), True)})</font>'),
        ("Health score", f"{health.get('score', '—')}/100 · {health.get('label', '')}"),
    ]
    t = Table([[Paragraph(l, S_LBL) for l, _ in tiles], [Paragraph(v, S_BIG) for _, v in tiles]],
              colWidths=[PAGE_W / 4] * 4)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BG), ("TOPPADDING", (0, 0), (-1, -1), 6),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
    story.append(t)

    if insights:
        story += _section("AI summary", f"Generated by {insights.get('model', 'AI')} from the numbers in this report")
        story.append(Paragraph(f"<b>{_esc(insights.get('headline'))}</b>", S_BODY))
        story.append(Paragraph(_esc(insights.get("summary")), S_BODY))
        for title, key in (("Key risks", "key_risks"), ("Suggested actions", "actions")):
            if insights.get(key):
                story.append(Spacer(1, 3))
                story.append(Paragraph(f"<b>{title}</b>", S_BODY))
                for item in insights[key]:
                    story.append(Paragraph("• " + _esc(item), S_BODY))

    warnings = analysis.get("warnings") or []
    if warnings:
        story += _section("Warnings")
        rows = [[Paragraph(f"<b>{_esc(w['title'])}</b> — {_esc(w['detail'])}", S_CELL)] for w in warnings]
        wt = Table(rows, colWidths=[PAGE_W])
        wt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), WARN_BG), ("BOX", (0, 0), (-1, -1), 0.5, WARN_BD),
                                ("LINEBELOW", (0, 0), (-1, -2), 0.3, WARN_BD), ("LEFTPADDING", (0, 0), (-1, -1), 6)]))
        story.append(wt)

    # ── Performance & risk ───────────────────────────────────────────────
    story += _section("Performance vs Nifty 50", "Today's holdings held over the lookback period, both indexed to 100")
    story += _chart(charts.get("chart-perf"))
    b = risk.get("benchmark", {})
    mdd = risk.get("max_drawdown", {})
    story.append(KeepTogether(_table([
        ["Metric", "Your portfolio", "Nifty 50", "What it means"],
        ["Annual return", _pct(risk.get("annual_return"), True), _pct(b.get("annual_return"), True), "Growth per year over the period"],
        ["Volatility", _pct(risk.get("volatility")), _pct(b.get("volatility")), "How much returns swing (annualised)"],
        ["Sharpe ratio", _num(risk.get("sharpe")), _num(b.get("sharpe")), f"Return above risk-free ({_pct(risk.get('risk_free_rate'))}) per unit of risk"],
        ["Sortino ratio", _num(risk.get("sortino")), "—", "Like Sharpe but only counts downside swings"],
        ["Beta", _num(risk.get("beta")), "1.00", "Sensitivity to Nifty moves"],
        ["Alpha (Jensen)", _pct(risk.get("alpha"), True), "—", "Return beyond what beta explains"],
        ["Max drawdown", _pct(mdd.get("pct")), _pct(b.get("max_drawdown")), f"Worst fall: {mdd.get('peak', '')} → {mdd.get('trough', '')}"],
        ["VaR 95% (1 day)", f"{_pct(risk.get('var_95'))} ({_cur(risk.get('var_95_value'))})", "—", "Loss exceeded on 1 day in 20"],
        ["CVaR 95% (1 day)", f"{_pct(risk.get('cvar_95'))} ({_cur(risk.get('cvar_95_value'))})", "—", "Average loss on those worst days"],
        ["VaR 99% (1 day)", f"{_pct(risk.get('var_99'))} ({_cur(risk.get('var_99_value'))})", "—", "Loss exceeded on 1 day in 100"],
    ], [PAGE_W * 0.2, PAGE_W * 0.2, PAGE_W * 0.14, PAGE_W * 0.46])))
    story += _chart(charts.get("chart-dd"))

    # ── Holdings ─────────────────────────────────────────────────────────
    story.append(PageBreak())
    story += _section("Holdings", "Weight = share of equity value · Risk share = share of total portfolio risk")
    rows = [["Stock", "Weight", "Value", "P&L", "Volatility", "Beta", "Risk share", "Flags"]]
    for h in analysis["holdings"]:
        rows.append([f"{h.get('label') or h['symbol']}\n{h.get('sector') or ''}", _pct(h["weight"]), _cur(h["value"]),
                     _pct(h.get("pnl_pct"), True), _pct(h.get("volatility"), digits=0), _num(h.get("beta")),
                     _pct(h.get("risk_contribution"), digits=0), "; ".join(h.get("flags") or []) or "—"])
    story.append(_table(rows, [PAGE_W * w for w in (0.17, 0.08, 0.11, 0.09, 0.09, 0.07, 0.09, 0.30)]))

    story += _section("Allocation")
    story += _chart(charts.get("chart-sector"), PAGE_W * 0.9)
    alloc = analysis["allocation"]
    story.append(_table([["Market cap", "Weight"]] + [[c["name"], _pct(c["weight"])] for c in alloc["market_cap"]],
                        [PAGE_W * 0.3, PAGE_W * 0.15]))
    story.append(Spacer(1, 6))
    story.append(_table([["Asset class", "Value", "Weight"]] +
                        [[a["name"], _cur(a["value"]), _pct(a["weight"])] for a in alloc["asset_classes"]],
                        [PAGE_W * 0.3, PAGE_W * 0.2, PAGE_W * 0.15]))
    age = analysis.get("age_fit", {})
    story.append(Spacer(1, 6))
    story.append(Paragraph(f"<b>Age fit ({_esc(age.get('profile'))}):</b> {_esc(age.get('advice'))} "
                           f"Suggested size mix: {_esc(age.get('suggested_cap_mix'))}.", S_BODY))

    story += _section("Diversification")
    story.append(_table([
        ["Measure", "Value", "Guide"],
        ["Effective number of stocks", _num(div.get("effective_n"), 1), "8-15 is well diversified"],
        ["Concentration (HHI)", f"{div.get('hhi')}", "Below 1,500 = unconcentrated; above 2,500 = concentrated"],
        ["Largest holding", _pct(div.get("top_weight")), "Under 15-20% per stock"],
        ["Top 3 holdings", _pct(div.get("top3_weight")), "Under ~50%"],
        ["Average correlation", _num(div.get("avg_correlation")), "Lower = holdings move more independently"],
        ["Diversification ratio", _num(div.get("diversification_ratio")), "Above 1.3 shows a real benefit"],
    ], [PAGE_W * 0.3, PAGE_W * 0.15, PAGE_W * 0.55]))

    # ── Stress & rebalancing ─────────────────────────────────────────────
    story.append(PageBreak())
    st = analysis.get("stress", {})
    story += _section("Crash scenarios", "Hypothetical shocks use each stock's beta; historical rows replay real crashes")
    rows = [["Scenario", "Market", "Your portfolio", "Value change"]]
    for x in st.get("hypothetical", []) + st.get("historical", []):
        name = x["name"] + (f"\n{x['period']}" if x.get("period") else "")
        if x.get("estimated"):
            name += f"\n(estimated for {', '.join(x['estimated'])})"
        rows.append([name, _pct(x.get("market_move")), _pct(x.get("portfolio_move")), _cur(x.get("value_change"))])
    story.append(_table(rows, [PAGE_W * 0.46, PAGE_W * 0.16, PAGE_W * 0.18, PAGE_W * 0.2]))

    reb = analysis.get("rebalance", {})
    story += _section("Rebalancing suggestion",
                      f"Caps: {_pct(reb.get('max_stock_pct'), digits=0)} per stock, "
                      f"{_pct(reb.get('max_sector_pct'), digits=0) if reb.get('max_sector_pct') else 'n/a'} per sector · "
                      f"turnover {_pct(reb.get('turnover_pct'))}")
    rows = [["Stock", "Action", "Now", "Target", "Trade", "Shares", "Why"]]
    for tr in reb.get("trades", []):
        rows.append([tr["symbol"], tr["action"], _pct(tr["current_weight"]), _pct(tr["target_weight"]),
                     _cur(tr["trade_value"]), str(tr["shares"]), tr["reason"]])
    story.append(_table(rows, [PAGE_W * w for w in (0.13, 0.08, 0.08, 0.08, 0.12, 0.08, 0.43)]))
    for n in reb.get("notes", []):
        story.append(Paragraph("Note: " + _esc(n), S_SMALL))

    story += [Spacer(1, 14), Paragraph(
        "This report is generated automatically for education and information. It is not investment advice. "
        "Past performance does not guarantee future results. Consult a SEBI-registered investment adviser "
        "before acting on it.", S_SMALL)]

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                            bottomMargin=MARGIN * 1.3, title="Stock Sage portfolio risk report", author="Stock Sage")
    doc.build(story, onFirstPage=_chrome, onLaterPages=_chrome)
    return buf.getvalue()
