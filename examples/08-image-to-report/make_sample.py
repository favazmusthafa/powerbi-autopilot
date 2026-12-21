"""Make this example's inputs: a dashboard picture (as if a designer mocked it up) and the mapping sheet.

The picture is drawn from the real numbers in examples/_data/outdoor-shop, so the Power BI report built from it can be
checked against it. Run once; the outputs are committed.

  python examples/08-image-to-report/make_sample.py
"""
from __future__ import annotations

import csv
import datetime as dt
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "_data" / "outdoor-shop"
W, H = 1600, 900
BG, CARD, INK, INK2, LINE = "#F5F3EE", "#FFFFFF", "#1F2A37", "#6B7280", "#E7E2D8"
ACCENT, ACCENT2, ACCENT3, ACCENT4 = "#0E7C66", "#E9A23B", "#3B5BA9", "#C8553D"


def font(size: int, bold: bool = False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for d in ("/usr/share/fonts/truetype/dejavu", "C:/Windows/Fonts"):
        p = Path(d) / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def numbers() -> dict:
    rows = lambda f: list(csv.DictReader(open(DATA / f, encoding="utf-8")))  # noqa: E731
    stores = {r["Store ID"]: r for r in rows("Stores.csv")}
    products = {r["Product ID"]: r for r in rows("Products.csv")}
    month, channel, category, store = defaultdict(float), defaultdict(float), defaultdict(float), defaultdict(lambda: [0.0, 0.0])
    sales = cogs = 0.0
    orders = set()
    for r in rows("Orders.csv"):
        s, c = float(r["Net Sales"]), float(r["COGS"])
        sales, cogs = sales + s, cogs + c
        orders.add(r["Order ID"])
        month[dt.date.fromisoformat(r["Order Date"]).strftime("%b")] += s
        channel[stores[r["Store ID"]]["Channel"]] += s
        category[products[r["Product ID"]]["Category"]] += s
        st = store[stores[r["Store ID"]]["Store"]]
        st[0] += s
        st[1] += s - c
    order = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return {"sales": sales, "profit": sales - cogs, "margin": (sales - cogs) / sales, "orders": len(orders),
            "month": [(m, month[m]) for m in order if m in month], "channel": sorted(channel.items(), key=lambda x: -x[1]),
            "category": sorted(category.items(), key=lambda x: -x[1]),
            "stores": sorted(((k, v[0], v[1] / v[0]) for k, v in store.items()), key=lambda x: -x[1])[:5]}


def card(d: ImageDraw.ImageDraw, box, title: str):
    x, y, w, h = box
    d.rounded_rectangle([x, y, x + w, y + h], 14, fill=CARD, outline=LINE)
    if title:
        d.text((x + 22, y + 18), title, font=font(17, True), fill=INK)


def money(v: float) -> str:
    return f"${v / 1e6:.2f}M" if v >= 1e6 else f"${v / 1e3:.0f}K"


def draw(n: dict) -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.text((40, 34), "Outdoor Shop · Sales Overview", font=font(30, True), fill=INK)
    d.text((42, 74), "All stores · 2024–2026", font=font(15), fill=INK2)
    # region slicer (dropdown), top right
    d.rounded_rectangle([1340, 40, 1560, 82], 10, fill=CARD, outline=LINE)
    d.text((1356, 51), "Region: All", font=font(16), fill=INK)
    d.polygon([(1536, 56), (1548, 56), (1542, 64)], fill=INK2)
    # four KPI cards
    kpis = [("Net Sales", money(n["sales"]), ACCENT), ("Profit", money(n["profit"]), ACCENT),
            ("Margin %", f"{n['margin']:.1%}", ACCENT2), ("Orders", f"{n['orders']:,}", ACCENT3)]
    for i, (label, value, col) in enumerate(kpis):
        x = 40 + i * 385
        card(d, (x, 112, 365, 130), "")
        d.rectangle([x, 126, x + 5, 228], fill=col)
        d.text((x + 26, 132), label, font=font(17), fill=INK2)
        d.text((x + 26, 166), value, font=font(40, True), fill=INK)
    # line chart: net sales by month
    card(d, (40, 266, 990, 300), "Net Sales by Month")
    vals = [v for _, v in n["month"]]
    lo, hi = 0, max(vals) * 1.1
    px0, py0, pw, ph = 90, 320, 900, 210
    for g in range(4):
        gy = py0 + ph - g * ph / 3
        d.line([px0, gy, px0 + pw, gy], fill=LINE, width=1)
    pts = [(px0 + i * pw / (len(vals) - 1), py0 + ph - (v - lo) / (hi - lo) * ph) for i, v in enumerate(vals)]
    d.polygon(pts + [(px0 + pw, py0 + ph), (px0, py0 + ph)], fill="#D5EAE4")
    d.line(pts, fill=ACCENT, width=4)
    for i, (m, _) in enumerate(n["month"]):
        d.text((px0 + i * pw / (len(vals) - 1) - 12, py0 + ph + 10), m, font=font(13), fill=INK2)
    # donut: sales by channel
    card(d, (1050, 266, 510, 300), "Sales by Channel")
    total = sum(v for _, v in n["channel"])
    start, cols = -90.0, [ACCENT, ACCENT2, ACCENT3, ACCENT4]
    cx, cy, r = 1190, 430, 105
    for (ch, v), col in zip(n["channel"], cols):
        ext = 360 * v / total
        d.pieslice([cx - r, cy - r, cx + r, cy + r], start, start + ext, fill=col)
        start += ext
    d.ellipse([cx - 60, cy - 60, cx + 60, cy + 60], fill=CARD)
    for i, ((ch, v), col) in enumerate(zip(n["channel"], cols)):
        d.rectangle([1340, 385 + i * 34, 1354, 399 + i * 34], fill=col)
        d.text((1364, 383 + i * 34), f"{ch}  {v / total:.0%}", font=font(15), fill=INK)
    # bar chart: net sales by category (horizontal)
    card(d, (40, 590, 760, 280), "Net Sales by Category")
    top = n["category"][0][1]
    for i, (c, v) in enumerate(n["category"][:5]):
        y = 645 + i * 42
        d.text((62, y + 4), c, font=font(15), fill=INK)
        d.rounded_rectangle([200, y, 200 + 540 * v / top, y + 26], 4, fill=ACCENT)
    # table: top stores
    card(d, (820, 590, 740, 280), "Top Stores")
    heads, xs = ["Store", "Net Sales", "Margin %"], [844, 1220, 1420]
    for hd, x in zip(heads, xs):
        d.text((x, 640), hd, font=font(14, True), fill=INK2)
    d.line([844, 664, 1536, 664], fill=LINE, width=2)
    for i, (s, v, m) in enumerate(n["stores"]):
        y = 676 + i * 36
        for txt, x in zip([s, money(v), f"{m:.1%}"], xs):
            d.text((x, y), txt, font=font(15), fill=INK)
    return im


def mapping() -> Workbook:
    wb = Workbook()
    t = wb.active
    t.title = "Tables"
    t.append(["Schema", "Table", "Column", "Type", "References", "Source"])
    for row in [["", "Orders", "Order ID", "text", "", "../_data/outdoor-shop/Orders.csv"],
                ["", "Orders", "Order Date", "date", "", ""],
                ["", "Orders", "Store ID", "text", "Stores.Store ID", ""],
                ["", "Orders", "Product ID", "text", "Products.Product ID", ""],
                ["", "Orders", "Quantity", "whole number", "", ""],
                ["", "Orders", "Net Sales", "decimal", "", ""],
                ["", "Orders", "COGS", "decimal", "", ""],
                ["", "Products", "Product ID", "", "", "../_data/outdoor-shop/Products.csv"],
                ["", "Products", "Product", "", "", ""],
                ["", "Products", "Category", "", "", ""],
                ["", "Stores", "Store ID", "", "", "../_data/outdoor-shop/Stores.csv"],
                ["", "Stores", "Store", "", "", ""],
                ["", "Stores", "Region", "", "", ""],
                ["", "Stores", "Channel", "", "", ""]]:
        t.append(row)
    k = wb.create_sheet("KPIs")
    k.append(["KPI", "Table", "Column", "Aggregation", "DAX", "Format", "Description"])
    for row in [["Net Sales", "Orders", "Net Sales", "sum", "", "$#,0", "Sales after discount"],
                ["Profit", "", "", "", "[Net Sales] - SUM ( Orders[COGS] )", "$#,0", "Net sales minus cost of goods"],
                ["Margin %", "", "", "", "DIVIDE ( [Profit], [Net Sales] )", "0.0%", "Profit as a share of net sales"],
                ["Orders", "Orders", "Order ID", "distinct count", "", "#,0", "Number of orders"],
                ["Units", "Orders", "Quantity", "sum", "", "#,0", "Items sold"]]:
        k.append(row)
    return wb


if __name__ == "__main__":
    draw(numbers()).save(HERE / "dashboard.png")
    mapping().save(HERE / "mapping.xlsx")
    print("wrote dashboard.png and mapping.xlsx")
