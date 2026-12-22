# Example 08 · from a picture: a dashboard image and a mapping sheet → a Power BI report

Give it **a picture of the dashboard you want** (a screenshot, a mock-up, a designer's PNG) and **a mapping sheet** that
says where your KPIs come from. It builds a Power BI project that is laid out like the picture, in the picture's colours,
with the semantic model and DAX taken from the sheet. When the sheet or the picture leaves something open, it **asks
instead of guessing** and builds nothing until it has the answer.

![Input picture next to the generated report's layout preview](compare.png)

Left: the input. Right: the generated report, drawn from its own PBIR files by `tools/preview_report.py` (boxes, types,
titles, theme colours; the numbers are placeholders because there is no Power BI engine here). The data-driven
rendering is Power BI Desktop's job: open the `.pbip` and you get the real numbers.

## The inputs

| File | What it is |
|---|---|
| `dashboard.png` | The picture. Drawn by `make_sample.py` from the real numbers in `examples/_data/outdoor-shop`, so the report can be checked against it |
| `mapping.xlsx` | The mapping sheet. **Tables**: Schema, Table, Column, Type, References, Source. **KPIs**: KPI, Table, Column, Aggregation, DAX, Format, Description |
| `layout.json` | What the picture shows, written by Claude Code looking at the picture (the `image-to-report` skill): every visual's type, box in % of the picture, title and KPI |

The mapping sheet in this example, in short:

| KPI | How | Format |
|---|---|---|
| Net Sales | sum of `Orders.Net Sales` | `$#,0` |
| Profit | DAX `[Net Sales] - SUM ( Orders[COGS] )` | `$#,0` |
| Margin % | DAX `DIVIDE ( [Profit], [Net Sales] )` | `0.0%` |
| Orders | distinct count of `Orders.Order ID` | `#,0` |
| Units | sum of `Orders.Quantity` | `#,0` |

`Orders.Store ID` references `Stores.Store ID` and `Orders.Product ID` references `Products.Product ID`: those become
relationships. Products and Stores leave Type blank, so the types are read from the CSVs named in Source.

## Run it

```bash
python tools/image_report.py --image examples/08-image-to-report/dashboard.png \
  --layout examples/08-image-to-report/layout.json --mapping examples/08-image-to-report/mapping.xlsx \
  --out out/image-report --name Outdoor-Sales
```

```
built: out/image-report/Outdoor-Sales.pbip  ·  11 visuals  ·  3 tables  ·  5 KPIs  ·  3 relationships
```

Open `Outdoor-Sales.pbip` in Power BI Desktop. **File > Save as** gives you a single `.pbix`.
(A `.pbix` can't be written directly: its model is a compressed binary. PBIP is the text form Power BI saves too.)

Without `--layout`, a vision model reads the picture, and the layout it read is saved as `layout.json` next to the
report so you can adjust it. Any model that accepts an image works; pick it with `--provider` (or `LAYOUT_PROVIDER`):

| `--provider` | What it talks to | Key |
|---|---|---|
| `anthropic` (default) | Claude, through the `anthropic` SDK | `ant auth login`, or `ANTHROPIC_API_KEY` |
| `openai` | any OpenAI-compatible chat endpoint: OpenAI, Azure OpenAI, and self-hosted servers such as vLLM, Ollama, LM Studio or LiteLLM (`--base-url`, `--model`) | `LAYOUT_API_KEY` or `OPENAI_API_KEY`; none for a local server |
| `cohere` | Cohere's v2 Chat API, the cloud or a private deployment (`--base-url`); default model `command-a-vision-07-2025` | `CO_API_KEY` |
| `module:function` | your own code: `function(image_bytes, media_type, prompt)` returns the model's text | yours |

```bash
# a self-hosted vision model, nothing leaves the network
python tools/image_report.py --image dashboard.png --mapping mapping.xlsx --out out/r \
  --provider openai --base-url http://gpu-box:8000/v1 --model Qwen/Qwen2.5-VL-7B-Instruct
```

The model has to **accept images** and **answer in JSON when asked**. Claude's answer is held to the layout schema by
the API; the others get the schema in the prompt, and an answer that isn't a layout stops the run with a clear message
instead of building something wrong. The `openai` and `cohere` providers use only Python's standard library, so an
air-gapped machine needs nothing extra. Everything else (the mapping sheet, the model, the report) uses no AI at all.

## What came out

- **Model**: Orders, Products, Stores from the CSVs (only the columns the sheet lists), a Calendar related to
  `Orders[Order Date]`, the relationships from References, and a `Metrics` table with the five KPIs, their DAX,
  formats and descriptions.
- **Report**: one 1280×720 page (the picture is 16:9). Title and subtitle, a Region dropdown, four KPI cards, an area
  chart of Net Sales by month, a donut by channel, bars by category (largest first) and a store table sorted by Net Sales.
  Each box lands where the picture had it, to the 8px grid.
- **Theme**: the base theme with the picture's colours: page `#F5F3EE`, cards `#FFFFFF`, text `#1F2A37`, series
  `#0E7C66` then `#E9A23B`, all measured from the pixels.
- **Cards**: each keeps the coloured strip it has in the picture (`accent` in the layout), and the caption is
  lighter than the number, as in the picture.
- **Donut**: Retail and Online in the picture's green and amber, named in the layout's `slices`.
- **Validation**: Microsoft's PBIR validator, 0 errors.

## When something is missing

Change one card in `layout.json` to a KPI the sheet doesn't have and run it again:

```
1 question(s) before I can build it (also in out/image-report/questions.md):
  1. Card 7 shows 'Customer Count', which isn't a KPI in the mapping sheet. Add it to the KPIs sheet, or tell me which KPI it is.
```

Exit code 2, nothing written. The same happens for a KPI with no column and no DAX, a column with no type and no file to
read it from, a reference to a column that isn't listed, DAX that uses a column or KPI that doesn't exist, a chart with
no axis, or a visual type it can't build.

## Pictures it didn't draw

This picture and its layout were made together. [The blind test](blind/README.md) runs three pictures the tool
never drew (two real Power BI captures and a dark dashboard), read by an agent that saw only the pictures: every data
visual found, every build 0 validator errors, boxes within one to two 8 px grid steps, and the questions it asked
were real gaps in the sheet.

## Several pages

Give one `--image` per page (and one `--layout` per picture when you have them). Each picture becomes a page, in the
order given, sharing one model and one theme (the first picture's colours). A page-navigation menu in a picture
(`nav` in the layout) becomes Power BI's page navigator, listing the report's pages, across or down as in the picture,
with the selected page's colour. A one-page report has no menu to show, so the tool drops it and says so.

```bash
python tools/image_report.py --image summary.png --layout summary.layout.json \
  --image stores.png --layout stores.layout.json --mapping mapping.xlsx --out out/r --name Sales
```

## Limits

- Visual types: card (with its coloured strip on the side the picture has it, and the comparison line under the
  number), line and area (several series, each in its colour, dashed where the picture is), bar, column, donut,
  scatter, table, dropdown slicer, button slicer, page menu, text, and coloured panels such as a dark side rail. Bars,
  dots and table numbers below zero can be red. A gauge or KPI visual becomes a card, a pie becomes a donut, and the
  tool says so. Anything else is a question.
- Tables keep data bars on a column (`bars`) and a trend line per row (`trend:KPI`). The trend line is a small SVG
  picture made by a DAX measure over the Calendar, the way the pilot reports draw sparklines; it needs a Calendar,
  and asks if there is none.
- Donut slices get the picture's colours one by one only when the picture names them (a legend or labels), because
  Power BI ties a slice colour to the category value. Unnamed slices take the picture's colours in the theme's order.
- Close, not pixel-identical: positions, sizes, types, titles and colours follow the picture; fonts and chart details
  (gridlines, data labels, legend placement) come from the theme.
- Checked here: model files, PBIR files, validator, layout preview. **Not checked here: how Power BI Desktop renders it**
  (needs Windows; `tools/render_check.ps1` captures it).
