"""Read a dashboard picture: its colours (always, with Pillow) and its layout (with Claude, if you have API access).

Two parts, on purpose:
- palette(): the background, text and chart colours, measured from the pixels. Deterministic, no AI, no key.
- read_layout(): which visuals sit where, what type each one is and which KPI it shows. That needs a vision model.
  From Claude Code you don't need this: the image-to-report skill has the agent look at the picture and write the
  same layout.json itself. From a plain terminal it calls the Claude API (`pip install anthropic`, then
  `ant auth login`, or set ANTHROPIC_API_KEY).

The layout is the small JSON that tools/image_report.py takes (boxes in % of the picture, so any image size works):

  {"title": "Sales overview",
   "visuals": [{"type": "card", "kpi": "Net Sales", "box": [2, 12, 23, 14], "accent": "#0E7C66"},
               {"type": "line", "kpi": ["Net Sales"], "by": "Calendar.Month", "title": "Monthly sales", "box": [...]},
               {"type": "bar" | "column" | "area" | "donut", "kpi": "...", "by": "Table.Column", "box": [...]},
               {"type": "table", "columns": ["Table.Column", "KPI", ...], "box": [...]},
               {"type": "scatter", "by": "Table.Column", "kpi": ["across", "up", "size (optional)"], "box": [...]},
               {"type": "slicer" | "buttons", "field": "Table.Column", "box": [...]},
               {"type": "text", "text": "Sales overview", "box": [...], "color": "#FFFFFF (optional)"},
               {"type": "panel", "color": "#0F172A", "box": [...]}]}   # a coloured area behind visuals, e.g. a side rail

  python tools/image_layout.py dashboard.png --mapping mapping.xlsx > layout.json
  python tools/image_layout.py dashboard.png --palette-only
"""
from __future__ import annotations

import argparse
import base64
import colorsys
import json
import sys
from pathlib import Path

TYPES = ["card", "line", "area", "bar", "column", "donut", "scatter", "table", "slicer", "buttons", "text", "panel"]
MODEL = "claude-opus-5-6"


# ---- colours ------------------------------------------------------------------------------------------------------

def _hex(c) -> str:
    return "#{:02X}{:02X}{:02X}".format(*c[:3])


def _lum(c) -> float:
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def _dist(a, b) -> float:
    return sum((x - y) ** 2 for x, y in zip(a[:3], b[:3])) ** 0.5


def palette(image: Path) -> dict:
    """{"background", "surface", "ink", "dark", "colors": [chart colours, most used first]} from the pixels.

    Counted on exact pixels (nearest-neighbour resize: no blended colours). The page background is the colour of the
    picture's edge; the card surface is the most used other neutral; the ink is the colour that contrasts most with the
    page; chart colours are the saturated ones, merged when they are close.
    """
    from PIL import Image
    im = Image.open(image).convert("RGB")
    im = im.resize((max(1, im.width * 400 // max(im.size)), max(1, im.height * 400 // max(im.size))), Image.Resampling.NEAREST)
    counts = sorted(im.getcolors(im.width * im.height), reverse=True)
    total = sum(n for n, _ in counts)
    w, h = im.size
    edge = [im.getpixel((x, y)) for x in range(w) for y in (0, h - 1)] + [im.getpixel((x, y)) for y in range(h) for x in (0, w - 1)]
    bg = max(set(edge), key=edge.count)
    dark = _lum(bg) < 0.45
    sat = lambda c: colorsys.rgb_to_hsv(*[x / 255 for x in c])[1]  # noqa: E731
    # neutral enough: slate and navy greys count (saturation up to ~0.55), chart colours don't
    surface = next((c for n, c in counts if sat(c) < 0.55 and _dist(c, bg) > 6 and n / total > 0.02), bg)
    # ink: the average of the strongly contrasting neutral pixels (text is anti-aliased, so no single colour wins)
    far = [(n, c) for n, c in counts if sat(c) < 0.55 and abs(_lum(c) - _lum(bg)) > 0.55]
    weight = sum(n for n, _ in far)
    ink = tuple(round(sum(n * c[i] for n, c in far) / weight) for i in range(3)) if weight else ((255,) * 3 if dark else (0,) * 3)
    clusters: list[list] = []  # [colour, pixel count]
    for n, c in counts:
        h_, s, v = colorsys.rgb_to_hsv(*[x / 255 for x in c])
        if s < 0.4 or v < 0.35 or _dist(c, ink) < 60:
            continue
        near = next((k for k in clusters if _dist(c, k[0]) < 60), None)
        if near:
            near[1] += n
        else:
            clusters.append([c, n])
    colors = [c for c, n in sorted(clusters, key=lambda k: -k[1]) if n / total > 0.0005]
    return {"background": _hex(bg), "surface": _hex(surface), "ink": _hex(ink), "dark": dark,
            "colors": [_hex(c) for c in colors[:8]]}


# ---- layout (vision) ----------------------------------------------------------------------------------------------

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["title", "visuals"],
    "properties": {
        "title": {"type": "string"},
        "visuals": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["type", "box", "title"],
            "properties": {
                "type": {"type": "string", "enum": TYPES},
                "box": {"type": "array", "items": {"type": "number"}},
                "title": {"type": "string"},
                "kpi": {"type": "array", "items": {"type": "string"}},
                "by": {"type": "string"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "field": {"type": "string"},
                "text": {"type": "string"},
                "accent": {"type": "string"},
                "color": {"type": "string"}}}}}}

PROMPT = """You are looking at a picture of a business dashboard. Describe its layout so it can be rebuilt in Power BI.

Return every visual on the page, top to bottom, left to right:
- type: one of card, line, area, bar (horizontal bars), column (vertical bars), donut (also pies), scatter, table,
  slicer (a dropdown), buttons (a row of buttons that filter), text.
  A big number with a label is a card. The page heading is text. Use the closest type for anything else.
- box: [x, y, width, height] as percentages (0-100) of the whole picture's width and height. Be precise: these place the visual.
- title: the visual's title as printed (empty string if none).
- kpi: the KPI names the visual shows, chosen from the KPI list below. Cards have one; charts can have several.
- by: the field on the chart's axis or legend (e.g. months, categories), chosen from the field list below.
- columns: for tables, the fields and KPIs in column order.
- field: for slicers, the field it filters.
- text: for text, the words.
- panel: a coloured area other visuals sit on (a dark side rail, a header band): its box and "color" (#RRGGBB).
  Give text on a panel its "color" too, so it stays readable.
- accent: for cards with a coloured strip along one edge, that strip's colour as #RRGGBB (else leave it out).
- for scatter: by = the field each dot stands for, kpi = [across, up] (and a third for dot size if dots differ in size).
Use the exact names from the lists. If the picture shows a number or a field that isn't in the lists, write the label as
printed instead; it will be asked about, not guessed.

KPIs: {kpis}
Fields: {fields}"""


def read_layout(image: Path, kpis: list[str], fields: list[str]) -> dict:
    """Ask Claude to read the picture into the layout JSON. Needs `pip install anthropic` and API credentials."""
    try:
        import anthropic
    except ImportError:
        sys.exit("Reading a picture's layout needs the Claude API: pip install anthropic, then ant auth login "
                 "(or set ANTHROPIC_API_KEY). Or open the repo in Claude Code and use the image-to-report skill, "
                 "which needs neither.")
    media = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
    kind = media.get(image.suffix.lower())
    if not kind:
        sys.exit(f"{image.name}: use a PNG, JPG, WEBP or GIF picture")
    data = base64.standard_b64encode(image.read_bytes()).decode("utf-8")
    client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the request is declined, the server retries on a fallback model
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}},
            {"type": "text", "text": PROMPT.format(kpis=", ".join(kpis) or "(none)", fields=", ".join(fields) or "(none)")}]}],
    )
    if response.stop_reason != "end_turn":
        sys.exit(f"Claude couldn't read the picture (stop reason: {response.stop_reason}). Try again, or write layout.json by hand.")
    text = next(b.text for b in reversed(response.content) if b.type == "text")
    return json.loads(text)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("--mapping", help="mapping sheet, so the visuals are matched to your KPI and field names")
    ap.add_argument("--palette-only", action="store_true", help="only measure the colours (no API call)")
    a = ap.parse_args()
    image = Path(a.image)
    pal = palette(image)
    if a.palette_only:
        print(json.dumps(pal, indent=2))
        return
    kpis, flds = [], []
    if a.mapping:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from mapping_model import build, fields
        model, _, _ = build(Path(a.mapping).resolve())
        kpis, flds = [m["name"] for m in model["measures"]], fields(model)
    layout = read_layout(image, kpis, flds)
    layout["palette"] = pal
    print(json.dumps(layout, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
