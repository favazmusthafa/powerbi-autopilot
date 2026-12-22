"""Dashboard picture + mapping sheet → a Power BI project (PBIP) that looks like the picture, with the model and DAX from the sheet.

  python tools/image_report.py --image dashboard.png --mapping mapping.xlsx --out out/my-report
  python tools/image_report.py --image dashboard.png --layout layout.json --mapping mapping.xlsx --out out/my-report
  python tools/image_report.py --image p1.png --layout p1.json --image p2.png --layout p2.json --mapping m.xlsx --out out/r

What happens:
1. The mapping sheet becomes the semantic model: tables, types, relationships, a Calendar, one measure per KPI
   (tools/mapping_model.py).
2. The picture becomes a layout: where each visual sits, its type, title and KPI. Either a layout.json you (or an agent,
   with the image-to-report skill) wrote, or read by a vision model when you leave --layout out: Claude, any
   OpenAI-compatible or self-hosted endpoint, Cohere, or your own function (--provider; tools/image_layout.py).
   The colours are always measured from the pixels.
3. Every KPI and field the layout names is checked against the sheet. Anything missing or unclear is written to
   questions.md and nothing is built (exit code 2): answer in the sheet or the layout, and run it again. No guessing.
4. tools/generate_pbir.py writes the project, and the theme takes the picture's colours.

Open <out>/<name>.pbip in Power BI Desktop. To get a .pbix: File > Save as > Power BI file (.pbix).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mapping_model  # noqa: E402
from image_layout import add_model_args, palette, read_layout  # noqa: E402

ROLE = {"card": "cardVisual", "kpi": "cardVisual", "gauge": "cardVisual", "line": "lineChart", "area": "areaChart",
        "bar": "barChart", "column": "columnChart", "donut": "donutChart", "pie": "donutChart", "table": "tableEx",
        "slicer": "dropdownSlicer", "buttons": "advancedSlicerVisual", "scatter": "scatterChart",
        "panel": "shape", "nav": "pageNavigator", "text": "textbox", "title": "textbox"}
CHARTS = ("lineChart", "areaChart", "barChart", "columnChart", "donutChart")
WIDTH, GRID = 1280, 8


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class Names:
    """Match what the layout says to the sheet's exact names: exact, then ignoring case and spaces. Never closer than that."""

    def __init__(self, kpis: list[str], fields: list[str]):
        self.kpis = {_key(k): k for k in kpis}
        self.fields = {_key(f): f for f in fields}
        cols: dict[str, list[str]] = {}
        for f in fields:  # a bare column name is fine when only one table has it ("Month" → Calendar.Month)
            cols.setdefault(_key(f.split(".", 1)[1]), []).append(f)
        self.bare = {k: v[0] for k, v in cols.items() if len(v) == 1}

    def kpi(self, s: str) -> str | None:
        return self.kpis.get(_key(s))

    def field(self, s: str) -> str | None:
        return self.fields.get(_key(s)) or self.bare.get(_key(s))

    def any(self, s: str) -> str | None:
        return self.kpi(s) or self.field(s)


def page_size(image: Path | None) -> tuple[int, int]:
    if not image:
        return WIDTH, 720
    from PIL import Image
    w, h = Image.open(image).size
    return WIDTH, max(GRID * 30, round(WIDTH * h / w / GRID) * GRID)


def box_px(box: list, size: tuple[int, int]) -> list[int]:
    """[x, y, w, h] in % of the picture → page pixels on an 8px grid, kept inside the page."""
    W, H = size
    x, y, w, h = (float(v) for v in box)
    snap = lambda v: int(round(v / GRID) * GRID)  # noqa: E731
    px, py = snap(x * W / 100), snap(y * H / 100)
    pw, ph = max(32, snap(w * W / 100)), max(24, snap(h * H / 100))
    px, py = min(max(0, px), W - pw), min(max(0, py), H - ph)
    return [px, py, min(pw, W - px), min(ph, H - py)]


def as_list(v) -> list[str]:
    return [v] if isinstance(v, str) else list(v or [])


def signed(fmt: str) -> str:
    """A KPI's format with ▲ for up and ▼ for down: "0.0%" → "▲0.0%;▼0.0%"."""
    return fmt if ";" in fmt else f"▲{fmt};▼{fmt}"


SPARKLINE = ("VAR _t = FILTER ( ADDCOLUMNS ( SUMMARIZE ( 'Calendar', 'Calendar'[Year], 'Calendar'[Month No] ), "
             "\"@x\", 'Calendar'[Year] * 12 + 'Calendar'[Month No], \"@v\", [{kpi}] ), NOT ISBLANK ( [@v] ) ) "
             "VAR _x0 = MINX ( _t, [@x] ) VAR _span = MAX ( MAXX ( _t, [@x] ) - _x0, 1 ) "
             "VAR _lo = MINX ( _t, [@v] ) VAR _hi = MAXX ( _t, [@v] ) VAR _rng = IF ( _hi = _lo, 1, _hi - _lo ) "
             "VAR _pts = CONCATENATEX ( _t, FORMAT ( 3 + ( [@x] - _x0 ) * 94 / _span, \"0.0\", \"en-US\" ) & \",\" & "
             "FORMAT ( 21 - ( [@v] - _lo ) * 18 / _rng, \"0.0\", \"en-US\" ), \" \", [@x], ASC ) "
             "VAR _stroke = SUBSTITUTE ( \"{stroke}\", \"#\", \"%23\" ) "
             "RETURN IF ( COUNTROWS ( _t ) > 1, \"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='100' "
             "height='24' viewBox='0 0 100 24'><polyline fill='none' stroke='\" & _stroke & \"' stroke-width='1.4' "
             "stroke-linejoin='round' stroke-linecap='round' points='\" & _pts & \"'/></svg>\" )")


def build_page(layout: dict, names: Names, size: tuple[int, int], formats: dict | None = None,
               number: int = 1) -> tuple[dict, list[str], list[str]]:
    """layout.json → a free page for generate_pbir.py. Returns (page, questions, notes); display measures the page
    needs (a card's sub-line, colours that follow the data, sparklines) are in page["measures"]."""
    questions, notes, visuals, measures = [], [], {}, {}
    formats = formats or {}
    calendar = any(f.startswith("Calendar.") for f in names.fields.values())
    title_done = False
    for i, v in enumerate(layout.get("visuals", []), 1):
        kind = str(v.get("type", "")).lower()
        label = v.get("title") or v.get("text") or (as_list(v.get("kpi")) or [kind])[0]
        role = ROLE.get(kind)
        if not role:
            questions.append(f"Visual {i} ('{label}') is a '{kind}', which I can't build yet. "
                             f"Which of these is closest: {', '.join(sorted(set(ROLE) - {'kpi', 'gauge', 'pie', 'title'}))}?")
            continue
        if kind in ("kpi", "gauge", "pie"):
            notes.append(f"Visual {i} ('{label}') is a {kind}; I built it as a {ROLE[kind]}.")
        if "box" not in v or len(v["box"]) != 4:
            questions.append(f"Visual {i} ('{label}') has no position. Add \"box\": [x, y, width, height] in % of the picture.")
            continue
        spec = {"type": role, "box": box_px(v["box"], size)}
        if role in ("dropdownSlicer", "advancedSlicerVisual") and spec["box"][3] < 48:  # below 48px Power BI clips the dropdown (validator rule)
            spec["box"][3] = 48
            spec["box"][1] = min(spec["box"][1], size[1] - 48)
        if v.get("title") and role != "textbox":
            spec["title"] = v["title"]
        hexcol = lambda k: v[k].upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v.get(k, ""))) else None  # noqa: E731
        if role == "pageNavigator":  # the picture's page menu: it lists the pages built from the pictures given
            spec.pop("title", None)
            spec.update({k: c for k, c in (("color", hexcol("color")), ("selected", hexcol("selected_color"))) if c})
            if spec["box"][2] > 2 * spec["box"][3]:  # wider than tall: a menu across the top
                spec["horizontal"] = True
            visuals[f"nav_{i}"] = spec
            continue
        if role == "shape":  # a coloured panel behind other visuals, e.g. a dark side rail
            spec.pop("title", None)
            if hexcol("color"):
                spec["fill"] = hexcol("color")
            visuals[f"panel_{i}"] = spec
            continue
        if role == "textbox":
            spec["text"] = v.get("text") or v.get("title") or ""
            if hexcol("color"):
                spec["color"] = hexcol("color")
            vid = "title" if not title_done and (spec["text"] == layout.get("title") or i == 1) else f"text_{i}"
            title_done = title_done or vid == "title"
            if vid == "title" and spec["box"][3] < 32:  # the page title is 18pt: below 32px Power BI shows a scrollbar
                spec["box"][3] = 32
                spec["box"][1] = min(spec["box"][1], size[1] - 32)
            visuals[vid] = spec
            continue
        if role == "cardVisual":
            k = as_list(v.get("kpi"))
            m = names.kpi(k[0]) if k else None
            if not m:
                questions.append(f"Card {i} shows '{k[0] if k else label}', which isn't a KPI in the mapping sheet. "
                                 "Add it to the KPIs sheet, or tell me which KPI it is.")
                continue
            spec["measure"] = m
            spec.pop("title", None)  # a card's caption is the KPI name, as in the picture
            if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v.get("accent", ""))):  # the card's coloured strip, if it has one
                spec["accent"] = v["accent"].upper()
                spec["accentPosition"] = str(v.get("accent_side", "left")).capitalize()
            if v.get("sub_kpi"):  # the line under the number, e.g. "YoY ▲0.4%": blue going up, red going down
                sub = names.kpi(v["sub_kpi"])
                if not sub:
                    questions.append(f"Card {i} ('{m}') has '{v['sub_kpi']}' under its number, which isn't a KPI in the mapping sheet. Which KPI is it?")
                    continue
                label = str(v.get("sub_label", "")).replace('"', "'")
                text, col = f"{label or sub} ({m} card)", f"{label or sub} colour ({m} card)"
                measures[text] = {"expr": (f'"{label} " & ' if label else "") + f'FORMAT ( [{sub}], "{signed(formats.get(sub) or "#,0")}" )'}
                measures[col] = {"expr": f'IF ( [{sub}] < 0, "{hexcol("negative_color") or "@negInk"}", "{hexcol("positive_color") or "@posInk"}" )'}
                spec.update(ref=text, ref_color=col)
        elif role in CHARTS:
            ms = [names.kpi(k) for k in as_list(v.get("kpi"))]
            for k, m in zip(as_list(v.get("kpi")), ms):
                if not m:
                    questions.append(f"Chart {i} ('{label}') shows '{k}', which isn't a KPI in the mapping sheet. Which KPI is it?")
            by = names.field(v["by"]) if v.get("by") else None
            if not v.get("by"):
                questions.append(f"Chart {i} ('{label}'): what is on its axis (e.g. Calendar.Month or a category column)?")
            elif not by:
                questions.append(f"Chart {i} ('{label}') is split by '{v['by']}', which isn't a column in the mapping sheet. Which column is it?")
            if not as_list(v.get("kpi")):
                questions.append(f"Chart {i} ('{label}'): which KPI does it show?")
            if not by or not ms or not all(ms):
                continue
            spec.update(x=by, y=ms)
            if role in ("barChart", "columnChart", "donutChart") and not by.startswith("Calendar."):
                spec["sort"] = "desc"
            cols = [c.upper() for c in as_list(v.get("colors")) if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(c))]
            if cols and role != "donutChart":  # one colour per series, in the order of "kpi"
                spec["seriesColors"] = dict(zip(ms, cols))
            raw = v.get("slices") or {}  # {"Retail": "#hex"} or [{"label": "Retail", "color": "#hex"}]
            raw = {d.get("label"): d.get("color") for d in raw if isinstance(d, dict)} if isinstance(raw, list) else raw
            slices = {str(k): str(c).upper() for k, c in raw.items() if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(c))}
            if slices and role in ("donutChart", "barChart", "columnChart"):  # one colour per category value, as labelled
                spec["sliceColors"] = slices
            dashed = [names.kpi(k) for k in as_list(v.get("dashed"))]
            if role in ("lineChart", "areaChart") and all(dashed) and dashed:
                spec["dashed"] = dashed
            if hexcol("negative_color") and role in ("barChart", "columnChart"):  # bars below zero in their own colour
                name = f"{ms[0]} colour ({label})"
                measures[name] = {"expr": f'IF ( [{ms[0]}] < 0, "{hexcol("negative_color")}", "{(cols or ["@accent"])[0]}" )'}
                spec["color"] = name
        elif role == "scatterChart":  # one dot per value of "by"; first KPI across, second up, optional third = size
            ms = [(k, names.kpi(k)) for k in as_list(v.get("kpi"))]
            by = names.field(v.get("by", "")) if v.get("by") else None
            bad = [k for k, m in ms if not m]
            if len(ms) < 2 or bad or not by:
                questions.append(f"Scatter {i} ('{label}') needs a field for the dots and two KPIs from the sheet (across, up); "
                                 f"it has by={v.get('by')!r}, kpi={as_list(v.get('kpi'))}.")
                continue
            spec.update(point=by, x=ms[0][1], y=ms[1][1], **({"size": ms[2][1]} if len(ms) > 2 else {}))
            if hexcol("negative_color"):  # dots below zero (on the vertical KPI) in their own colour
                pos = next((c.upper() for c in as_list(v.get("colors")) if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(c))), "@accent")
                name = f"{spec['y']} colour ({label})"
                measures[name] = {"expr": f'IF ( [{spec["y"]}] < 0, "{hexcol("negative_color")}", "{pos}" )'}
                spec["color"] = name
        elif role == "tableEx":
            cols = []
            for c in as_list(v.get("columns")):
                if isinstance(c, str) and c.lower().startswith("trend:"):  # "trend:Sales" is short for {"sparkline": "Sales"}
                    c = {"sparkline": c.split(":", 1)[1].strip()}
                if isinstance(c, dict) and c.get("sparkline"):  # a small trend line per row, over the calendar months
                    k = names.kpi(c["sparkline"])
                    if not k or not calendar:
                        questions.append(f"Table {i} ('{label}') has a trend line of '{c['sparkline']}'"
                                         + (", which isn't a KPI in the mapping sheet." if not k else
                                            ", but the mapping sheet has no date column to draw it over. Which column holds the date?"))
                        cols.append((str(c["sparkline"]), "?"))
                        continue
                    trend = f"{k} trend"
                    measures[trend] = {"expr": SPARKLINE.format(kpi=k, stroke=hexcol("sparkline_color") or "@ink3"), "category": "ImageUrl"}
                    cols.append((trend, trend))
                    spec.setdefault("labels", {})[trend] = str(c.get("label") or "Trend")  # the column header
                else:
                    cols.append((str(c), names.any(str(c))))
            cols = [(c, None if r == "?" else r) for c, r in cols]
            bad = [c for c, r in cols if not r]
            if not cols:
                questions.append(f"Table {i} ('{label}'): which columns and KPIs does it show?")
            if bad:
                questions.append(f"Table {i} ('{label}') has columns {', '.join(repr(b) for b in bad)}, which aren't in the mapping sheet.")
            if not cols or bad:
                continue
            spec["columns"] = [r for _, r in cols]
            bars = {names.kpi(b) for b in as_list(v.get("bars"))} - {None}  # data bars behind the numbers
            fmt = {r: "sign" for _, r in cols if r in names.kpis.values()} if hexcol("negative_color") else {}
            fmt.update({b: "bar" for b in bars})
            if fmt:
                spec["format"] = fmt
            first_kpi = next((r for _, r in cols if r in names.kpis.values()), None)
            if first_kpi:  # a list next to a number reads as a ranking: biggest first
                spec["sort"] = [first_kpi, "desc"]
        elif role in ("dropdownSlicer", "advancedSlicerVisual"):
            f = names.field(v.get("field", "")) if v.get("field") else None
            if not f:
                questions.append(f"Slicer {i} ('{label}') filters '{v.get('field', '?')}', which isn't a column in the mapping sheet. Which column is it?")
                continue
            spec["field"] = f
            if spec["box"][3] < 72:  # a title needs a taller box; a short one shows the dropdown alone
                spec.pop("title", None)
        visuals[f"{kind}_{i}"] = spec
    if not visuals and not questions:
        questions.append("The layout has no visuals. Is it the right file?")
    page = {"layout": "free", "id": f"page{number}", "name": layout.get("page") or layout.get("title") or f"Page {number}",
            "size": list(size), "visuals": visuals, "measures": measures}
    return page, questions, notes


def apply_palette(report_dir: Path, base_theme: str, pal: dict) -> None:
    """Move the picture's colours into the generated theme: page, card surface, text and the chart colours."""
    tokens = json.load(open(HERE.parent / "design-system" / "tokens.json", encoding="utf-8"))
    base = tokens["themes"][base_theme]["color"]
    for f in (report_dir / "StaticResources" / "RegisteredResources").glob("*.json"):
        text = f.read_text(encoding="utf-8")
        for k, new in (("page", pal.get("background")), ("surface", pal.get("surface")), ("ink", pal.get("ink"))):
            if new:
                text = re.sub(re.escape(base[k]), new, text, flags=re.I)
        theme = json.loads(text)
        colors = pal.get("colors") or []
        theme["dataColors"] = colors + [c for c in theme.get("dataColors", []) if c.upper() not in {x.upper() for x in colors}]
        f.write_text(json.dumps(theme, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image", action="append", default=[],
                    help="a dashboard picture (PNG/JPG): colours, page shape, and the layout if --layout is left out. "
                         "Give several (each with its --layout, in the same order) for a report with several pages")
    ap.add_argument("--layout", action="append", default=[], help="layout.json (see tools/image_layout.py); "
                    "without it a vision model reads the picture (--provider)")
    ap.add_argument("--mapping", required=True, help="mapping .xlsx (sheets Tables, KPIs) or a folder with tables.csv and kpis.csv")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", help="report name (default: the folder name of --out)")
    add_model_args(ap)  # which vision model reads the picture when --layout is left out
    a = ap.parse_args()
    if not a.image and not a.layout:
        ap.error("give --image, --layout, or both")
    if a.image and a.layout and len(a.image) != len(a.layout):
        ap.error("give one --layout per --image, in the same order (or no --layout to have a model read them)")
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    name = a.name or re.sub(r"[^A-Za-z0-9_-]+", "-", out.name).strip("-") or "Report"
    images = [Path(i).resolve() for i in a.image] or [None] * len(a.layout)

    model, questions, notes = mapping_model.build(Path(a.mapping).resolve())
    kpis, fields = [m["name"] for m in model["measures"]], mapping_model.fields(model)
    names, formats = Names(kpis, fields), {m["name"]: m["format"] for m in model["measures"]}
    pages, measures, pal = [], {}, {}
    for n, image in enumerate(images, 1):
        if a.layout:
            layout = json.load(open(a.layout[n - 1], encoding="utf-8"))
        else:
            layout = read_layout(image, kpis, fields, a.provider, a.model, a.base_url)
            lp = out / (f"layout{n}.json" if len(images) > 1 else "layout.json")
            lp.write_text(json.dumps(layout, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            notes.append(f"The layout the model read from the picture is in {out.name}/{lp.name}. Edit it and pass --layout to adjust.")
        pal = pal or layout.get("palette") or (palette(image) if image else {})  # one theme: the first picture's colours
        page, q2, n2 = build_page(layout, names, page_size(image), formats, n)
        prefix = f"Picture {n}: " if len(images) > 1 else ""
        questions += [prefix + q for q in q2]
        notes += [prefix + x for x in n2]
        measures.update(page.pop("measures"))
        pages.append(page)
    menus = [v for p in pages for v in p["visuals"].values() if v["type"] == "pageNavigator"]
    if menus and len(pages) == 1:
        notes.append("The picture has a page menu, but a one-page report has nothing to switch to, so it's left out. Give "
                     "the other pages' pictures too (--image and --layout again) and the menu lists them.")

    qfile = out / "questions.md"
    if questions:
        qfile.write_text("# Questions before I can build this report\n\nAnswer in the mapping sheet or layout.json, "
                         "then run the same command again.\n\n" + "".join(f"{i}. {x}\n" for i, x in enumerate(questions, 1)),
                         encoding="utf-8")
        print(f"{len(questions)} question(s) before I can build it (also in {qfile}):")
        for i, x in enumerate(questions, 1):
            print(f"  {i}. {x}")
        return 2
    if qfile.exists():
        qfile.unlink()

    mapping_model.write(model, out / "model", name)
    theme = "midnight" if pal.get("dark") else "navy"
    spec = {"$comment": "Written by tools/image_report.py from a picture and a mapping sheet.", "name": name,
            "model": "model", "measureTable": mapping_model.MEASURE_TABLE, "theme": theme, "lang": "en",
            "measures": measures, "pages": pages}
    spec_path = out / "report.spec.json"
    spec_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "generate_pbir.py"), str(spec_path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        print(r.stdout + r.stderr)
        return r.returncode
    if pal:
        apply_palette(out / f"{name}.Report", theme, pal)
    for n in notes:
        print("note:", n)
    print(f"built: {out / (name + '.pbip')}  ·  {len(pages)} page(s), {sum(len(p['visuals']) for p in pages)} visuals  ·  "
          f"{len(model['tables'])} tables  ·  "
          f"{len(model['measures'])} KPIs  ·  {len(model['relationships'])} relationships")
    print("Open it in Power BI Desktop; File > Save as > .pbix gives you a single file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
