"""Unit tests for slide-count/duration resolution, PDF edge cases, AST computed_metrics, and notes overlap."""

import sys

sys.dont_write_bytecode = True

import contextlib
import tempfile
import unittest
from pathlib import Path

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf  # type: ignore
except ImportError:
    pymupdf = None

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.deck_builder import verify_slide_evidence_and_metrics
from lib.ingest_and_profile import (
    crop_pdf_figure_same_column_240dpi,
    decode_pct_path,
    ingest_paper_source,
    resolve_slide_count_and_duration,
)


class TestIngestMetricsAndNotes(unittest.TestCase):
    def test_pct_decoder_and_slide_count_duration_scopes(self):
        self.assertEqual(decode_pct_path("ppt/media/%E5%85%89%E4%BC%8F%20fig.png"), "ppt/media/光伏 fig.png")

        c1 = resolve_slide_count_and_duration({"constraints": {"max_slides": 8, "duration_minutes": 10}})
        self.assertEqual(c1["slide_count"], 8)
        self.assertEqual(c1["duration_seconds"], 600)

        c2 = resolve_slide_count_and_duration({"output_contract": {"page_count": 5, "duration_seconds": 420}})
        self.assertEqual(c2["slide_count"], 5)
        self.assertEqual(c2["duration_seconds"], 420)

    def test_evidence_ast_computed_metrics_cover_case_id_and_notes_overlap(self):
        ingest_idx = {
            "pages": [{"page": 1, "text": "Device PV-007 reached PCE 24.6% vs 19.6% control at 380 K."}]
        }
        good_plan = {
            "slides": [
                {"kind": "cover", "title": "PV Thin-Film Report"},
                {
                    "kind": "content",
                    "title": "380 K improves PCE by 5.0%",
                    "bullets": ["Device PV-007 reached PCE 24.6% vs 19.6% control at 380 K"],
                    "evidence": [{"source": "p.pdf", "page": 1, "quote": "Device PV-007 reached PCE 24.6%", "kind": "measured"}],
                    "computed_metrics": [{"name": "gain", "value": 5.0, "formula": "a - b", "inputs": {"a": 24.6, "b": 19.6}}],
                    # Intentionally parrot body text to trigger body-notes duplication warning
                    "speaker_notes": {"opening": "380 K improves PCE by 5.0% Device PV-007 reached PCE 24.6% vs 19.6% control at 380 K"},
                },
            ]
        }
        ok = verify_slide_evidence_and_metrics(good_plan, ingest_idx, exact_slide_count=2, case_id="INTERNAL-99")
        self.assertTrue(ok["passed"], ok)
        self.assertTrue(any("notes_body_high_duplication" in w for w in ok["warnings"]))

        # Fault injection: cover contains case_id + wrong computed_metric + wrong slide count + ungrounded quote
        bad_plan = {
            "slides": [
                {"kind": "cover", "title": "Report for INTERNAL-99"},
                {
                    "kind": "content",
                    "title": "Slide 2",
                    "evidence": [{"source": "p.pdf", "page": 1, "quote": "FABRICATED QUOTE NOT IN PAPER"}],
                    "computed_metrics": [{"name": "gain", "value": 9.9, "formula": "a - b", "inputs": {"a": 24.6, "b": 19.6}}],
                },
            ]
        }
        bad = verify_slide_evidence_and_metrics(bad_plan, ingest_idx, exact_slide_count=3, case_id="INTERNAL-99")
        self.assertFalse(bad["passed"])
        errs = "\n".join(bad["hard_errors"])
        self.assertIn("slide_count_contract_mismatch", errs)
        self.assertIn("cover_contains_internal_case_id", errs)
        self.assertIn("ungrounded_evidence_quote", errs)
        self.assertIn("computed_metric_mismatch", errs)

    def test_scanned_zero_text_pdf_and_240dpi_rotated_crop(self):
        if pymupdf is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Zero text layer scanned PDF -> honest degradation
            scan_pdf = root / "scanned.pdf"
            d1 = pymupdf.open()
            pg = d1.new_page(width=400, height=500)
            pg.draw_rect(pymupdf.Rect(40, 40, 200, 200), color=(0, 0, 0))
            d1.save(str(scan_pdf))
            d1.close()
            res_scan = ingest_paper_source(scan_pdf)
            self.assertEqual(res_scan["status"], "partial")
            self.assertEqual(res_scan["error"], "pdf_no_text_layer_scanned")

            # Rotated page with caption -> 240 DPI same-column crop
            rot_pdf = root / "rotated.pdf"
            d2 = pymupdf.open()
            pg2 = d2.new_page(width=595, height=842)
            pg2.set_rotation(90)
            pg2.draw_rect(pymupdf.Rect(50, 60, 320, 220), color=(0.1, 0.4, 0.7), width=2)
            pg2.insert_text((50, 250), "Fig. 2: EQE spectrum of PV-007", fontsize=11)
            d2.save(str(rot_pdf))
            d2.close()
            crop_png = root / "crop.png"
            cr = crop_pdf_figure_same_column_240dpi(rot_pdf, 1, "Fig. 2", crop_png, dpi=240)
            self.assertTrue(cr["cropped"])
            self.assertEqual(cr["dpi"], 240)
            self.assertEqual(cr["rotation"], 90)
            self.assertTrue(crop_png.is_file())


if __name__ == "__main__":
    unittest.main()
