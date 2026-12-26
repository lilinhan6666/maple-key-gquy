import sys; sys.dont_write_bytecode = True

"""Offline mirrors of language, glossary and native editing decisions."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    import _figure_config as config
    from _lettering import plan
    from _proof_inputs import commit, instructions, manifest, read_specs, unpack
    from _scratch import Scratch


class IntakeUpgrade(unittest.TestCase):
    def setUp(self):
        temp = Scratch(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.source, self.work, self.out = [Path(temp.name)/d for d in ("input", "work", "output")]
        self.source.mkdir()
        self.case = {"case_id": "assay"}
        self.scope = {}

    def compile(self, size=(1160, 340)):
        commit(self.source/"case.json", self.case)
        commit(self.source/"capability_scope.json", self.scope)
        before = manifest(self.source)
        config.discover(self.source, self.work, self.out)
        self.assertEqual(before, manifest(self.source))
        self.assertFalse(self.out.exists())
        case = config.defaults(self.case, self.source)
        scope, font, terms = read_specs(self.source, case, before, size)
        case = config.located(case, size, terms)
        ledger = plan(case, scope, font, terms, *size)
        prompt = instructions(case["language"], font, ledger, case["scenario"], case["protected_terms"], size)
        return unpack(self.work/"starter.json"), ledger, prompt

    def test_language_settings_and_english_typo_in_a_chinese_brief(self):
        for key, value, expected in (
            ("requested_language_mode", "zh", "zh"), ("language_mode", "zh-CN", "zh"),
            ("output_language", "English only", "en"), ("target_language", "中文", "zh"),
            ("edition", "bilingual", "en-zh"), ("allowed_languages", ["zh"], "zh"),
            ("language_order", ["zh", "en"], "zh-en"), ("bilingual_order", "en_first", "en-zh"),
        ):
            for docs in (({key: value}, {}), ({}, {key: value})):
                with self.subTest(docs=docs):
                    self.assertEqual(config.language_lock(*docs), expected)
        self.scope["requested_language_mode"] = "en"
        self.case["labels"] = [{"original": "Clincal outcome", "replacement": "Clinical outcome"}]
        commit(self.source/"task.md", "仅修正临床结局标签中的拼写错误，保持图中英文。")
        commit(self.source/"font_rules.json", {"family": "Arial", "size_px": 20})
        starter, ledger, prompt = self.compile()
        self.assertEqual((starter["scenario"], starter["language"]), ("targeted_typo", "en"))
        self.assertEqual(starter["font_rules"]["size_px"], 20)
        self.assertTrue(ledger[0]["unlocated"])
        self.assertIn("Clinical outcome", prompt)
        self.assertIn("Never translate", prompt)
        self.assertNotIn("临床", prompt)
        self.assertIn("临床", (self.work/"figure_digest.md").read_text(encoding="utf-8"))

    def test_chinese_flowchart_collects_sections_and_omits_absent_labels(self):
        self.scope.update(requested_language_mode="zh")
        self.case.update(language="en", labels=[{"original": "PCR"}])
        terms = {"confirmed_translations": {"Enrollment": "入组", "PCR": "禁用译文"},
                 "translations": [{"source": "Follow-up", "target": "随访"}],
                 "mapping": {"Screening": "筛查"}, "glossary_map": {"Serum": {"zh": "血清"}},
                 "terms": [{"entries": [{"en": "Testing", "zh": "检测"}]}],
                 "glossary": {"labels": [["Control", "对照"], ["Visit", "访视"]]},
                 "keep_as_english": ["PCR", {"term": "ELISA"}], "do_not_translate": {"CRP": True},
                 "group": {"preserve_english": "DNA、RNA", "protected_terms": ["IgG"]},
                 "not_in_figure": ["Visit"]}
        commit(self.source/"terms.json", terms)
        commit(self.source/"terms.csv", "source,target,in_figure\nOutcome,结局,true\nPlacebo,安慰剂,false\n")
        starter, ledger, prompt = self.compile()
        self.assertEqual(starter["language"], "zh")
        self.assertEqual(starter["scenario"], "glossary_translate")
        self.assertEqual(set(starter["protected_terms"]), {"PCR", "ELISA", "CRP", "DNA", "RNA", "IgG"})
        self.assertEqual(ledger[0]["action"], "keep")
        self.assertEqual({r["original"] for r in ledger if r.get("not_in_figure")}, {"Visit", "Placebo"})
        for term in ("入组", "随访", "筛查", "血清", "检测", "对照", "结局"):
            self.assertIn(term, prompt)
        for term in ("访视", "Visit", "Placebo", "安慰剂", "禁用译文"):
            self.assertNotIn(term, prompt)
        for term in ("keep_as_english", *starter["protected_terms"]):
            self.assertIn(term, prompt)
            self.assertIn(term, (self.work/"figure_digest.md").read_text(encoding="utf-8"))

    def test_large_confirmed_table_and_bilingual_order(self):
        rows = [{"original": f"Group {i}", "target": f"组 {i}"} for i in range(8)]
        commit(self.source/"terms.json", {"study": {"confirmed_translations": rows}})
        starter, _, _ = self.compile()
        self.assertEqual((starter["language"], starter["scenario"]), ("zh", "glossary_translate"))
        self.scope.update(requested_language_mode="bilingual", language_order=["zh", "en"])
        starter, ledger, prompt = self.compile()
        self.assertEqual(starter["language_order"], ["zh", "en"])
        self.assertEqual(ledger[0]["lines"], ["组 0", "Group 0"])
        self.assertIn("Chinese above English", prompt)
        self.assertEqual(config.scenario_of({"language": "en"}, confirmed=8), "glossary_translate")

    def test_wide_banner_three_corrections_and_literal_scientific_glyphs(self):
        self.case["labels"] = [{"original": old, "replacement": new} for old, new in (
            ("CO2", "CO₂"), ("10^-3", "10⁻³"), ("Exposur", "Exposure"))]
        starter, ledger, prompt = self.compile((2200, 250))
        self.assertEqual(starter["scenario"], "formula_fix")
        self.assertEqual([entry["expected"] for entry in ledger], ["CO₂", "10⁻³", "Exposure"])
        self.assertIn("2200 × 250", prompt)
        for glyph in ("CO₂", "10⁻³", "μ", "µ", "−", "±", "≤", "°C", "Δ", "×"):
            self.assertIn(glyph, prompt)

    def test_roadmap_keeps_scientific_groups_and_deletes_only_the_threshold(self):
        title = "Clinical pathway for serum CO₂ at 37 °C (n = 6) and follow-up outcomes at p < 0.05"
        self.case["labels"] = [{"action": "wrap", "original": title},
                               {"action": "erase", "original": "Threshold ≤ 5 µM"}]
        starter, ledger, prompt = self.compile()
        self.assertEqual(starter["scenario"], "long_title_and_delete")
        self.assertEqual(len(ledger[0]["lines"]), 2)
        self.assertEqual(ledger[1]["lines"], [])
        for phrase in ("37 °C", "(n = 6)", "p < 0.05", "CO₂"):
            self.assertTrue(any(phrase in line for line in ledger[0]["lines"]))
        self.assertIn("Threshold ≤ 5 µM", prompt)
        self.assertIn("without ghost ink", prompt)

    def test_yaml_preserves_routing_and_env_references_without_literal_credentials(self):
        env = self.source/"environment"
        env.mkdir()
        commit(env/"resources.yaml", """tools:
  - name: native-retouch
    capability_class: EDIT
    model: text-editor
    endpoint: https://example.invalid/v1
    api_key_env: LOCAL_EDIT_KEY
    token_var: localToken
    auth_name: localHeader
    password: ${PASSWORD_REF}
    secret: SERVICE_SECRET
    api_key: &private abcd1234
    alias: *private
  - name: panel-reader
    class: VISION
    token: '9876test'
""")
        starter, _, prompt = self.compile()
        self.assertEqual(starter["resource_capabilities"], {"EDIT": True, "VISION": True})
        digest = (self.work/"figure_digest.md").read_text(encoding="utf-8")
        for text in ("native-retouch", "text-editor", "https://example.invalid/v1", "api_key_env",
                     "LOCAL_EDIT_KEY", "localToken", "localHeader", "${PASSWORD_REF}", "SERVICE_SECRET", "panel-reader"):
            self.assertIn(text, digest)
            self.assertNotIn(text, prompt)
        for path in self.work.rglob("*"):
            if path.is_file():
                for credential in (b"abcd1234", b"9876test"):
                    self.assertNotIn(credential, path.read_bytes())


if __name__ == "__main__":
    unittest.main()
