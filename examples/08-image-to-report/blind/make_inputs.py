"""Inputs for the blind test: a fuller mapping sheet and a third picture in a different style (dark, matplotlib).

The other two pictures are real Power BI Desktop captures already in this repo (examples 05 and 07), so the tool has
never drawn them. The layouts were then written by a separate Claude Code agent that saw only the pictures and the
sheet's names (see README.md).

  pip install matplotlib   # only for the dark picture
  python examples/08-image-to-report/blind/make_inputs.py
"""
from __future__ import annotations

import csv
import datetime as dt
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "_data" / "outdoor-shop"


def mapping() -> Workbook:
    wb = Workbook()
    t = wb.active
    t.title = "Tables"
    t.append(["Schema", "Table", "Column", "Type", "References", "Source"])
    src = "../../_data/outdoor-shop/"
    rows = [["Orders", "Order ID", "text", "", "Orders.csv"], ["Orders", "Order Date", "date", "", ""],
            ["Orders", "Store ID", "text", "Stores.Store ID", ""], ["Orders", "Product ID", "text", "Products.Product ID", ""],
            ["Orders", "Quantity", "whole number", "", ""], ["Orders", "Net Sales", "decimal", "", ""],
            ["Orders", "COGS", "decimal", "", ""],
            ["Products", "Product ID", "", "", "Products.csv"], ["Products", "Product", "", "", ""], ["Products", "Category", "", "", ""],
            ["Stores", "Store ID", "", "", "Stores.csv"], ["Stores", "Store", "", "", ""], ["Stores", "Region", "", "", ""],
            ["Stores", "Channel", "", "", ""],
            ["Budget", "Month", "date", "", "Budget.csv"], ["Budget", "Category", "text", "", ""], ["Budget", "Amount", "decimal", "", ""]]
    for table, col, typ, ref, file in rows:
        t.append(["", table, col, typ, ref, src + file if file else ""])
    k = wb.create_sheet("KPIs")
    k.append(["KPI", "Table", "Column", "Aggregation", "DAX", "Format", "Description"])
    for row in [["Sales", "Orders", "Net Sales", "sum", "", "#,0", "Net sales"],
                ["Sales LY", "", "", "", "CALCULATE ( [Sales], SAMEPERIODLASTYEAR ( 'Calendar'[Date] ) )", "#,0", "Sales a year earlier"],
                ["YoY", "", "", "", "DIVIDE ( [Sales] - [Sales LY], [Sales LY] )", "0.0%", "Change on last year"],
                ["Target", "Budget", "Amount", "sum", "", "#,0", "Budgeted sales"],
                ["Attainment", "", "", "", "DIVIDE ( [Sales], [Target] )", "0.0%", "Sales against target"],
                ["Target Gap", "", "", "", "[Sales] - [Target]", "#,0", "Sales minus target"],
                ["Profit", "", "", "", "[Sales] - SUM ( Orders[COGS] )", "#,0", "Sales minus cost"],
                ["Margin", "", "", "", "DIVIDE ( [Profit], [Sales] )", "0.0%", "Profit share of sales"],
                ["Orders", "Orders", "Order ID", "distinct count", "", "#,0", "Number of orders"],
                ["AOV", "", "", "", "DIVIDE ( [Sales], [Orders] )", "#,0.0", "Average order value"],
                ["Units", "Orders", "Quantity", "sum", "", "#,0", "Items sold"],
                # added after the blind test asked about them (the Profit and AOV cards show their own YoY)
                ["Profit YoY", "", "", "", "VAR ly = CALCULATE ( [Profit], SAMEPERIODLASTYEAR ( 'Calendar'[Date] ) ) "
                 "RETURN DIVIDE ( [Profit] - ly, ly )", "0.0%", "Profit change on last year"],
                ["AOV YoY", "", "", "", "VAR ly = CALCULATE ( [AOV], SAMEPERIODLASTYEAR ( 'Calendar'[Date] ) ) "
                 "RETURN DIVIDE ( [AOV] - ly, ly )", "0.0%", "Average order value change on last year"]]:
        k.append(row)
    return wb


def dark_picture(path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    rows = lambda f: list(csv.DictReader(open(DATA / f, encoding="utf-8")))  # noqa: E731
    stores = {r["Store ID"]: r for r in rows("Stores.csv")}
    products = {r["Product ID"]: r for r in rows("Products.csv")}
    region, cat, month = defaultdict(float), defaultdict(float), defaultdict(lambda: [0.0, 0.0])
    orders, units, sales = set(), 0, 0.0
    for r in rows("Orders.csv"):
        d, s = dt.date.fromisoformat(r["Order Date"]), float(r["Net Sales"])
        if d.year == 2026:
            orders.add(r["Order ID"]); units += int(r["Quantity"]); sales += s
            region[stores[r["Store ID"]]["Region"]] += s
            cat[products[r["Product ID"]]["Category"]] += s
            month[d.month][0] += s
        elif d.year == 2025:
            month[d.month][1] += s
    BG, PANEL, INK, MUTED = "#0F172A", "#1E293B", "#F1F5F9", "#94A3B8"
    VIOLET, CYAN, PINK, AMBER, LIME = "#8B5CF6", "#22D3EE", "#F472B6", "#FBBF24", "#A3E635"
    fig = plt.figure(figsize=(16, 9), dpi=100, facecolor=BG)

    def panel(x, y, w, h, title=None, accent=None):
        fig.patches.append(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.008", transform=fig.transFigure,
                                          facecolor=PANEL, edgecolor="#334155", linewidth=1, zorder=-1))
        if accent:
            fig.patches.append(plt.Rectangle((x + 0.004, y + h - 0.008), w - 0.008, 0.008, transform=fig.transFigure, color=accent, zorder=-1))
        if title:
            fig.text(x + 0.012, y + h - 0.045, title, color=INK, fontsize=13, weight="bold")

    fig.text(0.03, 0.925, "Regional Sales Pulse", color=INK, fontsize=24, weight="bold")
    fig.text(0.03, 0.89, "2026 · year to date", color=MUTED, fontsize=11)
    # channel buttons, top right
    for i, lab in enumerate(["Online", "Retail"]):
        fig.patches.append(FancyBboxPatch((0.80 + i * 0.085, 0.905), 0.075, 0.05, boxstyle="round,pad=0,rounding_size=0.006",
                                          transform=fig.transFigure, facecolor=VIOLET if i else PANEL, edgecolor="#475569"))
        fig.text(0.8375 + i * 0.085, 0.93, lab, color=INK, fontsize=11, ha="center", va="center")
    # three KPI tiles with a coloured strip on top
    for i, (lab, val, col) in enumerate([("Orders", f"{len(orders):,}", VIOLET), ("Units", f"{units:,}", CYAN),
                                         ("AOV", f"{sales / len(orders):,.1f}", PINK)]):
        x = 0.03 + i * 0.32
        panel(x, 0.70, 0.30, 0.15, accent=col)
        fig.text(x + 0.015, 0.80, lab, color=MUTED, fontsize=12)
        fig.text(x + 0.015, 0.725, val, color=INK, fontsize=30, weight="bold")
    # column chart: sales by region
    panel(0.03, 0.06, 0.30, 0.60, "Sales by Region")
    ax = fig.add_axes([0.06, 0.12, 0.25, 0.44], facecolor=PANEL)
    regs = sorted(region.items(), key=lambda x: -x[1])
    ax.bar([r for r, _ in regs], [v for _, v in regs], color=VIOLET, width=0.6)
    # line chart: this year vs last year
    panel(0.35, 0.06, 0.38, 0.60, "Sales vs Last Year")
    ax2 = fig.add_axes([0.38, 0.12, 0.33, 0.44], facecolor=PANEL)
    ms = sorted(month)
    ax2.plot(ms, [month[m][1] for m in ms], color=MUTED, linewidth=2, linestyle="--")
    now = [m for m in ms if month[m][0]]  # this year has data to August only
    ax2.plot(now, [month[m][0] for m in now], color=CYAN, linewidth=3)
    ax2.set_xticks(ms, [dt.date(2026, m, 1).strftime("%b") for m in ms])
    # donut: mix by category
    panel(0.75, 0.06, 0.22, 0.60, "Category Mix")
    ax3 = fig.add_axes([0.765, 0.16, 0.19, 0.38], facecolor=PANEL)
    cs = sorted(cat.items(), key=lambda x: -x[1])
    ax3.pie([v for _, v in cs], colors=[VIOLET, CYAN, PINK, AMBER, LIME], startangle=90, counterclock=False,
            wedgeprops={"width": 0.38, "edgecolor": PANEL})
    for a in (ax, ax2):
        a.tick_params(colors=MUTED, labelsize=9)
        for s in a.spines.values():
            s.set_visible(False)
        a.grid(axis="y", color="#334155", linewidth=0.8)
        a.set_axisbelow(True)
        a.yaxis.set_major_formatter(lambda v, _: f"{v / 1000:.0f}K")
    fig.savefig(path, facecolor=BG)


if __name__ == "__main__":
    mapping().save(HERE / "mapping.xlsx")
    dark_picture(HERE / "dark.png")
    print("wrote mapping.xlsx and dark.png")
