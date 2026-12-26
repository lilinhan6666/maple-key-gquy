import sys; sys.dont_write_bytecode = True

import copy
import json
import math
import runpy
import unittest
from pathlib import Path

try:
    from scipy import stats
except ImportError as issue:
    raise RuntimeError("Install SciPy for the inferential verification cases") from issue


TOOLS = Path(__file__).resolve().parents[1]
analyze = runpy.run_path(str(TOOLS / "_analysis.py"))["analyze"]
verify = runpy.run_path(str(TOOLS / "_verify_analysis.py"))["verify"]


def assay():
    offsets = [0.13, -0.4, 1.3, 0.47, -0.8, 0.0, -0.07]
    return [dict(subject=f"P{i:03d}", arm=str(i % 3), dose=str(i+1), age=str(34+i%7),
                 serum=str(round(10+0.28*i+0.45*(i%3)+offsets[i%7], 3)),
                 marker=str(round(2.6+0.2*i+offsets[(i+2)%7], 3)), detected=str(int(i%5 >= 2)))
            for i in range(60)]


def question(method, **fields):
    return dict(analysis_id=method, method=method, **fields)


class PrespecifiedInference(unittest.TestCase):
    def setUp(self):
        self.rows = assay()

    def replay(self, specs, rows=None):
        source = self.rows if rows is None else rows
        baseline = copy.deepcopy(source)
        bundle = json.loads(json.dumps(analyze(source, specs, "subject"), allow_nan=False))
        self.assertTrue(verify(source, specs, "subject", bundle))
        self.assertEqual(source, baseline)
        return bundle

    def test_all_independent_group_methods_and_holm_post_hocs(self):
        methods = ("welch_t", "student_t", "mann_whitney", "anova", "welch_anova", "kruskal")
        designs = [question(m, group="arm", levels=["0", "1"] if i < 3 else ["0", "1", "2"], outcome="serum")
                   for i, m in enumerate(methods)]
        bundle = self.replay(designs)
        data = [[float(r["serum"]) for r in self.rows if r["arm"] == g] for g in "012"]
        independent = [stats.ttest_ind(*data[:2], equal_var=False), stats.ttest_ind(*data[:2]),
                       stats.mannwhitneyu(*data[:2], method="asymptotic"), stats.f_oneway(*data),
                       None, stats.kruskal(*data)]
        for i, result in enumerate(bundle["analyses"]):
            self.assertEqual(result["n"], 40 if i < 3 else 60)
            self.assertEqual(result["members"], [p["subject"] for p in result["points"]])
            self.assertGreaterEqual(result["p_holm"], result["p_value"])
            if independent[i] is not None:
                self.assertAlmostEqual(result["p_value"], independent[i].pvalue, places=10)
            if i >= 3:
                pairs = sorted(result["post_hoc"], key=lambda pair: pair["p_value"])
                self.assertEqual(len(pairs), 3)
                self.assertAlmostEqual(pairs[0]["p_holm"], min(1, 3*pairs[0]["p_value"]))
                self.assertGreaterEqual(pairs[-1]["p_holm"], pairs[1]["p_holm"])
        self.assertNotAlmostEqual(bundle["analyses"][3]["statistic"], bundle["analyses"][4]["statistic"])

    def test_subject_pairing_never_uses_unmatched_marginal_means(self):
        rows = [{"subject": str(i), "time": visit, "marker": str(y)} for visit, values in
                (("after", [2, 7, 6, 19, 11]), ("before", [1, 2, 3, 4, 5, 450]))
                for i, y in enumerate(values)]
        rows.extend([{"subject": "X", "time": "after", "marker": "21"}]*2)
        rows.append({"subject": "", "time": "before", "marker": "-5"})
        specs = [question(m, time="time", levels=["before", "after"], outcome="marker")
                 for m in ("paired_t", "wilcoxon")]
        bundle = self.replay(specs, rows)
        paired, signed = bundle["analyses"]
        self.assertEqual(paired["members"], ["0", "1", "2", "3", "4"])
        self.assertEqual(paired["marginal_before"]["n"], 6)
        self.assertEqual(paired["complete_before"]["n"], 5)
        self.assertEqual(paired["mean_difference"], 6)
        self.assertAlmostEqual(paired["p_value"], stats.ttest_1samp([1, 5, 3, 15, 6], 0).pvalue)
        self.assertAlmostEqual(signed["p_value"], 0.0625)
        self.assertEqual({e["reason"] for e in bundle["exclusions"]},
                         {"incomplete_pair", "duplicate_visit", "missing_subject"})

    def test_wide_pairs_ties_missing_values_and_blank_keys(self):
        rows = self.rows[:8]
        for row, delta in zip(rows, (0, 1, -1, 0, -2, 2, 5, -3)):
            row.update(marker=70, serum=70+delta)
        rows[3]["serum"] = "ND"
        rows[7]["subject"] = " "
        result = self.replay([question("wilcoxon", before="marker", after="serum")], rows)["analyses"][0]
        self.assertEqual(result["n"], 6)
        self.assertEqual([p["y"] for p in result["points"]], [0, 1, -1, -2, 2, 5])
        self.assertEqual(result["marginal_before"]["n"], 7)

    def test_correlations_fisher_intervals_and_holm_families(self):
        self.rows[0]["marker"] = ""
        specs = [question(m, x="marker", y="serum", family="association") for m in ("pearson", "spearman")]
        specs.append(question("describe", outcome="serum"))
        bundle = self.replay(specs)
        a, b, desc = bundle["analyses"]
        self.assertEqual(desc["n"], 60)
        self.assertEqual(a["n"], 59)
        self.assertNotIn("P000", b["members"])
        self.assertGreater(a["ci95"][1], a["estimate"])
        self.assertAlmostEqual(math.atanh(a["estimate"])-math.atanh(a["ci95"][0]), 1.959963984540054/math.sqrt(56))
        self.assertEqual(b["ci_method"], "approximate_fisher_z")
        first, second = sorted([a, b], key=lambda result: result["p_value"])
        self.assertEqual(first["p_holm"], 2*first["p_value"])
        self.assertEqual(second["p_holm"], max(first["p_holm"], second["p_value"]))

    def test_ols_single_multiple_hc3_influence_and_reset(self):
        self.rows[-1]["serum"] = "90"
        self.rows[26]["age"] = ""
        specs = [question("ols", outcome="serum", predictors=["dose"]),
                 dict(analysis_id="adjusted", type="ols", outcome="serum", predictors=["dose", "age"])]
        simple, adjusted = self.replay(specs)["analyses"]
        self.assertAlmostEqual(simple["estimate"], stats.linregress(
            [float(r["dose"]) for r in self.rows], [float(r["serum"]) for r in self.rows]).slope)
        self.assertEqual(adjusted["n"], 59)
        self.assertEqual(set(adjusted["coefficients"]), {"intercept", "dose", "age"})
        self.assertGreater(adjusted["coefficients"]["age"]["se_hc3"], 0)
        self.assertEqual(adjusted["influential"], [sid for sid, v in zip(adjusted["members"], adjusted["cooks_d"])
                                                   if v > 4/adjusted["n"]])
        self.assertIn("P059", adjusted["influential"])
        self.assertLess(adjusted["refit"]["n"], adjusted["n"])
        self.assertTrue(0 <= adjusted["reset2"]["p_value"] <= 1)

    def test_risk_contrast_and_sparse_expected_count_switch(self):
        plans = [question(m, group="arm", levels=["0", "1"], outcome="detected", event="1")
                 for m in ("fisher", "chi_square")]
        for index, row in enumerate(self.rows):
            row["detected"] = int((index//3) < (12 if row["arm"] == "0" else 8))
        fisher, chi = self.replay(plans)["analyses"]
        self.assertEqual(chi["cells"], [[12, 8], [8, 12]])
        self.assertEqual(chi["test_used"], "chi_square")
        self.assertAlmostEqual(fisher["odds_ratio"], 2.25)
        self.assertAlmostEqual(fisher["risk_difference"], .2)
        self.assertLess(fisher["ci95"][0], .2)
        for i, row in enumerate(self.rows):
            row["detected"] = int(i in (0, 3, 10))
        sparse = self.replay(plans)
        one, two = sparse["analyses"]
        self.assertEqual(two["test_used"], "fisher")
        self.assertEqual(one["p_value"], two["p_value"])
        self.assertIn("sparse", sparse["warnings"][0])

    def test_rejects_unidentified_design_and_ambiguous_subjects(self):
        specs = [question("describe", outcome="serum")]
        rows = self.rows + [self.rows[0].copy()]
        evidence = self.replay(specs, rows)
        self.assertNotIn("P000", evidence["analyses"][0]["members"])
        self.assertEqual(evidence["exclusions"][0]["rows"], [1, 61])
        for invalid in ([question("describe", outcome="absent")], specs*2,
                        [question("paired_t", before="age", after="age")],
                        [question("unknown", group="arm", outcome="serum")]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                analyze(self.rows, invalid, "subject")

    def test_constant_and_singular_data_remain_explicit(self):
        for row in self.rows:
            row["age"] = "49"
        specs = [question("ols", predictors=["age", "dose"], outcome="serum"),
                 question("pearson", x="age", y="marker"), question("describe", outcome="age")]
        evidence = self.replay(specs)
        self.assertEqual(evidence["analyses"][2]["ci95"], [49.0, 49.0])
        self.assertIsNone(evidence["analyses"][1]["p_value"])
        self.assertIsNone(evidence["analyses"][0]["estimate"])
        self.assertEqual(len(evidence["warnings"]), 2)

    def test_independent_replay_catches_numeric_and_membership_tampering(self):
        specs = [question("ols", outcome="marker", predictors=["dose", "age"]),
                 question("welch_anova", group="arm", outcome="serum")]
        evidence = self.replay(specs)
        for path in ((0, "n"), (0, "ci_half_width"), (0, "p_value"), (0, "coefficients", "dose", "se_hc3"),
                     (0, "ci95", 0), (0, "points", 3, "subject"), (0, "points", 7, "y"),
                     (1, "groups", "1", "n"), (1, "post_hoc", 0, "p_holm"), (1, "members", 1)):
            altered = copy.deepcopy(evidence)
            target = altered["analyses"]
            for piece in path[:-1]:
                target = target[piece]
            k = path[-1]
            target[k] = "wrong-subject" if isinstance(target[k], str) else target[k]+0.05
            with self.subTest(path=path), self.assertRaises(ValueError):
                verify(self.rows, specs, "subject", altered)


if __name__ == "__main__":
    unittest.main()
