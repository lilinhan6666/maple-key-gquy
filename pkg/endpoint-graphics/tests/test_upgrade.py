import sys; sys.dont_write_bytecode = True

import math
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from checks_bio.ablation_audit import (ARMS, COMPARISON, CURVE, DISTRIBUTIONS, Scratch, build,
    cli, forge, inventory, load, prepare, redraw, reject_expectations, save, series, summary)
from _chart import draw
from _data import summarize
import audit_figure as audit


class AuditedGraphics(unittest.TestCase):
    def setUp(self):
        scratch = Scratch(dir=ROOT)
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.src = prepare(self.base)

    def test_explicit_plan_overrides_stage_but_preserves_case_and_contract(self):
        work, out = self.base/"work", self.base/"out"
        work.mkdir()
        save(work/"chart_spec.json", dict(CURVE, source="wrong.csv"))
        plan = work/"chosen.json"
        save(plan, dict(CURVE, case_id="discard", output_contract={"N": "integer"}))
        args = ["--work", work, "--output", out, "--plan", plan]
        before = inventory(self.src)
        for command in ("profile", "render-chart", "write-caption"):
            cli(self.src, "figure.py", command, *args)
        record = load(out/"result.json")
        self.assertEqual(record["case_id"], "SYN-47")
        self.assertNotIn("N", record)
        cli(self.src, "audit_figure.py", "--output", out)
        cli(self.src, "audit_figure.py", "--output", out, "--work", work, ok=False)
        cli(self.src, "audit_figure.py", *args)
        save(plan, dict(CURVE, title="Revised"))
        cli(self.src, "audit_figure.py", *args, ok=False)
        self.assertEqual(inventory(self.src), before)

    def test_explicit_paths_and_preserved_reviewed_mapping(self):
        rules = {"figure": "plots/curve.svg", "caption_md": "file", "caption_txt": "file",
                 "plot_json": {"path": "source/plot.json", "type": "file"},
                 "review": {"type": "string"}, "allowed_files": []}
        save(self.src/"case.json", dict(case_id="SYN-47", output_contract=rules))
        out = build(self.src, "review", CURVE, ok=False)
        work = self.base/"work-review"
        save(work/"approval.json", {"review": "synthetic"})
        cli(self.src, "figure.py", "--finalize-values", work/"approval.json", "--work", work, "--output", out)
        result = load(out/"result.json")
        self.assertEqual(result["figure"], "plots/curve.svg")
        self.assertTrue((out/result["figure"]).read_bytes().startswith(b"<?xml"))
        self.assertEqual(result["plot_json"], "source/plot.json")
        self.assertEqual({result["caption_txt"], result["caption_md"]}, {"caption.txt", "caption.md"})
        self.assertEqual(inventory(out), inventory(redraw(self.src, out)))

    def test_intake_workspace_plan_and_stageless_audit(self):
        (self.src/"dictionary.txt").write_bytes(b"response: serum marker\n")
        before = inventory(self.src)
        work = self.base/"work-study"
        info = cli(self.src, "figure.py", "inspect", "--output", self.base/"study", "--work", work)
        digest = (work/"figure_digest.md").read_text(encoding="utf-8")
        for phrase in ("dictionary.txt", "run1", "run2", "leading_zero_code", "date", "numeric",
                       "categorical", "ND", before["assay.tsv"]):
            self.assertIn(phrase, digest)
        for message in (info, digest):
            self.assertRegex(message.lower(), r"ambig|multiple|more than one")
        out = build(self.src, "study", CURVE)
        manifest = load(out/"plot.json")
        self.assertEqual(manifest["spec"]["source"], "curve.csv")
        self.assertEqual(manifest["source_hashes"], before)
        self.assertTrue(any("task.md" in s for s in load(out/"result.json")["warnings"]))
        cli(self.src, "audit_figure.py", "--output", out)
        cli(self.src, "audit_figure.py", "--plan", work/"chart_spec.json", "--publish", out)
        self.assertEqual(before, inventory(self.src))

    def test_zero_and_missing_are_distinct_and_resealed_bridge_fails(self):
        out = build(self.src, "curve", CURVE, action="run", option="--plan")
        result = summary(out)
        self.assertEqual((result["n"], result["raw_rows"], result["measured_zero_count"]), (4, 5, 1))
        self.assertEqual([p["y"] for p in result["points"]], [0, 5, 7, 6])
        self.assertEqual(len(result["included_rows"]), 4)
        self.assertEqual(len(result["excluded"]), 1)
        self.assertIn("ND", str(result["excluded"][0]))
        self.assertEqual(result["gaps"], result["sampled_missing"])
        self.assertEqual(len(result["gaps"]), 1)
        self.assertEqual(series(out), ("MLML", 4))
        forge(out, "bridge")
        self.assertEqual(series(out), ("MLLL", 4))
        with self.assertRaises(ValueError):
            audit.inspect_svg((out/"figure.svg").read_bytes(), CURVE, audit.reconstruct(CURVE, self.src/"curve.csv"))
        cli(self.src, "audit_figure.py", "--output", out, ok=False)

    def test_excluding_nd_preserves_difference_and_reports_denominators(self):
        out = build(self.src, "bars", ARMS, option=None)
        a, b = summary(out)["points"]
        self.assertEqual((a["n"], b["n"]), (4, 5))
        self.assertAlmostEqual(a["y"], 74.9)
        self.assertAlmostEqual(b["y"], 82.3)
        self.assertAlmostEqual(b["y"]-a["y"], 7.40)
        self.assertEqual(round(b["y"]*5/6-a["y"], 2), -6.32)
        caption = (out/"caption.txt").read_text(encoding="utf-8")
        for phrase in ("N = 9", "A (n = 4)", "B (n = 5)", "10", "ND",
                       "Group mean differences alone do not establish statistical significance.",
                       "组间均值差异本身不代表统计学显著性。"):
            self.assertIn(phrase, caption)
        self.assertRegex(caption.lower(), r"exclu\w*[^\n]*1|1 [^\n]*exclu")

    def test_distributions_show_values_and_keep_vector_geometry(self):
        out = build(self.src, "matrix", DISTRIBUTIONS)
        tree = ET.fromstring((out/"figure.svg").read_bytes())
        boxes, strip, hist, heat = summary(out)["panels"]
        self.assertEqual([len(p["points"]) for p in (boxes, strip, hist, heat)], [4, 12, 4, 12])
        self.assertEqual(sum(p["y"] for p in hist["points"]), 12)
        self.assertEqual(len(tree.findall(".//*[@class='cell']")), 12)
        self.assertEqual(len(tree.findall(".//*[@class='median']")), 4)
        self.assertEqual(len(tree.findall(".//*[@class='observation']")), 12)
        self.assertEqual(len(tree.findall(".//*[@class='bin']")), 4)
        self.assertFalse(any(node.tag.endswith("}image") for node in tree.iter()))
        cli(self.src, "audit_figure.py", "--publish", out)

    def test_clustered_bars_t_intervals_and_grouped_dates(self):
        out = build(self.src, "panels", COMPARISON)
        bars, dates, log, t = summary(out)["panels"]
        self.assertEqual(len(bars["points"]), 12)
        self.assertEqual({p["error"] for p in bars["points"]}, {0.25})
        self.assertEqual((dates["raw_rows"], dates["filtered_rows"], dates["filtered_out"], dates["n"]), (5, 4, 1, 7))
        self.assertEqual(len(dates["gaps"]), 1)
        self.assertEqual(set(dates["groups"]), {"fast", "slow"})
        self.assertEqual(log["n"], 12)
        self.assertEqual(len(t["groups"]), 10)
        self.assertEqual([p["x"] for p in t["points"][:2]], ["Baseline", "Final"])
        self.assertAlmostEqual(t["points"][0]["error"], 4.30265272975/math.sqrt(3), places=8)
        tree = ET.fromstring((out/"figure.svg").read_bytes())
        self.assertEqual([n.text for n in tree.findall(".//*[@class='panel-label']") if n.get("font-weight") == "700"],
                         list("ABCD"))
        self.assertIsNotNone(tree.find(".//*[@id='C-hline-1']"))
        self.assertIsNotNone(tree.find(".//*[@id='D-title-2']"))
        self.assertIn("测量阶段", "".join(tree.itertext()))
        self.assertEqual(len({n.get("stroke-dasharray") for n in tree.iter()
                              if n.get("id", "").startswith("D-series-")}), 10)
        cli(self.src, "audit_figure.py", "--output", out)

    def test_three_panel_figure_and_both_reference_directions(self):
        spec = dict(COMPARISON, panels=COMPARISON["panels"][:2] + [
            dict(COMPARISON["panels"][2], xscale="log", vlines=[{"value": 2, "label": "Visit 2"}])])
        out = build(self.src, "triple", spec)
        tree = ET.fromstring((out/"figure.svg").read_bytes())
        self.assertEqual([n.text for n in tree.findall(".//*[@class='panel-label']")], list("ABC"))
        self.assertIsNotNone(tree.find(".//*[@id='C-vline-1']"))
        self.assertTrue((out/"figure.pdf").read_bytes().startswith(b"%PDF"))
        self.assertTrue((out/"figure.png").read_bytes().startswith(b"\x89PNG"))
        cli(self.src, "audit_figure.py", "--output", out)

    def test_expectations_override_self_consistent_but_wrong_plots(self):
        out = build(self.src, "curve", CURVE)
        reject_expectations(self.src, out)
        for key, wrong in (("exact_valid_n", 5), ("min_valid_n", 5), ("expected_error", "sd")):
            with self.subTest(expectation=key), self.assertRaises(ValueError):
                audit.inspect_svg((out/"figure.svg").read_bytes(), dict(CURVE, expectations={key: wrong}), summary(out))

    def test_reproduce_in_empty_work_and_publish_roots(self):
        save(self.src/"case.json", {"case_id": "SYN-47", "output_contract": {"allowed_files": []}})
        out = build(self.src, "curve", CURVE)
        fresh = redraw(self.src, out)
        self.assertEqual(summary(fresh), summary(out))
        (self.src/"curve.csv").write_bytes((self.src/"curve.csv").read_bytes() + b"6,8,A\n")
        cli(self.src, out/"reproduce.py", "--work", self.base/"other", "--output", self.base/"other-out", ok=False)

    def test_custom_paths_and_common_field_aliases(self):
        contract = dict(figure_png={"type": "file", "path": "plots/fig1.png"}, caption_md="file",
                        figure_pdf="path", figure_svg="path", plot_json="path", summary_json="file",
                        sample_size="integer", N="integer", report_md="file", reproduce_py="file")
        save(self.src/"case.json", {"case_id": "SYN-47", "output_contract": contract})
        out = build(self.src, "bound", CURVE)
        record = load(out/"result.json")
        self.assertEqual((record["N"], record["sample_size"]), (4, 4))
        self.assertEqual(record["figure_png"], "plots/fig1.png")
        for key in contract.keys()-{"N", "sample_size"}:
            self.assertTrue((out/record[key]).is_file(), key)
        cli(self.src, "audit_figure.py", "--output", out)

    def test_absence_only_breaks_on_request_and_partial_cells_remain_valid(self):
        source = self.src/"curve.csv"
        source.write_bytes(b"visit,response,arm\n1,2,A\n2,3,A\n4,4,A\n4,ND,A\n5,5,A\n1,8,B\n3,0,B\n5,6,B\n")
        for mode, expected in (("break_missing", 0), ("break_shared_x", 3), ("connect", 0)):
            with self.subTest(policy=mode):
                spec = dict(CURVE, expectations={}, gap_policy=mode, group_order=["B", "A"])
                data = summarize(source, spec)
                self.assertEqual(data, audit.reconstruct(spec, source))
                self.assertEqual((data["groups"], data["n"], len(data["absent"]), len(data["gaps"])),
                                 (["B", "A"], 7, 3, expected))
                self.assertEqual(len(data["excluded"]), 1)
                svg = draw(spec, data)
                audit.inspect_svg(svg, spec, data)
                self.assertEqual(ET.fromstring(svg).find(".//*[@id='series-2']").tag.split("}")[1],
                                 "path" if expected else "polyline")

    def test_missing_token_zero_and_nonpositive_log_input_fail(self):
        for change in ({"missing_tokens": ["0"]}, {"missing_tokens": [0.0]}, {"missing_tokens": ["-0.00"]},
                       {"yscale": "log"}):
            with self.subTest(change=change):
                plan = dict(CURVE, **change)
                with self.assertRaises(ValueError):
                    draw(plan, summarize(self.src/"curve.csv", plan))

    def test_timestamps_wide_filter_and_date_gap(self):
        text = ("# synthetic\ntime;stable;rising;stage\n2024/4/1 10:01:02;0;2;flowering\n"
                "2024-04-01T10:02:02;ND;4;flowering\n2024-4-1 10:03:02;2;6;flowering\n"
                "2024-04-01 11:04:02;1;5;early\n")
        (self.src/"by_time.csv").write_bytes(text.encode("utf-16"))
        plan = dict(source="by_time.csv", x="time", y_cols=["stable", "rising"], kind="line", error="none",
                    x_label="Time", y_label="Change", title="Serial measurements", filter={"stage": "flowering"},
                    missing_policy="exclude")
        out = build(self.src, "time", plan)
        data = summary(out)
        self.assertEqual((data["raw_rows"], data["n"], data["filtered_out"], data["measured_zero_count"]),
                         (4, 5, 1, 1))
        self.assertEqual(len(data["gaps"]), 1)
        self.assertIn("flowering", (out/"caption.txt").read_text(encoding="utf-8"))
        self.assertIn("stable", str(data["included_rows"]))
        self.assertEqual(series(out), ("MM", 5))


    def test_sqlite_table_is_part_of_independent_expectations(self):
        spec = dict(ARMS, source="laboratory.db", table="run1", x="code", y="signal", error="none",
                    expectations={"expected_source": {"source": "laboratory.db", "table": "run1"}})
        before = inventory(self.src)
        out = build(self.src, "sql", spec)
        self.assertEqual(before, inventory(self.src))
        self.assertEqual(summary(out)["points"][0]["x"], "001")
        wrong = dict(spec, expectations={"expected_table": "run2"})
        with self.assertRaisesRegex(ValueError, "table"):
            audit.inspect_svg((out/"figure.svg").read_bytes(), wrong, audit.reconstruct(wrong, self.src/spec["source"]))

    def test_tied_points_keep_y_and_box_outliers_are_observations(self):
        table = self.src/"ties.csv"
        table.write_bytes(b"arm,response\nX,1\nX,1\nX,1\nX,2\nX,19\n")
        for kind in ("strip", "box"):
            spec = dict(ARMS, source=table.name, kind=kind, error="none", expectations={}, show_points=True)
            data = summarize(table, spec)
            svg = draw(spec, data)
            audit.inspect_svg(svg, spec, audit.reconstruct(spec, table))
            tree = ET.fromstring(svg)
            if kind == "box":
                p = data["points"][0]
                self.assertEqual([p[k] for k in ("q1", "y", "q3", "low", "high", "outliers")],
                                 [1, 1, 2, 1, 2, [19]])
                self.assertEqual(len(tree.findall(".//*[@class='outlier']")), 1)
            else:
                triples = [mark.get("transform").split(")")[0].split() for mark in tree.findall(".//*[@class='symbol']")[:3]]
                self.assertEqual(len({x for x, y in triples}), 3)
                self.assertEqual(len({y for x, y in triples}), 1)

    def test_twelve_long_categories_have_distinct_shapes(self):
        table = self.src/"long.csv"
        table.write_bytes(("arm,response\n" + "".join("治疗矩阵"*9 + f"{j},{j}\n" for j in range(12))).encode())
        spec = dict(ARMS, source=table.name, error="none", title="血清指标"*40,
                    x_label="血清指标"*24, y_label="血清指标"*24)
        out = build(self.src, "long", spec)
        tree = ET.fromstring((out/"figure.svg").read_bytes())
        self.assertEqual(len({n.get("d") for n in tree.findall(".//*[@class='symbol']")}), 12)
        self.assertIsNotNone(tree.find(".//*[@class='hatch']"))
        self.assertIsNotNone(tree.find(".//*[@id='title-2']"))
        self.assertIn("Noto Sans CJK SC", tree.find(".//*[@id='title']").get("font-family"))


if __name__ == "__main__":
    unittest.main()
