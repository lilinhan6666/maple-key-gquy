import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import copy
import csv
import hashlib
import json
import math
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


TOOLS = Path(__file__).resolve().parents[1]
HEADERS = ("participant", "arm_code", "serum_crp", "response_flag", "dose_mg", "baseline", "ec50")
IDENTITY = "CRP-β/0007"


def trial_rows():
    serum = ((9, 10, 10, 11, 12, 13, 14, 15),
             (6, 8, 7, 8, 10, 11, 12, 9),
             (16, 17, 16, 15, 21, 19, 55, "ND"))
    # Each block has a zero sum and zero first moment in dose. The exact fitted
    # slopes are therefore known despite nonzero, heteroscedastic residuals.
    errors = (1, -2, 1, 0, 0, -1, 2, -1)
    for arm, baseline in enumerate((5, 7, 11), 1):
        for offset, observed in enumerate(serum[arm - 1]):
            dose = offset + 1
            event = "Y" if dose <= (2, 6, 4)[arm - 1] else "N"
            fitted = 5 + 2.5 * dose + 3 * baseline
            value = fitted + errors[offset] * (2 if arm == 3 else 1)
            yield (f"{8 * (arm - 1) + dose:04}", arm, observed, event, dose, baseline, value)


def comparisons():
    pooled = {"arm": "arm_code", "levels": ["1", "2", "3"], "response": "serum_crp",
              "family": "serum"}
    pair = dict(pooled, levels=["2", "1"])
    return [
        dict(pooled, tag="omnibus", method="anova"),
        dict(pooled, tag="unequal", method="welch"),
        dict(pooled, tag="ranks", method="kruskal"),
        dict(pair, tag="pairRanks", method="mwu"),
        dict(pair, tag="pairMeans", method="welch"),
        dict(pair, tag="response", method="fisher", family="binary", response="response_flag", event="Y"),
        {"tag": "curve", "method": "ols", "family": "dose", "response": "ec50",
         "covariates": ["dose_mg", "baseline"]},
    ]


def write_record(path, record):
    path.write_bytes((json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))


def read_record(path):
    return json.loads(path.read_bytes())


class SerumTrialPipeline(unittest.TestCase):
    def setUp(self):
        workspace = Scratch()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.input = self.root / "intake"
        self.input.mkdir()
        self.output = self.root / "released"
        self.scratch = Scratch(dir=self.root)
        self.addCleanup(self.scratch.cleanup)
        self.stage = Path(self.scratch.name)
        self.paths = ["--inbox", self.input, "--publish", self.output]
        self.database = self.input / "trial.sqlite"
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE subjects (participant TEXT, arm_code INTEGER, serum_crp TEXT, "
                       "response_flag TEXT, dose_mg REAL, baseline REAL, ec50 REAL)")
            db.executemany("INSERT INTO subjects VALUES (?,?,?,?,?,?,?)", trial_rows())
            db.commit()
        (self.input / "task.md").write_bytes(
            b"Compare serum CRP across prespecified arms and estimate adjusted EC50 slopes.\n")
        self.case = {
            "case_id": IDENTITY, "trial_table": "trial.sqlite::subjects", "hypotheses": comparisons(),
            "output_contract": {"Cohort.N": "integer", "serumMean": "number", "BinaryGrid": "array",
                                "doseSlope": "number", "adjustedQ": "number"},
            "field_links": {"Cohort.N": "tests.omnibus.groups.3.n",
                            "serumMean": "tests.omnibus.groups.1.average",
                            "BinaryGrid": "tests.response.cells",
                            "doseSlope": "tests.curve.coefficients.dose_mg",
                            "adjustedQ": "tests.ranks.p_holm"},
        }
        self.save()

    def save(self):
        write_record(self.input / "case.json", self.case)

    def seals(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.input.iterdir()}

    def invoke(self, *args):
        run = subprocess.run([sys.executable, "-B", *args], cwd=self.root, capture_output=True,
                             encoding="utf-8", errors="replace", timeout=60)
        self.assertNotIn("Traceback (most recent call last)", run.stderr, run.stderr)
        return run

    def step(self, command, success=True):
        run = self.invoke(TOOLS / "infer.py", command, *self.paths, "--stage", self.stage)
        if success is not None:
            self.assertEqual(run.returncode == 0, success, command + "\n" + run.stdout + run.stderr)
        return run.returncode

    def audit(self, success=True):
        run = self.invoke("-S", TOOLS / "recompute_check.py", *self.paths)
        self.assertEqual(run.returncode == 0, success, run.stdout + run.stderr)

    def partial(self):
        data = read_record(self.output / "result.json")
        self.assertEqual(data["case_id"], IDENTITY)
        self.assertEqual(data["status"], "partial")

    def complete(self):
        self.step("inspect-cols")
        self.partial()
        self.step("run-tests")
        self.assertTrue((self.stage / "findings.json").is_file())
        self.step("make-report")
        self.scratch.cleanup()
        self.audit()
        return read_record(self.output / "findings.json")

    def test_standard_library_run_matches_every_declared_method(self):
        for action in ("inspect-cols", "run-tests", "make-report"):
            proc = self.invoke("-E", "-S", TOOLS / "infer.py", action, *self.paths, "--stage", self.stage)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.audit()
        fallback = read_record(self.output / "findings.json")
        self.step("run-tests")
        self.step("make-report")
        self.audit()
        usual = read_record(self.output / "findings.json")
        self.assertEqual(set(usual), set(fallback))
        for name, finding in usual.items():
            self.assertAlmostEqual(finding["p_raw"], fallback[name]["p_raw"], places=10)
            self.assertAlmostEqual(finding["p_holm"], fallback[name]["p_holm"], places=10)
        self.assertEqual(usual["curve"]["influential"], fallback["curve"]["influential"])

    def test_arm_estimates_family_adjustment_and_known_dose_slopes(self):
        before = self.seals()
        tests = self.complete()
        self.assertEqual(self.seals(), before)
        columns = read_record(self.output / "columns.json")["headings"]
        self.assertEqual(columns["arm_code"]["role"], "coded_group")
        self.assertIn(23, columns["serum_crp"]["tails"])
        self.assertEqual(set(tests), {spec["tag"] for spec in self.case["hypotheses"]})
        for spec in self.case["hypotheses"]:
            finding = tests[spec["tag"]]
            for key in ("tag", "method", "family"):
                self.assertEqual(finding[key], spec[key])
            self.assertCountEqual(finding["used"] + finding["omitted"], range(1, 25))
        for tag in ("omnibus", "unequal", "ranks"):
            self.assertEqual(tests[tag]["omitted"], [24])
            self.assertIn(23, tests[tag]["used"])
            for arm, expected in {"1": (8, 94 / 8), "2": (8, 71 / 8), "3": (7, 159 / 7)}.items():
                group = tests[tag]["groups"][arm]
                self.assertEqual((group["n"], group["average"]), expected)
        for tag in ("pairMeans", "pairRanks", "response"):
            self.assertCountEqual(tests[tag]["used"], range(1, 17))
        self.assertEqual(tests["pairRanks"]["statistic"], 10.5)
        self.assertAlmostEqual(tests["omnibus"]["shapiro"]["2"]["w"], 0.9736510962, places=7)
        self.assertAlmostEqual(tests["omnibus"]["levene"]["f"], 1.1251211829468342)
        pair = tests["pairMeans"]["hedges"][0]
        self.assertEqual((pair["first"], pair["second"]), ("2", "1"))
        factor = math.gamma(7) / (math.sqrt(7) * math.gamma(6.5))
        expected_g = factor * (8.875 - 11.75) / math.sqrt((4.5 + 4.125) / 2)
        self.assertAlmostEqual(pair["g"], expected_g, places=12)
        self.assertLess(pair["ci95"][0], expected_g)
        self.assertGreater(pair["ci95"][1], expected_g)
        # Fixed reference probabilities include tied ranks and the two-sided continuity correction.
        reference = {"omnibus": 0.0090539873018525, "unequal": 0.016184448540153867,
                     "ranks": 0.0002742211725506602, "pairRanks": 0.026518721959430728,
                     "pairMeans": 0.015096834256860807}
        ordered = sorted(reference, key=reference.get)
        for i, tag in enumerate(ordered):
            target = min(1, max((len(ordered) - j) * reference[ordered[j]] for j in range(i + 1)))
            self.assertAlmostEqual(tests[tag]["p_raw"], reference[tag], places=11)
            self.assertAlmostEqual(tests[tag]["p_holm"], target, places=11)
        binary = tests["response"]
        self.assertEqual(binary["cells"], [[6, 2], [2, 6]])
        self.assertEqual(binary["odds_ratio"], 9)
        self.assertEqual(binary["risk_difference"], 0.5)
        self.assertAlmostEqual(binary["p_raw"], 1698 / 12870, places=12)
        self.assertEqual(binary["p_holm"], binary["p_raw"])
        curve = tests["curve"]
        self.assertEqual(curve["coefficients"], {"(intercept)": 5, "dose_mg": 2.5, "baseline": 3})
        self.assertEqual(curve["omitted"], [])
        squared = []
        for _, _, _, _, x, z, y in trial_rows():
            # Dose and baseline are orthogonal after centering in this balanced cohort.
            leverage = 1 / 24 + (x - 4.5)**2 / 126 + (z - 23 / 3)**2 / (448 / 3)
            error = y - (5 + 2.5 * x + 3 * z)
            squared.append(((x - 4.5) * error / (1 - leverage))**2)
        self.assertAlmostEqual(curve["hc3_se"]["dose_mg"], math.sqrt(sum(squared)) / 126, places=11)
        self.assertEqual(curve["influential"], [18, 23])
        self.assertEqual(len(curve["cook_d"]), 24)
        self.assertCountEqual(curve["refit"]["used"], set(range(1, 25)) - {18, 23})
        self.assertAlmostEqual(curve["refit"]["coefficients"]["dose_mg"], 2.5 - 40 / 227)
        self.assertEqual(curve["reset2"]["df"], [1, 20])
        self.assertAlmostEqual(curve["reset2"]["p"], 1, places=6)
        result = read_record(self.output / "result.json")
        self.assertEqual(result["case_id"], IDENTITY)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["Cohort.N"], 7)
        self.assertEqual(result["serumMean"], 11.75)
        self.assertEqual(result["doseSlope"], 2.5)
        self.assertEqual(result["BinaryGrid"], binary["cells"])
        self.assertEqual(result["adjustedQ"], tests["ranks"]["p_holm"])

    def test_replay_detects_each_changed_artifact_and_database_revision(self):
        self.complete()
        changes = [
            ("findings.json", ("omnibus", "groups", "1", "average"), 11.751),
            ("findings.json", ("ranks", "groups", "3", "n"), 8),
            ("findings.json", ("response", "cells"), [[2, 6], [6, 2]]),
            ("findings.json", ("curve", "coefficients", "baseline"), 3.000000000001),
            ("findings.json", ("pairMeans", "p_holm"), 0.9),
            ("columns.json", ("headings", "serum_crp", "tails"), []),
            ("result.json", ("doseSlope",), 2.500001),
            ("design.json", (), {}),
            ("interpretation.md", (), "Serum CRP was 110.3 mg/L in all treatment arms.\n"),
        ]
        for filename, keys, replacement in changes:
            with self.subTest(file=filename, path=keys):
                path = self.output / filename
                original = path.read_bytes()
                try:
                    if keys:
                        record = read_record(path)
                        leaf = record
                        for key in keys[:-1]:
                            leaf = leaf[key]
                        leaf[keys[-1]] = replacement
                        write_record(path, record)
                    elif path.suffix == ".md":
                        path.write_bytes(replacement.encode("utf-8"))
                    else:
                        write_record(path, replacement)
                    self.audit(success=False)
                finally:
                    path.write_bytes(original)
        self.audit()
        # A revision to an unused database field leaves all statistical estimates unchanged.
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("UPDATE subjects SET participant = 'revised' WHERE participant = '0001'")
            db.commit()
        self.audit(success=False)

    def test_report_checks_survive_recalculated_file_hashes(self):
        self.case["measurement_units"] = {"dose_mg": "mg", "ec50": "nM", "serum_crp": "mg/L"}
        self.save()
        self.complete()
        report = self.output / "interpretation.md"
        design_path = self.output / "design.json"
        text = report.read_text(encoding="utf-8")
        self.assertIn("ec50 (nM)", text)
        self.assertIn("serum\\_crp (mg/L)", text)
        for marker, altered in [
                ("The primary coefficient is dose\\_mg.", "The primary coefficient is baseline."),
                ("Hedges’ g = ", "Hedges’ g = 9.0, originally "),
                ("Records above 4/n = [18, 23].", "Records above 4/n = []."),
                ("ec50 (nM)", "ec50 (μM)"),
                ("Ramsey RESET with squared fitted values gives F = ", "Reset F = 99.0 instead of ")]:
            with self.subTest(changed=marker):
                self.assertIn(marker, text)
                report.write_bytes(text.replace(marker, altered, 1).encode("utf-8"))
                design = read_record(design_path)
                design["file_sha256"][report.name] = hashlib.sha256(report.read_bytes()).hexdigest()
                write_record(design_path, design)
                self.audit(success=False)

    def test_csv_subset_and_declared_arm_direction(self):
        with (self.input / "cohort.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(HEADERS)
            writer.writerows(trial_rows())
        self.database.unlink()
        self.case["trial_table"] = "cohort.csv"
        pair = self.case["hypotheses"][5]
        pair["levels"] = ["1", "2"]
        self.case["hypotheses"] = [pair]
        self.case["output_contract"] = {"armContrast": "number"}
        self.case["field_links"] = {"armContrast": "tests.response.risk_difference"}
        self.save()
        before = self.seals()
        tests = self.complete()
        self.assertEqual(list(tests), ["response"])
        self.assertEqual(tests["response"]["cells"], [[2, 6], [6, 2]])
        self.assertAlmostEqual(tests["response"]["odds_ratio"], 1 / 9)
        self.assertEqual(read_record(self.output / "result.json")["armContrast"], -0.5)
        self.assertEqual(self.seals(), before)

    def test_missing_selector_keeps_checkpoint_partial(self):
        self.case["field_links"]["doseSlope"] = "tests.curve.coefficients.unobserved"
        self.save()
        for command in ("inspect-cols", "run-tests", "make-report"):
            if self.step(command, success=None):
                break
        else:
            self.fail("An unresolved slope selector was accepted")
        self.partial()
        self.audit(success=False)

    def test_uninspected_and_revised_trials_cannot_enter_modeling(self):
        self.step("run-tests", success=False)
        self.step("inspect-cols")
        self.partial()
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("UPDATE subjects SET serum_crp='10.7' WHERE participant='0001'")
            db.commit()
        self.step("run-tests", success=False)
        self.partial()

    def test_unknown_duplicate_or_incomplete_hypotheses_are_refused(self):
        valid = self.case["hypotheses"][0]
        bad_cases = {"unknown": [dict(valid, method="pick_best_p")],
                     "duplicate": [valid, copy.deepcopy(valid)],
                     "no_arm": [{key: val for key, val in valid.items() if key != "arm"}],
                     "missing_column": [dict(valid, response="uncollected_serum")]}
        self.case["output_contract"] = {"size": "integer"}
        self.case["field_links"] = {"size": "tests.omnibus.groups.1.n"}
        for label, plan in bad_cases.items():
            with self.subTest(problem=label):
                self.case["hypotheses"] = plan
                self.save()
                if not self.step("inspect-cols", success=None):
                    self.step("run-tests", success=False)
                self.partial()


if __name__ == "__main__":
    unittest.main()
