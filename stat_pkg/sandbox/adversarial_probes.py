"""Six offline adversarial fault-injection guardrail probes for pv-stat-audit (synthetic, non-official)."""

import sys

sys.dont_write_bytecode = True

import csv
import json
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from lib.inference_and_svg import run_confirmatory_test
from lib.ingest_and_quality import query_frozen_sqlite


def _mk_tmp(tag: str) -> Path:
    d = Path(tempfile.gettempdir()) / f"pv_stat_probe_{tag}_{secrets.token_hex(6)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_cli(args: list) -> subprocess.CompletedProcess:
    cli = PKG_ROOT / "scripts" / "stat_audit_cli.py"
    return subprocess.run([sys.executable, "-B", str(cli)] + args, capture_output=True, text=True, check=False)


def probe_1_missing_never_zero_filled_and_tamper_caught() -> None:
    """Missing values stay blank in cleaned.csv (real 0 preserved); tampering missing cell to 0 caught by verify."""
    root = _mk_tmp("p1")
    try:
        in_d, work_d, out_d = root / "in", root / "work", root / "out"
        in_d.mkdir()
        (in_d / "pv.csv").write_text(
            "device_id,grp,pce\nPV-1,A,24.2\nPV-2,A,24.5\nPV-3,A,0.0\nPV-4,A,\nPV-5,B,19.4\nPV-6,B,19.7\nPV-7,B,19.9\n",
            encoding="utf-8",
        )
        plan_p = root / "plan.json"
        plan_p.write_text(json.dumps({"sources": {"d": {"path": "pv.csv"}}, "tests": [{"id": "t1", "table": "d", "method": "welch_t", "value_col": "pce", "group_col": "grp"}]}), encoding="utf-8")
        assert _run_cli(["analyze", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(plan_p)]).returncode == 0
        with (out_d / "cleaned.csv").open("r", encoding="utf-8", newline="") as f:
            crows = list(csv.DictReader(f))
        assert crows[2]["pce"] == "0.0" and crows[3]["pce"] == ""
        # Inject forbidden 0-imputation into cleaned.csv -> verify must catch!
        crows[3]["pce"] = "0"
        with (out_d / "cleaned.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["device_id", "grp", "pce"])
            w.writeheader()
            w.writerows(crows)
        rv = _run_cli(["verify", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(plan_p)])
        assert rv.returncode == 2
        vrep = json.loads((work_d / "verify_report.json").read_text(encoding="utf-8"))
        assert any("missing_imputed_in_cleaned" in e for e in vrep["hard_errors"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_2_sqlite_write_blocked_and_whitelist_pragma_allowed() -> None:
    """SQLite authorizer blocks DELETE/INSERT/DROP and unwhitelisted PRAGMA, allows SELECT/WITH/table_info."""
    root = _mk_tmp("p2")
    try:
        db = root / "pv.sqlite"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE cells (id TEXT, pce REAL);")
        conn.execute("INSERT INTO cells VALUES ('PV-1', 24.5), ('PV-2', 23.8);")
        conn.commit()
        conn.close()
        ok_p = query_frozen_sqlite(db, "PRAGMA table_info(cells);")
        assert len(ok_p["rows"]) == 2
        for bad_sql in ("DELETE FROM cells;", "INSERT INTO cells VALUES ('X', 1.0);", "PRAGMA writable_schema = ON;"):
            blocked = False
            try:
                query_frozen_sqlite(db, bad_sql)
            except ValueError:
                blocked = True
            assert blocked, f"SQLite write/bad pragma was not blocked: {bad_sql}"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_3_integer_group_code_blocked_in_ols_and_honored_via_column_roles() -> None:
    """Integer-coded Wine/recipe 1/2/3 blocked from continuous OLS and handled properly via column_roles + describe/auto/rxc."""
    rows = [
        {"id": f"S{i}", "wine_class": str((i % 3) + 1), "tier": ["low", "mid", "high"][i % 3], "pce": str(19.0 + (i % 3) * 2.5 + 0.1 * (i // 3))}
        for i in range(18)
    ]
    blocked = False
    try:
        run_confirmatory_test(rows, {"id": "bad", "method": "ols", "y": "pce", "x": ["wine_class"]}, ["wine_class"])
    except ValueError as exc:
        blocked = "low_cardinality_integer_group_used_as_continuous" in str(exc)
    assert blocked

    r_auto = run_confirmatory_test(rows, {"id": "a1", "method": "auto", "value_col": "pce", "group_col": "wine_class"}, ["wine_class"])
    assert r_auto["requested_method"] == "auto" and r_auto["selected_method"] in ("anova", "welch_anova", "kruskal")
    r_rxc = run_confirmatory_test(rows, {"id": "c1", "method": "chi_square", "row_col": "wine_class", "col_col": "tier"}, ["wine_class"])
    assert r_rxc["shape"] == "3x3" and r_rxc["cramers_v"] > 0.9


def probe_4_tampered_pvalue_and_svg_fingerprint_caught() -> None:
    """verify recomputes raw inputs and rejects both fabricated p_value and tampered figures/*.svg fingerprint."""
    root = _mk_tmp("p4")
    try:
        in_d, work_d, out_d = root / "in", root / "work", root / "out"
        in_d.mkdir()
        (in_d / "d.csv").write_text("id,g,v\n1,A,24.1\n2,A,24.4\n3,A,24.6\n4,A,24.3\n5,B,19.1\n6,B,19.4\n7,B,19.6\n8,B,19.3\n", encoding="utf-8")
        plan_p = root / "p.json"
        plan_p.write_text(json.dumps({"sources": {"d": {"path": "d.csv"}}, "tests": [{"id": "t1", "table": "d", "method": "welch_t", "value_col": "v", "group_col": "g"}]}), encoding="utf-8")
        assert _run_cli(["analyze", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(plan_p)]).returncode == 0
        ev_p = out_d / "analysis_evidence.json"
        ev = json.loads(ev_p.read_text(encoding="utf-8"))
        ev["results"][0]["p_value"] = 0.777
        ev_p.write_text(json.dumps(ev), encoding="utf-8")
        svg_p = out_d / "figures" / "t1.svg"
        svg_p.write_text(svg_p.read_text(encoding="utf-8").replace('data-fingerprint="', 'data-fingerprint="BAD'), encoding="utf-8")
        rv = _run_cli(["verify", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d), "--plan", str(plan_p)])
        assert rv.returncode == 2
        errs = "\n".join(json.loads((work_d / "verify_report.json").read_text(encoding="utf-8"))["hard_errors"])
        assert "metric_drift" in errs and "svg_fingerprint_mismatch" in errs
    finally:
        shutil.rmtree(root, ignore_errors=True)


def probe_5_zero_variance_and_sparse_table_honest_stop() -> None:
    """Zero-variance groups and degenerate sparse tables stop honestly with estimation_stopped=True, never NaN."""
    zv = [{"g": "A", "y": "21.0"} for _ in range(4)] + [{"g": "B", "y": "21.0"} for _ in range(4)]
    rz = run_confirmatory_test(zv, {"id": "zv", "method": "welch_t", "value_col": "y", "group_col": "g"}, [])
    assert rz["estimation_stopped"] is True and rz["p_value"] is None
    sp = [{"a": "x", "b": "1"}, {"a": "x", "b": "1"}, {"a": "y", "b": "2"}, {"a": "y", "b": "2"}]
    rs = run_confirmatory_test(sp, {"id": "sp", "method": "chi_square", "row_col": "a", "col_col": "b"}, [])
    assert rs["estimation_stopped"] is True and rs["odds_ratio"] is None


def probe_6_open_contract_finalize_values_and_overwrite_rerun() -> None:
    """Missing open-contract top-level field blocks with exit 2; --finalize-values resolves cleanly on overwrite rerun."""
    root = _mk_tmp("p6")
    try:
        in_d, work_d, out_d = root / "in", root / "work", root / "out"
        in_d.mkdir()
        (in_d / "d.csv").write_text("id,g,v\n1,A,24.1\n2,A,24.4\n3,A,24.6\n4,B,19.1\n5,B,19.4\n6,B,19.6\n", encoding="utf-8")
        (in_d / "case.json").write_text(json.dumps({"case_id": "PV-OPEN-02", "output_contract": {"required_fields": ["case_id", "status", "summary_metric"]}}), encoding="utf-8")
        assert _run_cli(["analyze", "--input-dir", str(in_d), "--work-dir", str(work_d), "--output-dir", str(out_d)]).returncode == 0
        # Finalize without required summary_metric -> exit 2
        assert _run_cli(["finalize", "--input-dir", str(in_d), "--output-dir", str(out_d)]).returncode == 2
        # Supply --finalize-values directly on same output_dir -> overwrites cleanly and passes!
        fv = work_d / "fv.json"
        fv.write_text(json.dumps({"summary_metric": {"delta_pce": 5.0}}), encoding="utf-8")
        r_ok = _run_cli(["finalize", "--input-dir", str(in_d), "--output-dir", str(out_d), "--finalize-values", str(fv)])
        assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
        res = json.loads((out_d / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed" and res["summary_metric"]["delta_pce"] == 5.0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    probes = [
        ("missing_never_zero_filled_and_tamper_caught", probe_1_missing_never_zero_filled_and_tamper_caught),
        ("sqlite_write_blocked_and_pragma_whitelist", probe_2_sqlite_write_blocked_and_whitelist_pragma_allowed),
        ("integer_group_guard_auto_and_rxc_cramers_v", probe_3_integer_group_code_blocked_in_ols_and_honored_via_column_roles),
        ("tampered_pvalue_and_svg_fingerprint_caught", probe_4_tampered_pvalue_and_svg_fingerprint_caught),
        ("zero_variance_and_sparse_table_honest_stop", probe_5_zero_variance_and_sparse_table_honest_stop),
        ("open_contract_finalize_values_overwrite_rerun", probe_6_open_contract_finalize_values_and_overwrite_rerun),
    ]
    passed = 0
    for name, fn in probes:
        fn()
        passed += 1
        print(f"  [PASS] {name}")
    print(f"ADVERSARIAL PROBES: {passed}/{len(probes)} passed")
    return 0 if passed == len(probes) else 2


if __name__ == "__main__":
    raise SystemExit(main())
