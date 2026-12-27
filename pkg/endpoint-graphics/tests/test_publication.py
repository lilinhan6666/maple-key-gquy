import sys; sys.dont_write_bytecode = True
from pathlib import Path as _SourcePath
import runpy as _loader
sys.path.insert(0, str(_SourcePath(__file__).resolve().parents[1]))
Scratch = _loader.run_path(str(_SourcePath(__file__).resolve().parents[1] / "_scratch.py"))["Scratch"]

import contextlib
import hashlib
import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

with contextlib.redirect_stdout(sys.stderr):
    try:
        import pymupdf as pdf
    except ImportError:
        try:
            import fitz as pdf
        except ImportError as exc:
            raise RuntimeError("Install PyMuPDF for the vector evidence fixtures") from exc


CASE = runpy.run_path(str(Path(__file__).with_name("test_charts.py")))


class JournalProof(unittest.TestCase):
    def setUp(self):
        scratch = Scratch()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.case = CASE["prepare"](self.root)
        self.inbox, self.out = self.root/"input", self.root/"output"
        self.case["output_contract"]["pdf"] = "string"
        self.case["title"] = "血清 CRP 变化"
        self.case.update(x="治疗组 code", y="Δ CRP (mg/L)")
        CASE["write_json"](self.inbox/"case.json", self.case)
        data = ("治疗组 code,Δ CRP (mg/L)\n" + "1,0\n2,1\n3,-1\n"*400).encode("utf-16")
        (self.inbox/"serum.csv").write_bytes(data)

    def test_bilingual_constant_arms_and_native_vector_pdf(self):
        CASE["pipeline"](self.root)
        receipt = CASE["payload"](self.out/"result.json")
        self.assertEqual((receipt["N"], receipt["pdf"]), (1200, "figure.pdf"))
        points = CASE["payload"](self.out/"plot.json")["summary"]["points"]
        self.assertEqual([(p["x"], p["n"], p["error"]) for p in points],
                         [("1", 400, 0), ("2", 400, 0), ("3", 400, 0)])
        caption = (self.out/"caption.txt").read_text(encoding="utf-8")
        self.assertIn("N = 1200 observations", caption)
        self.assertIn("样本标准差", caption)
        with pdf.open(str(self.out/"figure.pdf")) as doc:
            self.assertFalse(doc[0].get_images())
            self.assertTrue(doc[0].get_drawings())
            self.assertIn("血清", "".join(doc[0].get_text().split()))

    def test_pdf_tampering_survives_no_reseal(self):
        CASE["pipeline"](self.root)
        with pdf.open(str(self.out/"figure.pdf")) as doc:
            doc[0].draw_rect((10, 10, 260, 130), fill=(1, 1, 1))
            changed = doc.tobytes()
        (self.out/"figure.pdf").write_bytes(changed)
        record = CASE["payload"](self.out/"plot.json")
        record["pdf_sha256"] = hashlib.sha256(changed).hexdigest()
        CASE["write_json"](self.out/"plot.json", record)
        self.assertNotEqual(CASE["check"](self.root, True).returncode, 0)

    def test_secondary_raster_engine_produces_a_real_proof(self):
        fake = self.root/"without_resvg"
        fake.mkdir()
        (fake/"resvg_py.py").write_bytes(b"raise ImportError('unavailable in this clinical fixture')\n")
        env = dict(os.environ, PYTHONPATH=str(fake))
        for action in ("render-chart", "write-caption"):
            result = subprocess.run([sys.executable, "-B", CASE["CLI"], action, "--inbox", "input",
                                     "--publish", "output", "--stage", "work"],
                                    cwd=self.root, env=env, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(CASE["payload"](self.out/"plot.json")["renderer"], "pymupdf")
        self.assertEqual(CASE["check"](self.root, True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
