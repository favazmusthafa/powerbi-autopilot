"""Mapping sheet → semantic model (TMDL), with a list of questions for anything the sheet doesn't say.

The mapping sheet is the person's own description of their data and KPIs. Two tabs (an .xlsx with sheets named
"Tables" and "KPIs", or a folder with tables.csv and kpis.csv):

  Tables: Schema | Table | Column | Type | References | Source
    Type        text · whole number · decimal · date · true/false   (blank: read from the CSV in Source, else asked)
    References  the lookup column this one points at, e.g. "Products.Product ID"   → a many-to-one relationship
    Source      per table, on any of its rows: a CSV file name (read from the folder next to the sheet),
                or blank with a Schema → SQL Server table (Server and Database are model parameters),
                or blank with no Schema → an empty table with the right columns (the report opens; point it at data later)

  KPIs:   KPI | Table | Column | Aggregation | DAX | Format | Description
    Aggregation sum · average · count · distinct count · min · max · rows      (or write the DAX yourself)
    Format      a Power BI format string, e.g. #,0  ·  $#,0.0  ·  0.0%         (blank: #,0)

Nothing is guessed. A KPI with no column and no DAX, a column with no type and no file to read it from, a reference to a
column that isn't listed: each becomes a question, and no model is written until the sheet answers it.

  python tools/mapping_model.py mapping.xlsx --name Sales --out out/sales-model
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_pbir import dax_refs  # noqa: E402
from new_model import M_TYPE as M_STEP, calendar_tmdl, columns_of, from_csv, q, table_tmdl  # noqa: E402

TYPES = {"text": "string", "string": "string", "varchar": "string", "nvarchar": "string", "char": "string",
         "whole number": "int64", "integer": "int64", "int": "int64", "int64": "int64", "bigint": "int64",
         "decimal": "double", "decimal number": "double", "number": "double", "double": "double", "float": "double",
         "numeric": "double", "money": "double", "currency": "double",
         "date": "dateTime", "datetime": "dateTime", "date/time": "dateTime", "timestamp": "dateTime",
         "true/false": "boolean", "bool": "boolean", "boolean": "boolean", "bit": "boolean"}
AGG = {"sum": "SUM", "average": "AVERAGE", "avg": "AVERAGE", "mean": "AVERAGE", "count": "COUNT",
       "distinct count": "DISTINCTCOUNT", "distinctcount": "DISTINCTCOUNT", "count distinct": "DISTINCTCOUNT",
       "min": "MIN", "minimum": "MIN", "max": "MAX", "maximum": "MAX"}
ROWS = {"rows", "count rows", "row count", "countrows"}
MEASURE_TABLE = "Metrics"


def _norm(row: dict) -> dict:
    return {str(k).strip().lower(): ("" if v is None else str(v).strip()) for k, v in row.items() if k is not None}


def read_sheet(path: Path) -> tuple[list[dict], list[dict]]:
    """(tables rows, kpi rows), header names case-insensitive."""
    if path.is_dir():
        def rows(name):
            f = next((p for p in path.iterdir() if p.name.lower() == name), None)
            if not f:
                sys.exit(f"{path}: {name} not found (a mapping folder holds tables.csv and kpis.csv)")
            with open(f, encoding="utf-8-sig", newline="") as fh:
                return [_norm(r) for r in csv.DictReader(fh)]
        return rows("tables.csv"), rows("kpis.csv")
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    sheets = {ws.title.strip().lower(): ws for ws in wb.worksheets}

    def rows(name):
        ws = sheets.get(name)
        if ws is None:
            sys.exit(f"{path.name}: no sheet named '{name.title()}' (sheets: {', '.join(wb.sheetnames)})")
        it = ws.iter_rows(values_only=True)
        head = [str(h).strip() if h is not None else "" for h in next(it, [])]
        return [_norm(dict(zip(head, r))) for r in it if any(v not in (None, "") for v in r)]
    return rows("tables"), rows("kpis")


def build(path: Path) -> tuple[dict, list[str], list[str]]:
    """Read the sheet. Returns (model, questions, notes). The model is only usable when questions is empty."""
    trows, krows = read_sheet(path)
    base = path if path.is_dir() else path.parent
    questions, notes = [], []
    tables: dict[str, dict] = {}
    for r in trows:
        t, c = r.get("table", ""), r.get("column", "")
        if not t or not c:
            continue
        info = tables.setdefault(t, {"schema": "", "source": "", "columns": [], "refs": []})
        info["schema"] = info["schema"] or r.get("schema", "")
        info["source"] = info["source"] or r.get("source", "")
        info["columns"].append([c, r.get("type", "")])
        if r.get("references"):
            info["refs"].append((c, r["references"]))
    if not tables:
        questions.append("The Tables sheet lists no columns. Which tables and columns hold the data?")

    # types: the sheet first, then the CSV file named in Source, else ask
    params, source_dir = [], None
    for t, info in tables.items():
        src = info["source"]
        sniffed = {}
        if src.lower().endswith(".csv"):
            f = (base / src)
            if f.exists():
                header, rows, _ = from_csv(f, 2000)
                sniffed = dict(columns_of(header, rows))
                missing = [c for c, _ in info["columns"] if c not in sniffed]
                if missing:
                    questions.append(f"{t}: {src} has no column {', '.join(missing)}. Is the name in the sheet right?")
            elif any(not ty for _, ty in info["columns"]):
                questions.append(f"{t}: the file {src} isn't next to the mapping sheet, so I can't read the column types. "
                                 "Add the file, or fill the Type column.")
        for col in info["columns"]:
            c, ty = col
            if ty:
                if ty.lower() not in TYPES:
                    questions.append(f"{t}.{c}: type '{ty}' isn't one I know. Use text, whole number, decimal, date or true/false.")
                    col[1] = "string"
                else:
                    col[1] = TYPES[ty.lower()]
            elif c in sniffed:
                col[1] = sniffed[c]
            else:
                questions.append(f"{t}.{c}: what type is this column (text, whole number, decimal, date or true/false)?")
                col[1] = "string"
        if src.lower().endswith(".csv"):
            folder = (base / src).resolve().parent
            source_dir = source_dir or folder  # every CSV is read relative to one folder: the first table's
            rel = os.path.relpath(folder / Path(src).name, source_dir).replace("/", "\\")
            info["m"] = source_m(info["columns"], rel=rel)
            params.append(("SourcePath", str(source_dir)))
        elif info["schema"]:
            info["m"] = source_m(info["columns"], schema=info["schema"], item=t)
            params += [("Server", "localhost"), ("Database", "Database")]
        else:
            types = ", ".join(f"{mq(c)} = {M_TYPE[ty]}" for c, ty in info["columns"])
            info["m"] = " " * 16 + f"#table(type table [{types}], {{}})"
            notes.append(f"{t} has no Source or Schema, so it starts empty. The report opens; point the table at your data in Power BI.")

    cols = {(t, c): ty for t, info in tables.items() for c, ty in info["columns"]}
    rels = []
    for t, info in tables.items():
        for c, ref in info["refs"]:
            rt, _, rc = ref.replace("[", ".").replace("]", "").partition(".")
            rt, rc = rt.strip().strip("'"), rc.strip()
            if (rt, rc) not in cols:
                questions.append(f"{t}.{c} references {ref}, which isn't in the Tables sheet. Which table and column did you mean?")
                continue
            rels.append((re.sub(r"\W", "", f"{t}_{rt}_{c}"), f"{q(t)}.{q(c)}", f"{q(rt)}.{q(rc)}"))

    # a Calendar over the first date column of each table: "by month" in a picture needs it
    dated = {t: next((c for c, ty in info["columns"] if ty == "dateTime"), None) for t, info in tables.items()}
    calendar = any(dated.values())
    if calendar:
        rels += [(re.sub(r"\W", "", f"{t}_Calendar"), f"{q(t)}.{q(c)}", "Calendar.Date") for t, c in dated.items() if c]

    measures = []
    names = set()
    for r in krows:
        name = r.get("kpi", "")
        if not name:
            continue
        if name in names:
            questions.append(f"KPI '{name}' is listed twice. Which definition is right?")
            continue
        names.add(name)
        fmt = r.get("format") or "#,0"
        dax = r.get("dax", "")
        agg = r.get("aggregation", "").lower()
        t, c = r.get("table", ""), r.get("column", "")
        if not dax:
            if agg in ROWS and t:
                if t not in tables:
                    questions.append(f"KPI '{name}': table '{t}' isn't in the Tables sheet. Which table should it count?")
                    continue
                dax = f"COUNTROWS ( {q(t)} )"
            elif not (t and c and agg):
                missing = [w for w, v in (("table", t), ("column", c), ("aggregation", agg)) if not v]
                questions.append(f"KPI '{name}': how is it calculated? The sheet has no DAX and no {', '.join(missing)}.")
                continue
            elif agg not in AGG:
                questions.append(f"KPI '{name}': aggregation '{r.get('aggregation')}' isn't one I know "
                                 "(sum, average, count, distinct count, min, max, rows). Or write the DAX.")
                continue
            elif (t, c) not in cols:
                questions.append(f"KPI '{name}': {t}.{c} isn't in the Tables sheet. Which column holds it?")
                continue
            else:
                dax = f"{AGG[agg]} ( {q(t)}[{c}] )"
        measures.append({"name": name, "expr": dax, "format": fmt, "description": r.get("description", "")})
    # DAX written by hand must point at real columns and KPIs (the validator can't see this; Desktop shows a broken visual)
    known_cols = {f"{t}.{c}" for t, c in cols} | ({f"Calendar.{c}" for c in CAL_COLS} if calendar else set())
    for m in measures:
        used_cols, used_meas = dax_refs(m["expr"])
        for ref in sorted(used_cols - known_cols):
            questions.append(f"KPI '{m['name']}': its DAX uses {ref}, which isn't in the Tables sheet.")
        for ref in sorted(used_meas - names):
            questions.append(f"KPI '{m['name']}': its DAX uses [{ref}], which isn't a KPI in the sheet.")
    if not measures and not questions:
        questions.append("The KPIs sheet is empty. Which numbers should the report show?")
    model = {"tables": tables, "relationships": rels, "measures": measures, "calendar": calendar,
             "params": list(dict.fromkeys(params))}
    return model, questions, notes


def source_m(cols: list, rel: str = "", schema: str = "", item: str = "") -> str:
    """Read the CSV (rel) or the SQL Server table (schema.item), keep only the columns the sheet lists (the source can
    hold more), and set the sheet's types."""
    i = " " * 16
    names = ", ".join(f'"{c}"' for c, _ in cols)
    types = ", ".join(f'{{"{c}", {M_STEP[t]}}}' for c, t in cols)
    if rel:
        read = [f'Source = Csv.Document(File.Contents(SourcePath & "\\{rel}"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
                "Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),"]
    else:
        read = [f'Promoted = Sql.Database(Server, Database){{[Schema = "{schema}", Item = "{item}"]}}[Data],']
    steps = read + [f"Selected = Table.SelectColumns(Promoted, {{{names}}}),",
                    f'Typed = Table.TransformColumnTypes(Selected, {{{types}}}, "en-US")']
    return f"{i}let\n" + "\n".join(f"{i}    {x}" for x in steps) + f"\n{i}in\n{i}    Typed"


def mq(name: str) -> str:
    """An M record field name: bare when it is an identifier, #"..." otherwise."""
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else '#"' + name.replace('"', '""') + '"'


M_TYPE = {"string": "text", "int64": "Int64.Type", "double": "number", "dateTime": "datetime", "boolean": "logical"}
CAL_COLS = ("Date", "Year", "Month No", "Month", "Quarter", "Week Start")


def fields(model: dict) -> list[str]:
    """Every field a visual can use: Table.Column for data and Calendar columns."""
    out = [f"{t}.{c}" for t, info in model["tables"].items() for c, _ in info["columns"]]
    return out + ([f"Calendar.{c}" for c in CAL_COLS if c != "Month No"] if model["calendar"] else [])


def write(model: dict, out: Path, name: str) -> None:
    """Write the TMDL folder (database, model, tables, relationships, parameters) for generate_pbir.py."""
    tdir = out / "tables"
    tdir.mkdir(parents=True, exist_ok=True)
    for f in tdir.glob("*.tmdl"):
        f.unlink()
    names = list(model["tables"]) + (["Calendar"] if model["calendar"] else []) + [MEASURE_TABLE]
    (out / "database.tmdl").write_text("database\n\tcompatibilityLevel: 1601\n\tcompatibilityMode: powerBI\n", encoding="utf-8")
    (out / "model.tmdl").write_text(
        f"/// {name}: built by tools/mapping_model.py from the mapping sheet. Edit freely.\n"
        "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tdiscourageImplicitMeasures\n"
        "\tsourceQueryCulture: en-US\n\tdataAccessOptions\n\t\tlegacyRedirects\n\t\treturnErrorValuesAsNull\n\n"
        "annotation __PBI_TimeIntelligenceEnabled = 0\n\n" + "".join(f"ref table {q(t)}\n" for t in names), encoding="utf-8")
    ex = out / "expressions.tmdl"
    if model["params"]:
        ex.write_text("".join(
            f'expression {k} = "{v}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n\n'
            for k, v in model["params"]), encoding="utf-8")
    elif ex.exists():
        ex.unlink()
    (out / "relationships.tmdl").write_text("".join(
        f"relationship {n}\n\tfromColumn: {a}\n\ttoColumn: {b}\n\n" for n, a, b in model["relationships"]), encoding="utf-8")
    for t, info in model["tables"].items():
        (tdir / f"{t}.tmdl").write_text(table_tmdl(t, info["columns"], info["m"]), encoding="utf-8")
    if model["calendar"]:
        (tdir / "Calendar.tmdl").write_text(calendar_tmdl(), encoding="utf-8")
    lines = ["/// Every KPI from the mapping sheet.", f"table {MEASURE_TABLE}\n"]
    for m in model["measures"]:
        if m["description"]:
            lines.append(f"\t/// {m['description']}")
        lines += [f"\tmeasure {q(m['name'])} = {m['expr']}", f"\t\tformatString: {m['format']}", ""]
    lines += ["\tcolumn _\n\t\tisHidden\n\t\tisNameInferred\n\t\tsourceColumn: [_]\n",
              f"\tpartition {MEASURE_TABLE} = calculated\n\t\tmode: import\n\t\tsource = ROW ( \"_\", BLANK () )\n"]
    (tdir / f"{MEASURE_TABLE}.tmdl").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mapping", help="mapping .xlsx (sheets Tables, KPIs) or a folder with tables.csv and kpis.csv")
    ap.add_argument("--name", default="Report")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    model, questions, notes = build(Path(a.mapping).resolve())
    for n in notes:
        print("note:", n)
    if questions:
        print("The mapping sheet needs answers first:")
        for qn in questions:
            print("  -", qn)
        sys.exit(2)
    write(model, Path(a.out), a.name)
    print(f"model: {len(model['tables'])} tables, {len(model['relationships'])} relationships, {len(model['measures'])} KPIs → {a.out}")


if __name__ == "__main__":
    main()
