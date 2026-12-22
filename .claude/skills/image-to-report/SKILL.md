---
name: image-to-report
description: Turn a picture of a dashboard (screenshot, mock-up, sketch) plus a KPI mapping sheet into a Power BI project that looks like the picture, with the model and DAX from the sheet. You read the picture yourself and write a small layout.json; tools/image_report.py does the rest and lists questions for anything missing. Use when the user gives an image of a report or dashboard and wants it built in Power BI.
---

# Picture + mapping sheet → Power BI report

You are the vision step. No API key is needed: look at the picture, write `layout.json`, run one command.
(Without an agent, `tools/image_report.py --provider ...` has a vision model of your choice do this step instead.)

## 1. Get the two inputs

- **The picture** (PNG/JPG). One picture = one page.
- **The mapping sheet**: an .xlsx with sheets `Tables` and `KPIs`, or a folder with `tables.csv` and `kpis.csv`.
  Columns and rules are in the docstring of `tools/mapping_model.py`; `examples/08-image-to-report/mapping.xlsx` is a filled one.
  If the user has none, show them that example and ask for theirs. Don't invent KPIs or DAX.

## 2. Read the sheet's names (no picture yet)

```bash
python -c "import sys; sys.path.insert(0,'tools'); import mapping_model as m; mo,q,_=m.build(__import__('pathlib').Path('<sheet>')); print([x['name'] for x in mo['measures']]); print(m.fields(mo)); print(q)"
```

If it prints questions, ask the user those first, in one message.

## 3. Look at the picture and write layout.json

Format: the docstring of `tools/image_layout.py`. Rules that matter:
- Every visual, top to bottom, left to right. `box` is `[x, y, width, height]` in **% of the picture**. Measure it:
  the Read tool shows you the image with its size; work out pixels, then divide. Precision here is what makes it look right.
- `type`: card, line, area (a line with a filled area), bar (horizontal), column (vertical), donut (also pies), scatter,
  table, slicer (dropdown), buttons (button slicer), text, panel (a coloured area such as a dark side rail, with `color`).
- Cards with a coloured strip: `accent` and `accent_side`. Text on a dark panel: its `color`.
- A page menu is a `nav` (with `color` and `selected_color`); name the page with `page`. For a report with several
  pages, write one layout per picture and pass them all: `--image a.png --layout a.json --image b.png --layout b.json`.
- Table sparklines: a `"trend:KPI"` column; data bars: `bars`. Labelled donut slices: `slices` (label → colour).
- A small comparison under a card's number ("YoY ▲0.4%"): `sub_kpi` and `sub_label`, plus `negative_color` if it turns red.
- Series colours: `colors` in the order of `kpi`; dashed lines: `dashed`. Red below zero (bars, dots, table cells): `negative_color`.
- Use the **exact** KPI and field names from step 2. A month axis is `Calendar.Month`.
- If the picture shows something the sheet doesn't have, write the label as printed. The tool will ask; you don't guess.

## 4. Build

```bash
python tools/image_report.py --image <picture> --layout <layout.json> --mapping <sheet> --out out/<name> --name <Name>
```

- **Exit 2** = questions (also in `out/<name>/questions.md`). Ask the user all of them in one message, update the sheet or
  layout with their answers, run again. Never answer them yourself.
- **Exit 0** = built. Then check it:
  - `powerbi-report-author validate out/<name>/<Name>.Report` → 0 errors.
  - `python tools/preview_report.py out/<name>/<Name>.Report out/<name>/compare.png --beside <picture>` and **look at it**.
    Fix any box that landed wrong in layout.json and rebuild.
- On Windows with Power BI Desktop, capture it for real (`tools/render_check.ps1`) before calling it done.

## 5. Tell the user

Where the `.pbip` is, that Power BI Desktop opens it and **File > Save as** makes a `.pbix`, what the preview showed,
and anything the tool noted (an empty table with no source, a visual type built as the closest one).
