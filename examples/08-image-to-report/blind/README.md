# Blind test: pictures the tool never drew, read by an agent that never saw the answers

Example 08's own picture and layout were made together, so they prove the plumbing but not the reading. Here:

- **Pictures** the tool had nothing to do with: two real Power BI Desktop captures already in this repo
  ([example 07's summary page](../../07-own-data/screenshots/summary-excel.png), [example 05's stores page](../../05-own-model/screenshots/stores.png)),
  and a dark dashboard drawn in a different style with matplotlib (`make_inputs.py`).
- **Layouts** (`*.layout.json`) written by a separate Claude Code agent that was given only the pictures, the
  `image-to-report` skill and the mapping sheet's KPI and field names. It did not see the drawing code or any other layout.
- **Mapping sheet** (`mapping.xlsx`): the outdoor-shop data with 11 KPIs (Sales, Sales LY, YoY, Target, Attainment,
  Target Gap, Profit, Margin, Orders, AOV, Units), written in the sheet as aggregations or DAX.

## Results

| Picture | Read | First build | Validator | Boxes vs the picture |
|---|---|---|---|---|
| Power BI summary page (light, dark rail) | 19 visuals: rail panel, 2 button slicers, 4 cards, line, 2 bars, table, texts | built | 0 errors | 8 of 8 data visuals; worst edge 16 px off, median 8 px |
| Power BI stores page (scatter, tables) | 14 visuals: scatter, 2 tables, 2 button slicers, texts | **stopped with 1 question**: the "Trend" column (a sparkline) isn't in the sheet. Answered by leaving it out; then built | 0 errors | 3 of 3; worst 16 px, median 8 px |
| Dark matplotlib dashboard | 9 visuals: 3 cards with top accent strips, column, 2-series line, donut, buttons, texts | built | 0 errors | 6 of 6; worst 4 px, median 4 px |

"Boxes vs the picture": each built data visual against where it really is (the pilots' layout template for the two
captures, the drawing code's coordinates for the dark one), the largest distance of any of its four edges. The page
grid is 8 px, so 8 px is one grid step.

![Power BI summary page](pbi-summary.compare.png)
![Power BI stores page](pbi-stores.compare.png)
![Dark dashboard](dark.compare.png)

Right-hand sides are layout previews drawn from the generated PBIR (`tools/preview_report.py`): positions, types,
titles and colours. Chart shapes and numbers there are placeholders; Power BI Desktop draws the real ones.

## What it doesn't carry over (known limits)

- **Text under a card's number** ("YoY ▲0.4%", "vs target ▼29.5K"): the layout has no field for it yet.
- **Colour that depends on the data**: red bars below zero, red negative YoY cells, red dots in the scatter.
- **Per-series colours**: the theme's colours follow how much of the picture each colour covers, so the dark
  picture's cyan line comes out violet (violet covers more of the picture).
- **Sparklines and data bars in tables**: asked about, then left out.
- **Page-navigation menus**: skipped; one picture is one page.
- **Fonts and chart details** (gridlines, data labels, legend place) come from the base theme.
- **The donut's KPI** in the dark picture isn't printed on it; the agent assumed Sales, which happens to be right.
