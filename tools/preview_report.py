"""Draw a generated report's layout as a picture: every visual's box, type, title and the theme's colours.

Not a Power BI render (that needs Desktop on Windows: tools/render_check.ps1). It answers the question you can check
anywhere, CI included: did each visual land where the picture had it, with the right type and colours?

  python tools/preview_report.py out/my-report/My.Report preview.png [--beside dashboard.png]
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size: int, bold: bool = False):
    names = ["seguisb.ttf" if bold else "segoeui.ttf", "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    for d in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu"):
        for n in names:
            if (Path(d) / n).exists():
                return ImageFont.truetype(str(Path(d) / n), size)
    return ImageFont.load_default(size)


def solid(styles: dict, *path, default="#FFFFFF"):
    try:
        node = styles
        for k in path:
            node = node[k]
        return node[0]["color"]["solid"]["color"]
    except (KeyError, IndexError, TypeError):
        return default


def literal(props: list, key: str):
    for p in props or []:
        v = p.get("properties", {}).get(key, {}).get("expr", {}).get("Literal", {}).get("Value")
        if v:
            return v.strip("'")
    return None


def lit_color(fill: dict) -> str | None:
    """A fixed colour from a fill, or None when it comes from a measure."""
    v = fill.get("solid", {}).get("color", {}).get("expr", {}).get("Literal", {}).get("Value")
    return v.strip("'") if v else None


def measure_colors(fill: dict, model: str) -> list[str]:
    """The colours a colour measure can return (below zero first), read from its DAX in the model."""
    name = fill.get("solid", {}).get("color", {}).get("expr", {}).get("Measure", {}).get("Property")
    m = re.search(r"measure '?" + re.escape(name) + r"'? = (.*)", model) if name else None
    return re.findall(r"#[0-9A-Fa-f]{6}", m.group(1)) if m else []


def caption(v: dict) -> str:
    vis = v["visual"]
    t = literal(vis.get("visualContainerObjects", {}).get("title"), "text")
    if t:
        return t
    if vis["visualType"] == "textbox":
        paras = vis["objects"]["general"][0]["properties"]["paragraphs"]
        return " ".join(r["value"] for p in paras for r in p["textRuns"])
    projs = [p for role in vis.get("query", {}).get("queryState", {}).values() for p in role["projections"]]
    return projs[0].get("displayName") or projs[0]["nativeQueryRef"] if projs else vis["visualType"]


def draw(report: Path, number: int = 1) -> Image.Image:
    """Draw page `number` (1 = the first in the report's page order)."""
    pages_dir = report / "definition" / "pages"
    page_dir = pages_dir / json.load(open(pages_dir / "pages.json", encoding="utf-8"))["pageOrder"][number - 1]
    page = json.load(open(page_dir / "page.json", encoding="utf-8"))
    theme = json.load(open(next((report / "StaticResources" / "RegisteredResources").glob("*.json")), encoding="utf-8"))
    vs = theme["visualStyles"]
    bg, card, ink = solid(vs, "page", "*", "background"), solid(vs, "*", "*", "background"), theme.get("foreground", "#000000")
    border = vs["*"]["*"].get("border", [{}])[0]
    line = border.get("color", {}).get("solid", {}).get("color", "#E4E7EC")
    radius = border.get("radius", 8)
    colors = theme["dataColors"]
    model = "\n".join(f.read_text(encoding="utf-8") for f in report.parent.glob(f"{report.stem}.SemanticModel/definition/tables/*.tmdl"))
    im = Image.new("RGB", (page["width"], page["height"]), bg)
    d = ImageDraw.Draw(im)
    visuals = [json.load(open(f, encoding="utf-8")) for f in (page_dir / "visuals").glob("*/visual.json")]
    order = json.load(open(page_dir.parent / "pages.json", encoding="utf-8"))["pageOrder"]
    page_names = [json.load(open(page_dir.parent / pid / "page.json", encoding="utf-8"))["displayName"] for pid in order]
    for v in sorted(visuals, key=lambda v: v["position"]["z"]):
        p, kind = v["position"], v["visual"]["visualType"]
        x, y, w, h = (round(p[k]) for k in ("x", "y", "width", "height"))
        text = caption(v)
        if kind == "shape":  # a panel: its own fill, or the theme's shape fill
            own = v["visual"].get("objects", {}).get("fill")
            fill = (own[0]["properties"]["fillColor"]["solid"]["color"]["expr"]["Literal"]["Value"].strip("'") if own
                    else vs.get("shape", {}).get("*", {}).get("fill", [{}])[0].get("fillColor", {}).get("solid", {}).get("color", card))
            d.rectangle([x, y, x + w, y + h], fill=fill)
            continue
        if kind == "pageNavigator":  # the page names, the current one highlighted
            objs = v["visual"].get("objects", {})
            tcol = lit_color(objs["text"][0]["properties"]["fontColor"]) if objs.get("text") else ink
            sel = lit_color(objs["fill"][0]["properties"]["fillColor"]) if objs.get("fill") else colors[0]
            across = bool(objs.get("layout"))
            for k, pname in enumerate(page_names):
                tw = w / max(len(page_names), 1)
                tx, ty = (x + k * tw, y) if across else (x, y + k * 34)
                if pname == page.get("displayName"):
                    d.rectangle([tx, ty, tx + (tw if across else w), ty + (h if across else 30)], fill=sel)
                d.text((tx + 10, ty + 8), pname, font=font(12), fill=tcol)
            continue
        if kind == "textbox":
            run = v["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]["textStyle"]
            big = float(run["fontSize"].rstrip("pt")) >= 14
            d.text((x, y + 2), text, font=font(22 if big else 12, big), fill=run.get("color", ink))
            continue
        if kind != "advancedSlicerVisual":  # button slicers have no card behind them
            d.rounded_rectangle([x, y, x + w, y + h], radius, fill=card, outline=line)
        d.text((x + 14, y + 10), text, font=font(12, True), fill=ink)
        ix, iy, iw, ih = x + 16, y + 34, w - 32, h - 46
        if kind == "cardVisual":
            objs = v["visual"].get("objects", {})
            bar = next((o["properties"] for o in objs.get("accentBar", []) if "color" in o["properties"]), None)
            if bar:
                side = bar.get("position", {}).get("expr", {}).get("Literal", {}).get("Value", "'Left'").strip("'")
                strip = {"Left": [x, y + radius, x + 5, y + h - radius], "Right": [x + w - 5, y + radius, x + w, y + h - radius],
                         "Top": [x + radius, y, x + w - radius, y + 5], "Bottom": [x + radius, y + h - 5, x + w - radius, y + h]}[side]
                d.rectangle(strip, fill=bar["color"]["solid"]["color"]["expr"]["Literal"]["Value"].strip("'"))
            tcol = v["visual"]["visualContainerObjects"]["title"][0]["properties"].get("fontColor")
            tcol = tcol["solid"]["color"]["expr"]["Literal"]["Value"].strip("'") if tcol else ink
            d.rounded_rectangle([x + 6, y + 6, x + w - 6, y + 30], 4, fill=card)  # the caption is lighter, as Power BI draws it
            d.text((x + 14, y + 10), text, font=font(12), fill=tcol)
            d.text((x + 16, y + h / 2 - 4), "123", font=font(min(30, h // 3), True), fill=ink)
            ref = objs.get("referenceLabel")
            if ref:  # the line under the number: its words, a placeholder figure, the colour for "up"
                name = ref[0]["properties"]["value"]["expr"]["Measure"]["Property"]
                cols = measure_colors(objs["referenceLabelValue"][0]["properties"]["valueFontColor"], model) or [ink, ink]
                d.text((x + 16, y + h - 26), name.split(" (")[0] + " ▲0.0%", font=font(12), fill=cols[-1])
        elif kind == "slicer":
            d.rounded_rectangle([x, y, x + w, y + h], radius, fill=card, outline=line)  # the title line is not drawn above
            d.text((x + 12, y + h / 2 - 8), f"{text.split('.')[-1]}: All  ▾", font=font(12), fill=ink)
        elif kind in ("lineChart", "areaChart"):
            objs = v["visual"].get("objects", {})
            series = [p_["queryRef"] for p_ in v["visual"]["query"]["queryState"]["Y"]["projections"]]
            fills = {o["selector"]["metadata"]: lit_color(o["properties"]["fill"]) for o in objs.get("dataPoint", []) if "metadata" in o.get("selector", {})}
            dashed = {o["selector"]["metadata"] for o in objs.get("lineStyles", []) if "lineStyle" in o["properties"]}
            for k, ref in enumerate(series):
                col = fills.get(ref) or colors[k % len(colors)]
                pts = [(ix + iw * i / 11, iy + ih * (0.35 + 0.08 * k + 0.25 * math.sin(i / 1.7 + k * 0.6))) for i in range(12)]
                if kind == "areaChart" and k == 0:
                    d.polygon(pts + [(ix + iw, iy + ih), (ix, iy + ih)], fill=_tint(col, bg))
                if ref in dashed:
                    for a, b in zip(pts[::2], pts[1::2]):
                        d.line([a, b], fill=col, width=2)
                else:
                    d.line(pts, fill=col, width=3 if k == 0 else 2)
        elif kind in ("barChart", "columnChart"):
            fill = (v["visual"].get("objects", {}).get("dataPoint") or [{"properties": {"fill": {}}}])[0]["properties"]["fill"]
            signed = measure_colors(fill, model)  # colour follows the data: draw the last two bars as below zero
            main = signed[-1] if signed else (lit_color(fill) or colors[0])
            n = 5 if kind == "barChart" else 6
            for i in range(n):
                col = signed[0] if signed and i >= n - 2 else main
                if kind == "barChart":
                    bh = ih / 5 * 0.6
                    d.rectangle([ix + iw * 0.25, iy + i * ih / 5, ix + iw * 0.25 + iw * 0.7 * (1 - i * 0.17), iy + i * ih / 5 + bh], fill=col)
                else:
                    top = iy + ih * (0.1 + i * 0.12)
                    d.rectangle([ix + i * iw / 6, top, ix + i * iw / 6 + iw / 6 * 0.6, iy + ih], fill=col)
        elif kind == "donutChart":
            r = min(iw, ih) / 2 * 0.9
            cx, cy, start = ix + r + 8, iy + ih / 2, -90
            own = [lit_color(o["properties"]["fill"]) for o in v["visual"].get("objects", {}).get("dataPoint", []) if "data" in o.get("selector", {})]
            shares = [1 / len(own)] * len(own) if own else (0.6, 0.25, 0.15)  # one slice per coloured value when the slices are named
            for share, col in zip(shares, own or colors):
                d.pieslice([cx - r, cy - r, cx + r, cy + r], start, start + 360 * share, fill=col)
                start += 360 * share
            d.ellipse([cx - r * 0.55, cy - r * 0.55, cx + r * 0.55, cy + r * 0.55], fill=card)
        elif kind == "scatterChart":
            fill = (v["visual"].get("objects", {}).get("dataPoint") or [{"properties": {"fill": {}}}])[0]["properties"]["fill"]
            signed = measure_colors(fill, model)
            for j in range(9):
                cx_, cy_ = ix + iw * ((j * 37) % 100) / 100, iy + ih * ((j * 61) % 100) / 100
                col = (signed[0] if cy_ > iy + ih / 2 else signed[-1]) if signed else colors[0]  # lower half = below zero
                d.ellipse([cx_ - 5, cy_ - 5, cx_ + 5, cy_ + 5], fill=col)
        elif kind == "advancedSlicerVisual":
            for j in range(3):
                d.rectangle([x + 4 + j * (w - 8) / 3, y + 6, x + (j + 1) * (w - 8) / 3, y + h - 6], outline=line)
        elif kind in ("tableEx", "pivotTable"):
            cols = [pr.get("displayName") or pr["nativeQueryRef"] for role in v["visual"]["query"]["queryState"].values()
                    for pr in role["projections"]]
            fmt = v["visual"].get("objects", {})
            bars = {o["selector"]["metadata"] for o in fmt.get("columnFormatting", []) if "dataBars" in o["properties"]}
            refs = [pr["queryRef"] for role in v["visual"]["query"]["queryState"].values() for pr in role["projections"]]
            for j, (c, ref) in enumerate(zip(cols, refs)):
                trend = ref.lower().endswith("trend")
                cx_ = ix + j * iw / len(cols)
                d.text((cx_, iy), c, font=font(11, True), fill=ink)
                for r_ in range(1, min(6, int(ih // 22))):
                    ry = iy + r_ * 22 + 2
                    if ref in bars:  # a data bar behind the number
                        d.rectangle([cx_, ry, cx_ + (iw / len(cols) - 12) * (1 - r_ * 0.15), ry + 12], fill=_tint(colors[0], card, 0.35))
                    elif trend:  # a sparkline per row
                        d.line([(cx_ + k * 12, ry + 6 + 5 * math.sin(k + r_)) for k in range(7)], fill=ink, width=1)
            for r_ in range(1, min(6, int(ih // 22))):
                d.line([ix, iy + r_ * 22 - 4, ix + iw, iy + r_ * 22 - 4], fill=line)
    return im


def _tint(hex_: str, bg: str, t: float = 0.18) -> str:
    a = [int(hex_[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(bg[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(y + (x - y) * t):02X}" for x, y in zip(a, b))


def beside(left: Path, right: Image.Image, labels=("Input picture", "Generated report (layout preview)")) -> Image.Image:
    a = Image.open(left).convert("RGB")
    a = a.resize((right.width, round(a.height * right.width / a.width)))
    out = Image.new("RGB", (a.width + right.width + 48, max(a.height, right.height) + 56), "#FFFFFF")
    d = ImageDraw.Draw(out)
    for i, (im, lab) in enumerate(((a, labels[0]), (right, labels[1]))):
        x = 16 + i * (a.width + 16)
        d.text((x, 14), lab, font=font(18, True), fill="#111827")
        out.paste(im, (x, 44))
        d.rectangle([x - 1, 43, x + im.width, 44 + im.height], outline="#D1D5DB")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report", help="the generated <name>.Report folder")
    ap.add_argument("out", help="PNG to write")
    ap.add_argument("--beside", help="put this picture (the input) on the left, for comparison")
    ap.add_argument("--page", type=int, default=1, help="which page to draw (1 = first)")
    a = ap.parse_args()
    im = draw(Path(a.report), a.page)
    (beside(Path(a.beside), im) if a.beside else im).save(a.out)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
