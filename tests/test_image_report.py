"""Picture + mapping sheet → report (tools/image_report.py). Run: python -m unittest discover -s tests"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "08-image-to-report"
sys.path.insert(0, str(ROOT / "tools"))

import image_layout  # noqa: E402
import mapping_model  # noqa: E402


def run_report(out: Path, mapping: Path, layout: Path = EX / "layout.json") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "tools" / "image_report.py"), "--image", str(EX / "dashboard.png"),
                           "--layout", str(layout), "--mapping", str(mapping), "--out", str(out), "--name", "T"],
                          capture_output=True, text=True, encoding="utf-8")


def write_csvs(folder: Path, tables: list[list[str]], kpis: list[list[str]]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in (("tables.csv", [["Schema", "Table", "Column", "Type", "References", "Source"]] + tables),
                       ("kpis.csv", [["KPI", "Table", "Column", "Aggregation", "DAX", "Format", "Description"]] + kpis)):
        (folder / name).write_text("\n".join(",".join(r) for r in rows) + "\n", encoding="utf-8")
    return folder


class MappingSheet(unittest.TestCase):
    def test_sample_sheet_becomes_a_model(self):
        model, questions, notes = mapping_model.build(EX / "mapping.xlsx")
        self.assertEqual(questions, [])
        self.assertEqual(set(model["tables"]), {"Orders", "Products", "Stores"})
        self.assertEqual([m["name"] for m in model["measures"]], ["Net Sales", "Profit", "Margin %", "Orders", "Units"])
        exprs = {m["name"]: m["expr"] for m in model["measures"]}
        self.assertEqual(exprs["Net Sales"], "SUM ( Orders[Net Sales] )")
        self.assertEqual(exprs["Orders"], "DISTINCTCOUNT ( Orders[Order ID] )")
        self.assertEqual(exprs["Margin %"], "DIVIDE ( [Profit], [Net Sales] )")  # written DAX is kept as written
        rels = {(a, b) for _, a, b in model["relationships"]}
        self.assertIn(("Orders.'Store ID'", "Stores.'Store ID'"), rels)
        self.assertIn(("Orders.'Order Date'", "Calendar.Date"), rels)
        # types left blank in the sheet are read from the CSV named in Source
        self.assertEqual(dict(model["tables"]["Products"]["columns"])["Category"], "string")

    def test_gaps_become_questions_not_guesses(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_csvs(Path(d) / "map",
                           [["", "Sales", "Amount", "decimal", "", ""], ["", "Sales", "Region", "", "", ""],
                            ["", "Sales", "Store", "text", "Stores.Store", ""]],
                           [["Revenue", "Sales", "Amount", "sum", "", "", ""], ["Visitors", "", "", "", "", "", ""],
                            ["Growth", "", "", "", "[Revenue] / [Last Year]", "", ""],
                            ["Avg", "Sales", "Price", "average", "", "", ""]])
            _, questions, _ = mapping_model.build(m)
            text = "\n".join(questions)
            self.assertIn("Sales.Region: what type", text)
            self.assertIn("references Stores.Store", text)
            self.assertIn("KPI 'Visitors': how is it calculated", text)
            self.assertIn("[Last Year]", text)
            self.assertIn("Sales.Price isn't in the Tables sheet", text)
            self.assertEqual(len(questions), 5)


    def test_sql_and_empty_sources(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_csvs(Path(d) / "map",
                           [["sales", "Fact", "Amount", "decimal", "", ""], ["sales", "Fact", "Region Key", "whole number", "Dim.Region Key", ""],
                            ["", "Dim", "Region Key", "whole number", "", ""], ["", "Dim", "Region", "text", "", ""]],
                           [["Revenue", "Fact", "Amount", "sum", "", "", ""], ["Deals", "Fact", "", "rows", "", "", ""]])
            model, questions, notes = mapping_model.build(m)
            self.assertEqual(questions, [])
            self.assertIn('Sql.Database(Server, Database){[Schema = "sales", Item = "Fact"]}', model["tables"]["Fact"]["m"])
            self.assertIn('Table.SelectColumns(Promoted, {"Amount", "Region Key"})', model["tables"]["Fact"]["m"])
            self.assertIn('#table(type table [#"Region Key" = Int64.Type, Region = text], {})', model["tables"]["Dim"]["m"])
            self.assertTrue(any("Dim has no Source" in n for n in notes))
            self.assertEqual(model["measures"][1]["expr"], "COUNTROWS ( Fact )")


class Picture(unittest.TestCase):
    def test_palette_is_measured_from_pixels(self):
        pal = image_layout.palette(EX / "dashboard.png")
        self.assertEqual(pal["background"], "#F5F3EE")
        self.assertEqual(pal["surface"], "#FFFFFF")
        self.assertEqual(pal["ink"], "#26313E")  # the average of the dark text pixels
        self.assertFalse(pal["dark"])
        self.assertEqual(pal["colors"][:2], ["#0E7C66", "#E9A23B"])

    def test_claude_api_request(self):
        """read_layout sends the picture and the sheet's names, asks for the layout schema, and parses the answer."""
        sent = {}

        class Messages:
            def create(self, **kw):
                sent.update(kw)
                block = types.SimpleNamespace(type="text", text=json.dumps({"title": "X", "visuals": []}))
                return types.SimpleNamespace(stop_reason="end_turn", content=[block])

        fake = types.ModuleType("anthropic")
        fake.Anthropic = lambda: types.SimpleNamespace(beta=types.SimpleNamespace(messages=Messages()))
        sys.modules["anthropic"] = fake
        try:
            layout = image_layout.read_layout(EX / "dashboard.png", ["Net Sales"], ["Stores.Region"])
        finally:
            del sys.modules["anthropic"]
        self.assertEqual(layout, {"title": "X", "visuals": []})
        content = sent["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "image")
        self.assertEqual(content[0]["source"]["media_type"], "image/png")
        self.assertIn("Net Sales", content[1]["text"])
        self.assertIn("Stores.Region", content[1]["text"])
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")


class Providers(unittest.TestCase):
    """Every provider sends the picture and the prompt the way its API expects, and the answer comes back as a layout.
    The HTTP ones talk to a local stand-in server here; no real model is called."""
    ANSWER = {"title": "X", "visuals": [{"type": "card", "kpi": "Net Sales", "box": [1, 2, 3, 4]}]}

    def setUp(self):
        import http.server
        import os
        import threading
        seen = self.seen = []
        answer = self.ANSWER

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, self.headers.get("Authorization"), body))
                text = "Here it is:\n```json\n" + json.dumps(answer) + "\n```"  # models wrap JSON; parse_layout copes
                out = ({"choices": [{"message": {"content": text}}]} if self.path.endswith("/chat/completions")
                       else {"message": {"content": [{"type": "text", "text": text}]}})
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {k: os.environ.get(k) for k in ("LAYOUT_API_KEY", "NO_PROXY", "no_proxy")}
        os.environ.update(LAYOUT_API_KEY="test-key", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")

    def tearDown(self):
        import os
        self.server.shutdown()
        self.server.server_close()
        for k, v in self.env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def check_request(self, path, body):
        self.assertEqual(self.seen[-1][0], path)
        self.assertEqual(self.seen[-1][1], "Bearer test-key")
        content = body["messages"][0]["content"]
        self.assertIn("Net Sales", content[0]["text"])
        self.assertIn("JSON Schema", content[0]["text"])  # no constrained output: the schema goes in the prompt
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_openai_compatible_endpoint(self):
        layout = image_layout.read_layout(EX / "dashboard.png", ["Net Sales"], [], "openai", "some-vision-model", self.base + "/v1")
        self.assertEqual(layout, self.ANSWER)
        body = self.seen[-1][2]
        self.assertEqual(body["model"], "some-vision-model")
        self.check_request("/v1/chat/completions", body)

    def test_cohere_v2_chat(self):
        layout = image_layout.read_layout(EX / "dashboard.png", ["Net Sales"], [], "cohere", None, self.base)
        self.assertEqual(layout, self.ANSWER)
        body = self.seen[-1][2]
        self.assertEqual(body["model"], "command-a-vision-07-2025")
        self.check_request("/v2/chat", body)

    def test_your_own_function(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "my_reader.py").write_text(
                "import json\ndef read(data, kind, prompt):\n"
                "    assert data[:4] == b'\\x89PNG' and kind == 'image/png' and 'Net Sales' in prompt\n"
                f"    return json.dumps({self.ANSWER!r})\n", encoding="utf-8")
            sys.path.insert(0, d)
            try:
                layout = image_layout.read_layout(EX / "dashboard.png", ["Net Sales"], [], "my_reader:read")
            finally:
                sys.path.remove(d)
                sys.modules.pop("my_reader", None)
        self.assertEqual(layout, self.ANSWER)

    def test_an_answer_that_is_not_a_layout_stops(self):
        with self.assertRaises(SystemExit):
            image_layout.parse_layout("I see a dashboard with four cards.")
        with self.assertRaises(SystemExit):
            image_layout.parse_layout('{"visuals": [{"type": "card", "box": [1, 2]}]}')


class Layout(unittest.TestCase):
    def test_panels_text_colour_accents_scatter_and_buttons(self):
        import image_report
        names = image_report.Names(["Sales", "YoY"], ["Stores.Store", "Calendar.Year"])
        layout = {"title": "T", "visuals": [
            {"type": "panel", "color": "#0f1a2a", "box": [0, 0, 15, 100]},
            {"type": "text", "text": "Brand", "color": "#FFFFFF", "box": [1, 2, 12, 3]},
            {"type": "card", "kpi": "sales", "accent": "#8b5cf6", "accent_side": "top", "box": [20, 10, 20, 15]},
            {"type": "scatter", "by": "Store", "kpi": ["Sales", "YoY"], "box": [20, 30, 40, 40]},
            {"type": "buttons", "field": "Year", "box": [1, 30, 12, 5]}]}
        page, questions, _ = image_report.build_page(layout, names, (1280, 720))
        self.assertEqual(questions, [])
        v = page["visuals"]
        self.assertEqual(v["panel_1"], {"type": "shape", "box": [0, 0, 192, 720], "fill": "#0F1A2A"})
        self.assertEqual(v["text_2"]["color"], "#FFFFFF")
        self.assertEqual((v["card_3"]["measure"], v["card_3"]["accent"], v["card_3"]["accentPosition"]), ("Sales", "#8B5CF6", "Top"))
        self.assertEqual((v["scatter_4"]["point"], v["scatter_4"]["x"], v["scatter_4"]["y"]), ("Stores.Store", "Sales", "YoY"))
        self.assertEqual((v["buttons_5"]["type"], v["buttons_5"]["field"], v["buttons_5"]["box"][3]), ("advancedSlicerVisual", "Calendar.Year", 48))


    def test_card_sub_line_and_data_colours(self):
        import image_report
        names = image_report.Names(["Sales", "Sales LY", "YoY", "Gap"], ["Products.Category", "Calendar.Month", "Stores.Store"])
        layout = {"title": "T", "visuals": [
            {"type": "card", "kpi": "Sales", "sub_kpi": "YoY", "sub_label": "YoY", "negative_color": "#E34948", "box": [0, 0, 20, 15]},
            {"type": "line", "kpi": ["Sales", "Sales LY"], "by": "Month", "colors": ["#22d3ee", "#94A3B8"], "dashed": ["Sales LY"],
             "title": "Trend", "box": [0, 20, 50, 40]},
            {"type": "bar", "kpi": "Gap", "by": "Category", "negative_color": "#E34948", "title": "Gap", "box": [50, 20, 50, 40]},
            {"type": "table", "columns": ["Store", "Sales", "YoY"], "negative_color": "#E34948", "title": "Stores", "box": [0, 60, 50, 40]}]}
        page, questions, _ = image_report.build_page(layout, names, (1280, 720), {"YoY": "0.0%"})
        self.assertEqual(questions, [])
        v, m = page["visuals"], page["measures"]
        self.assertEqual(m[v["card_1"]["ref"]]["expr"], '"YoY " & FORMAT ( [YoY], "▲0.0%;▼0.0%" )')
        self.assertEqual(m[v["card_1"]["ref_color"]]["expr"], 'IF ( [YoY] < 0, "#E34948", "@posInk" )')
        self.assertEqual(v["line_2"]["seriesColors"], {"Sales": "#22D3EE", "Sales LY": "#94A3B8"})
        self.assertEqual(v["line_2"]["dashed"], ["Sales LY"])
        self.assertEqual(m[v["bar_3"]["color"]]["expr"], 'IF ( [Gap] < 0, "#E34948", "@accent" )')
        self.assertEqual(v["table_4"]["format"], {"Sales": "sign", "YoY": "sign"})


    def test_table_trends_bars_donut_slices_and_menu(self):
        import image_report
        names = image_report.Names(["Sales", "YoY"], ["Stores.Store", "Stores.Channel", "Calendar.Month"])
        layout = {"title": "T", "page": "Stores", "visuals": [
            {"type": "nav", "color": "#ffffff", "selected_color": "#2A78D6", "box": [0, 10, 15, 20]},
            {"type": "donut", "kpi": "Sales", "by": "Channel", "slices": {"Retail": "#0e7c66"}, "box": [20, 0, 30, 30]},
            {"type": "table", "columns": ["Store", "Sales", "trend:Sales", "YoY"], "bars": ["Sales"], "box": [20, 40, 70, 50]}]}
        page, questions, _ = image_report.build_page(layout, names, (1280, 720), {}, 2)
        self.assertEqual(questions, [])
        self.assertEqual((page["id"], page["name"]), ("page2", "Stores"))
        v, m = page["visuals"], page["measures"]
        self.assertEqual((v["nav_1"]["type"], v["nav_1"]["color"], v["nav_1"]["selected"]), ("pageNavigator", "#FFFFFF", "#2A78D6"))
        self.assertEqual(v["donut_2"]["sliceColors"], {"Retail": "#0E7C66"})
        self.assertEqual(v["table_3"]["columns"], ["Stores.Store", "Sales", "Sales trend", "YoY"])
        self.assertEqual(v["table_3"]["format"], {"Sales": "bar"})
        self.assertEqual(m["Sales trend"]["category"], "ImageUrl")
        self.assertIn("data:image/svg+xml", m["Sales trend"]["expr"])

    def test_trend_without_a_date_column_is_a_question(self):
        import image_report
        names = image_report.Names(["Sales"], ["Stores.Store"])
        layout = {"visuals": [{"type": "table", "columns": ["Store", "trend:Sales"], "box": [0, 0, 50, 50]}]}
        _, questions, _ = image_report.build_page(layout, names, (1280, 720))
        self.assertIn("no date column", questions[0])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sample_builds_a_report_like_the_picture(self):
        out = self.tmp / "report"
        r = run_report(out, EX / "mapping.xlsx")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((out / "T.pbip").exists())
        page_dir = next((out / "T.Report" / "definition" / "pages").glob("*/page.json")).parent
        page = json.loads(Path(page_dir / "page.json").read_text(encoding="utf-8"))
        self.assertEqual((page["width"], page["height"]), (1280, 720))  # 1600×900 picture → 16:9 page
        visuals = [json.loads(Path(f).read_text(encoding="utf-8")) for f in page_dir.glob("visuals/*/visual.json")]
        kinds = sorted(v["visual"]["visualType"] for v in visuals)
        self.assertEqual(kinds, sorted(["textbox", "textbox", "slicer", "cardVisual", "cardVisual", "cardVisual",
                                        "cardVisual", "areaChart", "donutChart", "barChart", "tableEx"]))
        # positions follow the picture: the first card sits at 2.5% / 12.4% of a 1280×720 page, on the 8px grid
        cards = sorted((v["position"]["x"], v["position"]["y"]) for v in visuals if v["visual"]["visualType"] == "cardVisual")
        self.assertEqual(cards[0], (32, 88))
        self.assertEqual([x for x, _ in cards], [32, 344, 648, 960])
        # the theme takes the picture's colours
        theme = json.loads(Path(next((out / "T.Report" / "StaticResources" / "RegisteredResources").glob("*.json"))).read_text(encoding="utf-8"))
        self.assertEqual(theme["dataColors"][:2], ["#0E7C66", "#E9A23B"])
        self.assertEqual(theme["visualStyles"]["page"]["*"]["background"][0]["color"]["solid"]["color"], "#F5F3EE")
        # the model carries the sheet's DAX
        metrics = (out / "T.SemanticModel" / "definition" / "tables" / "Metrics.tmdl").read_text(encoding="utf-8")
        self.assertIn("measure Profit = [Net Sales] - SUM ( Orders[COGS] )", metrics)
        self.assertFalse((out / "questions.md").exists())
        validator = shutil.which("powerbi-report-author")
        if validator:
            v = subprocess.run([validator, "validate", str(out / "T.Report")], capture_output=True, text=True, encoding="utf-8")
            data = json.loads(next(x for x in reversed(v.stdout.splitlines()) if x.startswith("{")))["data"]
            self.assertEqual(data["errorCount"], 0, json.dumps(data["diagnostics"])[:1500])
            other = {k for k in data["diagnostics"] if k != "PBIR_SCHEMA_UNREACHABLE"}  # unreachable = no network, not the report
            self.assertEqual(other, set(), json.dumps(data["diagnostics"])[:1500])

    def test_two_pictures_make_two_pages_with_a_menu(self):
        layout = json.loads((EX / "layout.json").read_text(encoding="utf-8"))
        layout["visuals"].append({"type": "nav", "box": [40, 3, 30, 6]})
        a, b = self.tmp / "a.json", self.tmp / "b.json"
        a.write_text(json.dumps({**layout, "page": "Overview"}), encoding="utf-8")
        b.write_text(json.dumps({**layout, "page": "Detail"}), encoding="utf-8")
        out = self.tmp / "two"
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "image_report.py"), "--image", str(EX / "dashboard.png"),
                            "--layout", str(a), "--image", str(EX / "dashboard.png"), "--layout", str(b),
                            "--mapping", str(EX / "mapping.xlsx"), "--out", str(out), "--name", "T"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pages_dir = out / "T.Report" / "definition" / "pages"
        order = json.loads((pages_dir / "pages.json").read_text(encoding="utf-8"))["pageOrder"]
        names = [json.loads((pages_dir / p / "page.json").read_text(encoding="utf-8"))["displayName"] for p in order]
        self.assertEqual(names, ["Overview", "Detail"])
        navs = [f for f in pages_dir.glob("*/visuals/*/visual.json") if '"pageNavigator"' in f.read_text(encoding="utf-8")]
        self.assertEqual(len(navs), 2)

    def test_missing_kpi_stops_the_build_with_a_question(self):
        layout = json.loads(Path(EX / "layout.json").read_text(encoding="utf-8"))
        layout["visuals"].append({"type": "card", "kpi": "Customer Count", "box": [0, 90, 10, 8]})
        layout["visuals"].append({"type": "line", "kpi": ["Net Sales"], "by": "Weather", "box": [10, 90, 10, 8]})
        lp = self.tmp / "layout.json"
        lp.write_text(json.dumps(layout), encoding="utf-8")
        out = self.tmp / "report"
        r = run_report(out, EX / "mapping.xlsx", lp)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        q = (out / "questions.md").read_text(encoding="utf-8")
        self.assertIn("'Customer Count', which isn't a KPI", q)
        self.assertIn("split by 'Weather'", q)
        self.assertFalse((out / "T.pbip").exists())


if __name__ == "__main__":
    unittest.main()
