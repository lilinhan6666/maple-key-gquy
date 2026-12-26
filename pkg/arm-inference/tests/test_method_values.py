import sys; sys.dont_write_bytecode = True

import importlib.util
import json
import math
import unittest
from pathlib import Path


MODULE = Path(__file__).resolve().parents[1] / "_models.py"
SPEC = importlib.util.spec_from_file_location("trial_model_benchmarks", MODULE)
ENGINE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ENGINE)


def contrast(tag, method, levels, family="serum"):
    return {"tag": tag, "method": method, "family": family, "response": "crp_mg_l",
            "arm": "arm_code", "levels": list(levels)}


def serum_panel():
    groups = [[2, 4, 5, 6, 8], [1, 3, 3, 5, 6, 7], [4, 6, 10, 11, 13]]
    records = [{"arm_code": str(arm), "crp_mg_l": str(value)}
               for arm, group in enumerate(groups, 1) for value in group]
    records.extend({"arm_code": "1", "crp_mg_l": v} for v in ("", "NaN", "inf", "1e800", "<LOD"))
    return records


class SerumComparisons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = serum_panel()
        cls.plan = [
            contrast("common_variance", "anova", "123"),
            contrast("unequal_variance", "welch", "123"),
            contrast("three_arm_ranks", "kruskal", "123"),
            contrast("two_arm_means", "welch", "12", "drug_vs_placebo"),
            contrast("two_arm_ranks", "mwu", "12", "drug_vs_placebo"),
        ]
        cls.findings = ENGINE.evaluate(cls.panel, cls.plan)

    def test_continuous_tests_and_missing_members(self):
        # Values include tied ranks. The two-arm U reference uses continuity correction.
        fixtures = [(4.182920709267314, 0.03957781241446452),
                    (2.793295326373974, 0.12028865522483127),
                    (4.4231054977711715, 0.10953044313308734),
                    (0.6163920909019222, 0.5535419066023617),
                    (18.0, 0.645817919547528)]
        self.assertEqual([r["tag"] for r in self.findings], [h["tag"] for h in self.plan])
        for i, (outcome, (statistic, probability)) in enumerate(zip(self.findings, fixtures)):
            with self.subTest(tag=outcome["tag"]):
                self.assertAlmostEqual(outcome["statistic"], statistic, places=10)
                self.assertAlmostEqual(outcome["p_raw"], probability, places=10)
                n = 16 if i < 3 else 11
                self.assertEqual(outcome["used"], list(range(1, n + 1)))
                self.assertEqual(outcome["omitted"], list(range(n + 1, 22)))
                self.assertEqual(outcome["groups"]["1"]["average"], 5.0)
                self.assertEqual(outcome["groups"]["2"]["n"], 6)
        self.assertEqual(self.findings[0]["df"], [2, 13])
        self.assertAlmostEqual(self.findings[1]["df"][1], 7.9880899494424975)
        self.assertAlmostEqual(self.findings[3]["df"][0], 8.631521028372754)
        json.dumps(self.findings, allow_nan=False)

    def test_holm_is_monotone_within_each_declared_family(self):
        # The last ordered p in the first family inherits the previous running maximum.
        expected = (3 * 0.03957781241446452, 2 * 0.10953044313308734,
                    2 * 0.10953044313308734, 1.0, 1.0)
        for result, adjusted in zip(self.findings, expected):
            self.assertAlmostEqual(result["p_holm"], adjusted, places=11)

    def test_shapiro_median_levene_and_small_sample_effect(self):
        result = self.findings[0]
        self.assertAlmostEqual(result["shapiro"]["2"]["w"], 0.9575821774973805)
        self.assertAlmostEqual(result["shapiro"]["2"]["p"], 0.8009262090221072)
        self.assertAlmostEqual(result["levene"]["f"], 0.7658492822966502)
        self.assertAlmostEqual(result["levene"]["p"], 0.4848141827677609)
        effects = {(e["first"], e["second"]): e for e in result["hedges"]}
        self.assertEqual(set(effects), {("1", "2"), ("1", "3"), ("2", "3")})
        first = effects[("1", "2")]
        self.assertAlmostEqual(first["g"], 0.34121352655461323, places=10)
        self.assertAlmostEqual(first["ci95"][0], -0.7547834811592242, places=6)
        self.assertAlmostEqual(first["ci95"][1], 1.4372105342684507, places=6)

    def test_reversing_the_two_treatment_arms_reverses_direction(self):
        reverse, = ENGINE.evaluate(self.panel, [contrast("opposite", "welch", "21")])
        forward = self.findings[3]
        self.assertAlmostEqual(reverse["statistic"], -forward["statistic"])
        self.assertAlmostEqual(reverse["p_raw"], forward["p_raw"])
        self.assertAlmostEqual(reverse["hedges"][0]["g"], -forward["hedges"][0]["g"])
        self.assertAlmostEqual(reverse["hedges"][0]["ci95"][0], -forward["hedges"][0]["ci95"][1])

    def test_an_absent_arm_must_stop_the_requested_comparison(self):
        with self.assertRaises(ValueError):
            ENGINE.evaluate(self.panel, [contrast("absent", "welch", "14")])

    def test_two_patient_arms_report_unavailable_assumption_checks(self):
        tiny = self.panel[:2] + self.panel[5:7]
        result, = ENGINE.evaluate(tiny, [contrast("pilot", "welch", "12")])
        self.assertEqual(result["shapiro"], {"1": None, "2": None})
        self.assertIsNone(result["levene"])
        self.assertTrue(result["notes"])
        self.assertTrue(math.isfinite(result["statistic"]))
        json.dumps(result, allow_nan=False)

    def test_repeated_hypothesis_tag_cannot_overwrite_another_test(self):
        with self.assertRaises(ValueError):
            ENGINE.evaluate(self.panel, [contrast("primary_crp", "anova", "123"),
                                         contrast("primary_crp", "kruskal", "123")])


class TrialResponses(unittest.TestCase):
    def evaluate_response(self, pairs):
        rows = [{"cohort": arm, "clinical_response": event} for arm, event in pairs]
        question = {"tag": "response", "method": "fisher", "family": "responder_status",
                    "arm": "cohort", "levels": ["treated", "control"],
                    "event": "yes", "response": "clinical_response"}
        result, = ENGINE.evaluate(rows, [question])
        return result

    def test_fisher_fixed_margins_and_absolute_risk_difference(self):
        result = self.evaluate_response([("treated", "yes")] * 8 + [("treated", "no")] * 2
                                        + [("control", "yes")] + [("control", "no")] * 5
                                        + [("treated", ""), ("extension", "yes")])
        self.assertEqual(result["cells"], [[8, 2], [1, 5]])
        self.assertEqual(result["omitted"], [17, 18])
        self.assertAlmostEqual(result["odds_ratio"], 20.0)
        self.assertAlmostEqual(result["risk_difference"], 19 / 30)
        # Condition on both margins and sum tables no more probable than the observed one.
        weights = [math.comb(9, i) * math.comb(7, 10 - i) for i in range(3, 10)]
        exact = sum(w for w in weights if w <= weights[8 - 3]) / math.comb(16, 10)
        self.assertAlmostEqual(result["p_raw"], exact, places=13)
        self.assertEqual(result["p_raw"], result["p_holm"])

    def test_empty_odds_denominator_stays_undefined(self):
        result = self.evaluate_response([("treated", "yes")] * 5 + [("control", "no")] * 5)
        self.assertIsNone(result["odds_ratio"])
        self.assertTrue(result["notes"])
        self.assertAlmostEqual(result["risk_difference"], 1.0)
        self.assertAlmostEqual(result["p_raw"], 2 / math.comb(10, 5))
        json.dumps(result, allow_nan=False)

    def test_unexpected_third_response_level_stops_binary_analysis(self):
        with self.assertRaises(ValueError):
            self.evaluate_response([("treated", "yes"), ("control", "no"), ("control", "pending")])


class DoseRegression(unittest.TestCase):
    def setUp(self):
        baseline = [12, 14, 19, 10, 11, 19, 13, 18, 11, 17, 16, 13]
        response = [19, 21, 31, 20, 25, 36, 30, 37, 31, 40, 44, 64]
        self.rows = [{"dose": str(i), "baseline": str(b), "serum": str(y)}
                     for i, (b, y) in enumerate(zip(baseline, response))]
        self.rows.append({"dose": "12", "baseline": "ND", "serum": "44"})
        self.plan = [{"tag": "exposure", "method": "ols", "family": "dose_response",
                      "response": "serum", "covariates": ["dose", "baseline"]}]

    def test_multivariable_coefficients_sandwich_and_reset(self):
        result, = ENGINE.evaluate(self.rows, self.plan)
        self.assertEqual(result["used"], list(range(1, 13)))
        self.assertEqual(result["omitted"], [13])
        # Centered cross-products give the following exact rational slopes and intercept.
        self.assertEqual(result["coefficients"], {"(intercept)": 557936 / 98477,
                                                  "dose": 282895 / 98477, "baseline": 79928 / 98477})
        self.assertAlmostEqual(result["hc3_se"]["dose"], 1.0648195943549028, places=9)
        self.assertAlmostEqual(result["hc3_se"]["baseline"], 0.6499309937699932, places=9)
        self.assertAlmostEqual(result["statistic"], 2.6978290549055743, places=9)
        self.assertAlmostEqual(result["p_raw"], 0.02448058044640466, places=11)
        self.assertAlmostEqual(result["ci95"]["dose"][0], 0.46391196742560226, places=8)
        self.assertAlmostEqual(result["ci95"]["dose"][1], 5.281490512341247, places=8)
        self.assertAlmostEqual(result["term_p"]["baseline"], 0.24323883281449857, places=9)
        self.assertEqual(result["reset2"]["df"], [1, 8])
        self.assertAlmostEqual(result["reset2"]["f"], 1.9073150182176828, places=8)
        self.assertAlmostEqual(result["reset2"]["p"], 0.20461055975647124, places=9)

    def test_influence_refit_keeps_both_denominators(self):
        result, = ENGINE.evaluate(self.rows, self.plan)
        self.assertEqual(len(result["cook_d"]), 12)
        self.assertAlmostEqual(result["cook_d"][-1], 1.44445635572007, places=9)
        self.assertEqual(result["influential"], [12])
        self.assertEqual(result["refit"]["used"], list(range(1, 12)))
        self.assertEqual(result["refit"]["coefficients"], {"(intercept)": 177713 / 65692,
                                                           "dose": 123867 / 65692, "baseline": 7485 / 5972})
        self.assertEqual(result["used"][-1], 12)

    def test_redundant_dose_predictor_is_a_hard_error(self):
        for row in self.rows:
            row["baseline"] = str(2 * int(row["dose"]) + 1)
        with self.assertRaises(ValueError):
            ENGINE.evaluate(self.rows, self.plan)

    def test_exact_dose_line_does_not_produce_spurious_inference(self):
        for row in self.rows:
            row["serum"] = str(3 + 4 * int(row["dose"]))
        with self.assertRaises(ValueError):
            ENGINE.evaluate(self.rows, self.plan)


if __name__ == "__main__":
    unittest.main()
