"""Unit tests for language locking, 4 scenarios, glossary enforcement, and scientific text folding."""

import sys

sys.dont_write_bytecode = True

import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.contract_io import scientific_text_equal
from lib.probe_and_plan import (
    balanced_two_line_wrap,
    compile_edit_plan,
    detect_target_language,
)


class TestPlanAndScientificText(unittest.TestCase):
    def _base_inspect(self, terms=None):
        return {
            "status": "completed",
            "case_id": "PV-TEST-01",
            "original_figure": "/input/original.png",
            "recommended_channel": "native_image_edit",
            "width": 800,
            "height": 600,
            "aspect_ratio": 1.3333,
            "dominant_palette": ["#FFFFFF", "#1B4F72"],
            "terms": terms or {},
            "font_rules": {"font_family": "Arial"},
        }

    def test_chinese_prompt_locks_english_figure_language(self):
        lang, reason = detect_target_language(
            explicit_target=None,
            source_language="en",
            task_instruction="请帮我把图里 PCE 拼写错字改对，保留其余英文标签",
            translate_requested=False,
        )
        self.assertEqual(lang, "en")
        self.assertEqual(reason, "locked_to_source_language")

    def test_chinese_translation_requires_100_percent_glossary(self):
        terms = {"PCE": "光电转换效率", "Voc": "开路电压", "FF": "填充因子"}
        spec_incomplete = {
            "source_language": "en",
            "instruction": "请全图翻译成中文",
            "edits": [
                {"id": "e1", "action": "edit", "source_text": "PCE (%)", "target_text": "光电转换效率 (%)"},
                {"id": "e2", "action": "edit", "source_text": "Voc (V)", "target_text": "开路电压 (V)"},
            ],
        }
        plan_bad = compile_edit_plan(self._base_inspect(terms), spec_incomplete)
        self.assertEqual(plan_bad["status"], "partial")
        self.assertTrue(any("glossary_translation_incomplete" in e for e in plan_bad["hard_errors"]))
        self.assertEqual(len(plan_bad["missing_terms"]), 1)

        spec_complete = dict(spec_incomplete)
        spec_complete["edits"] = spec_incomplete["edits"] + [
            {"id": "e3", "action": "edit", "source_text": "FF (%)", "target_text": "填充因子 (%)"}
        ]
        plan_ok = compile_edit_plan(self._base_inspect(terms), spec_complete)
        self.assertEqual(plan_ok["status"], "completed")
        self.assertEqual(plan_ok["target_language"], "zh")
        self.assertEqual(plan_ok["missing_terms"], [])

    def test_qualifier_drop_is_blocked(self):
        spec = {
            "source_language": "en",
            "target_language": "en",
            "edits": [
                {
                    "id": "t1",
                    "action": "edit",
                    "source_text": "Pervoskite Film Stability at 380 K (n = 12, ± 0.4%)",
                    "target_text": "Perovskite Film Stability",
                }
            ],
        }
        plan = compile_edit_plan(self._base_inspect(), spec)
        self.assertEqual(plan["status"], "partial")
        self.assertTrue(any("qualifier_dropped" in e for e in plan["hard_errors"]))

    def test_balanced_two_line_wrap_keeps_units_intact(self):
        lines = balanced_two_line_wrap(
            "Perovskite Solar Cell PV-007 Efficiency at 380 K under 100 mW/cm²",
            max_line_chars=36,
        )
        self.assertEqual(len(lines), 2)
        self.assertIn("100 mW/cm²", lines[1])
        self.assertLessEqual(abs(len(lines[0]) - len(lines[1])), 16)

    def test_safe_unicode_folding_and_strict_sub_superscripts(self):
        ok1, _ = scientific_text_equal("d = 0.5 μm at 85 °C (−0.2 V)", "d = 0.5 µm at 85 ℃ (-0.2 V)")
        self.assertTrue(ok1)

        ok2, reason2 = scientific_text_equal("CO₂ / Jsc (mA/cm²)", "CO2 / Jsc (mA/cm2)")
        self.assertFalse(ok2)
        self.assertEqual(reason2, "sub_superscript_mismatch")

        ok3, reason3 = scientific_text_equal("Trap Density (cm⁻³)", "Trap Density (cm-3)")
        self.assertFalse(ok3)
        self.assertEqual(reason3, "sub_superscript_mismatch")


if __name__ == "__main__":
    unittest.main()
