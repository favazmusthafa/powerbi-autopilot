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

Without `--layout`, the Claude API reads the picture instead (`pip install anthropic`, then `ant auth login` or set
`ANTHROPIC_API_KEY`), and the layout it read is saved as `layout.json` next to the report so you can adjust it.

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
visual found, every build 0 validator errors, boxes within one to two 8 px grid steps, one honest question asked.

## Limits (v1)

- One picture is one page. For several pages, run it per picture for now.
- Visual types: card (with its coloured strip), line, area, bar, column, donut, scatter, table, dropdown slicer,
  button slicer, text, and coloured panels such as a dark side rail. A gauge or KPI visual becomes a card, a pie becomes
  a donut, and the tool says so. Anything else is a question.
- Close, not pixel-identical: positions, sizes, types, titles and colours follow the picture; fonts and chart details
  (gridlines, data labels, legend placement) come from the theme. The blind test lists what else doesn't carry over.
- Checked here: model files, PBIR files, validator, layout preview. **Not checked here: how Power BI Desktop renders it**
  (needs Windows; `tools/render_check.ps1` captures it).
