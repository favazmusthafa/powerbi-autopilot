"""Read a dashboard picture: its colours (always, with Pillow) and its layout (with Claude, if you have API access).

Two parts, on purpose:
- palette(): the background, text and chart colours, measured from the pixels. Deterministic, no AI, no key.
- read_layout(): which visuals sit where, what type each one is and which KPI it shows. That needs a vision model,
  and any will do: Claude, any OpenAI-compatible endpoint (self-hosted vLLM or Ollama included), Cohere, or a function
  of your own (see "which model reads it" below). In an agent such as Claude Code you don't need this at all: the
  image-to-report skill has the agent look at the picture and write the same layout.json itself.

The layout is the small JSON that tools/image_report.py takes (boxes in % of the picture, so any image size works):

  {"title": "Sales overview", "page": "Summary",   # page: the page's name in the report (its tab)
   "visuals": [{"type": "card", "kpi": "Net Sales", "box": [2, 12, 23, 14], "accent": "#0E7C66",
                "sub_kpi": "YoY", "sub_label": "YoY", "negative_color": "#E34948"},   # "YoY ▲0.4%" under the number
               {"type": "line", "kpi": ["Net Sales", "Sales LY"], "by": "Calendar.Month", "title": "Monthly sales",
                "colors": ["#2A78D6", "#94A3B8"], "dashed": ["Sales LY"], "box": [...]},
               {"type": "bar" | "column" | "area" | "donut", "kpi": "...", "by": "Table.Column", "box": [...],
                "negative_color": "#E34948",    # bars below zero in red (also scatter dots, table KPI cells)
                "slices": {"Retail": "#0E7C66", "Online": "#E9A23B"}},   # a colour per labelled slice or bar
               {"type": "table", "columns": ["Table.Column", "KPI", "trend:KPI", ...], "bars": ["KPI"], "box": [...]},
                                                 # trend:KPI = a sparkline column; bars = data bars behind those numbers
               {"type": "nav", "color": "#FFFFFF", "selected_color": "#2A78D6", "box": [...]},   # the page menu
               {"type": "scatter", "by": "Table.Column", "kpi": ["across", "up", "size (optional)"], "box": [...]},
               {"type": "slicer" | "buttons", "field": "Table.Column", "box": [...]},
               {"type": "text", "text": "Sales overview", "box": [...], "color": "#FFFFFF (optional)"},
               {"type": "panel", "color": "#0F172A", "box": [...]}]}   # a coloured area behind visuals, e.g. a side rail

  python tools/image_layout.py dashboard.png --mapping mapping.xlsx > layout.json                      # Claude
  python tools/image_layout.py dashboard.png --mapping mapping.xlsx --provider cohere > layout.json    # CO_API_KEY
  python tools/image_layout.py dashboard.png --mapping mapping.xlsx --provider openai \
      --base-url http://localhost:8000/v1 --model Qwen/Qwen2.5-VL-7B-Instruct > layout.json            # self-hosted
  python tools/image_layout.py dashboard.png --palette-only
"""
from __future__ import annotations

import argparse
import base64
import colorsys
import importlib
import json
import os
import re
import sys
from pathlib import Path

TYPES = ["card", "line", "area", "bar", "column", "donut", "scatter", "table", "slicer", "buttons", "text", "panel", "nav"]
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
        "page": {"type": "string"},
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
                "accent_side": {"type": "string"},
                "color": {"type": "string"},
                "sub_kpi": {"type": "string"},
                "sub_label": {"type": "string"},
                "negative_color": {"type": "string"},
                "colors": {"type": "array", "items": {"type": "string"}},
                "dashed": {"type": "array", "items": {"type": "string"}},
                "bars": {"type": "array", "items": {"type": "string"}},
                "selected_color": {"type": "string"},
                "slices": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["label", "color"],
                                                      "properties": {"label": {"type": "string"}, "color": {"type": "string"}}}}}}}}}

PROMPT = """You are looking at a picture of a business dashboard. Describe its layout so it can be rebuilt in Power BI.

Return every visual on the page, top to bottom, left to right:
- type: one of card, line, area, bar (horizontal bars), column (vertical bars), donut (also pies), scatter, table,
  slicer (a dropdown), buttons (a row of buttons that filter), text, panel (a coloured area), nav (a page menu).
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
- sub_kpi, sub_label: for cards with a small comparison under the number (e.g. "YoY ▲0.4%"): the KPI it shows and the
  words before it ("YoY"). If it turns red when negative, give that red as negative_color.
- colors: for charts, each series' colour as #RRGGBB, in the order of kpi. dashed: the KPIs drawn as dashed lines.
- negative_color: for bars, scatter dots or table numbers drawn in another colour (usually red) when below zero.
- tables: a column of small trend lines is "trend:KPI" in columns; KPI columns with bars behind the numbers go in bars.
- slices: for donuts (or bars) whose slices are labelled in the picture, each label's colour, e.g. [{{"label": "Retail", "color": "#0E7C66"}}].
- nav: a page menu (a list of page names), with its text color and selected_color (the highlighted page's colour).
- page: the page's own name if the menu shows it (e.g. "Summary"); otherwise leave it out.
- for scatter: by = the field each dot stands for, kpi = [across, up] (and a third for dot size if dots differ in size).
Use the exact names from the lists. If the picture shows a number or a field that isn't in the lists, write the label as
printed instead; it will be asked about, not guessed.

KPIs: {kpis}
Fields: {fields}"""


# ---- which model reads it -----------------------------------------------------------------------------------------
# Any model that accepts an image and answers in text works. Pick one with --provider (or LAYOUT_PROVIDER):
#   anthropic            Claude through the anthropic SDK (pip install anthropic; ant auth login or ANTHROPIC_API_KEY)
#   openai               any OpenAI-compatible chat endpoint: OpenAI, Azure OpenAI, vLLM, Ollama, LM Studio, TGI, LiteLLM,
#                        Cohere's compatibility API... (--base-url, --model; key in LAYOUT_API_KEY or OPENAI_API_KEY, none for local)
#   cohere               Cohere's own v2 Chat API, cloud or a private deployment (--base-url); key in CO_API_KEY
#   module:function      your own code: function(image_bytes, media_type, prompt) -> the model's text answer
# The two HTTP providers use only the standard library, so nothing extra is installed on an air-gapped machine.

def _post(url: str, body: dict, key: str | None) -> dict:
    import urllib.error
    import urllib.request
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        sys.exit(f"{url} answered {e.code}: {e.read().decode('utf-8', 'replace')[:500]}")
    except urllib.error.URLError as e:
        sys.exit(f"Couldn't reach {url}: {e.reason}")


def _anthropic(data: bytes, kind: str, prompt: str, model: str | None, base_url: str | None) -> str:
    try:
        import anthropic
    except ImportError:
        sys.exit("--provider anthropic needs: pip install anthropic, then ant auth login (or set ANTHROPIC_API_KEY). "
                 "Or pick another provider, or use the image-to-report skill in Claude Code.")
    client = anthropic.Anthropic(**({"base_url": base_url} if base_url else {}))
    response = client.beta.messages.create(
        model=model or MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the request is declined, the server retries on a fallback model
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.standard_b64encode(data).decode()}},
            {"type": "text", "text": prompt}]}],
    )
    if response.stop_reason != "end_turn":
        sys.exit(f"Claude couldn't read the picture (stop reason: {response.stop_reason}). Try again, or write layout.json by hand.")
    return next(b.text for b in reversed(response.content) if b.type == "text")


def _image_url_message(data: bytes, kind: str, prompt: str) -> list[dict]:
    uri = f"data:{kind};base64,{base64.standard_b64encode(data).decode()}"
    return [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": uri}}]}]


def _openai(data: bytes, kind: str, prompt: str, model: str | None, base_url: str | None) -> str:
    if not model:
        sys.exit("--provider openai needs --model (or LAYOUT_MODEL): the name of a model that accepts images")
    base = (base_url or "https://api.openai.com/v1").rstrip("/")
    r = _post(f"{base}/chat/completions", {"model": model, "messages": _image_url_message(data, kind, prompt)},
              os.environ.get("LAYOUT_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    return r["choices"][0]["message"]["content"]


def _cohere(data: bytes, kind: str, prompt: str, model: str | None, base_url: str | None) -> str:
    base = (base_url or "https://api.cohere.com").rstrip("/")
    r = _post(f"{base}/v2/chat", {"model": model or "command-a-vision-07-2025", "messages": _image_url_message(data, kind, prompt)},
              os.environ.get("LAYOUT_API_KEY") or os.environ.get("CO_API_KEY"))
    return "".join(c.get("text", "") for c in r["message"]["content"])


def parse_layout(text: str) -> dict:
    """The model's answer → layout dict. Takes the outermost {...} (models wrap JSON in prose or code fences) and checks
    its shape, so a bad answer stops here instead of building something wrong."""
    a, b = text.find("{"), text.rfind("}")
    try:
        layout = json.loads(text[a:b + 1]) if 0 <= a < b else None
    except ValueError:
        layout = None
    ok = isinstance(layout, dict) and isinstance(layout.get("visuals"), list) and all(
        isinstance(v, dict) and v.get("type") and isinstance(v.get("box"), list) and len(v["box"]) == 4 for v in layout["visuals"])
    if not ok:
        sys.exit("The model's answer isn't a layout (a JSON object with visuals, each with a type and a 4-number box). "
                 f"It started: {text[:300]!r}. Try a stronger vision model, or write layout.json by hand.")
    return layout


def read_layout(image: Path, kpis: list[str], fields: list[str], provider: str | None = None,
                model: str | None = None, base_url: str | None = None) -> dict:
    """Ask a vision model to read the picture into the layout JSON (provider: see the list above)."""
    provider = provider or os.environ.get("LAYOUT_PROVIDER", "anthropic")
    model = model or os.environ.get("LAYOUT_MODEL")
    base_url = base_url or os.environ.get("LAYOUT_BASE_URL")
    media = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
    kind = media.get(image.suffix.lower())
    if not kind:
        sys.exit(f"{image.name}: use a PNG, JPG, WEBP or GIF picture")
    prompt = PROMPT.format(kpis=", ".join(kpis) or "(none)", fields=", ".join(fields) or "(none)")
    if provider != "anthropic":  # no schema-constrained output here: ask for it in words, then check it (parse_layout)
        prompt += "\n\nAnswer with only one JSON object that follows this JSON Schema:\n" + json.dumps(SCHEMA)
    data = image.read_bytes()
    readers = {"anthropic": _anthropic, "openai": _openai, "cohere": _cohere}
    if provider in readers:
        text = readers[provider](data, kind, prompt, model, base_url)
    elif re.fullmatch(r"[\w.]+:\w+", provider):  # your own function, e.g. my_models:read_picture
        module, func = provider.split(":")
        text = getattr(importlib.import_module(module), func)(data, kind, prompt)
    else:
        sys.exit(f"Unknown provider '{provider}': use anthropic, openai, cohere or module:function")
    return parse_layout(text)


def add_model_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--provider", help="anthropic (default), openai, cohere or module:function; or set LAYOUT_PROVIDER")
    ap.add_argument("--model", help="the model's name at that provider (or LAYOUT_MODEL)")
    ap.add_argument("--base-url", help="the endpoint, for self-hosted or private deployments (or LAYOUT_BASE_URL)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("--mapping", help="mapping sheet, so the visuals are matched to your KPI and field names")
    ap.add_argument("--palette-only", action="store_true", help="only measure the colours (no API call)")
    add_model_args(ap)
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
    layout = read_layout(image, kpis, flds, a.provider, a.model, a.base_url)
    layout["palette"] = pal
    print(json.dumps(layout, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
