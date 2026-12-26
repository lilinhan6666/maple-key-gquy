import sys; sys.dont_write_bytecode = True

"""Human-readable review tables assembled from the auditable study population."""
import argparse
import html
import json
import math
import statistics
from collections import defaultdict

from _bundle import csv_bytes


REVIEW_FILES = {"raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv", "posthoc.csv",
                "assumptions.json", "analysis_evidence.json", "figures/overview.svg"}


def encode(obj):
    return (json.dumps(obj, sort_keys=True, allow_nan=False, indent=2, ensure_ascii=False)+"\n").encode()


def mark_extremes(numbers):
    """Return robust screening flags without deleting observations or creating thresholds for zero MAD."""
    if len(numbers) < 4:
        return {}
    values = [v for _, v in numbers]
    lo, _, hi = statistics.quantiles(values, method="inclusive")
    center = statistics.median(values)
    scale = statistics.median(abs(x-center) for x in values)
    result = {}
    for i, x in numbers:
        reason = []
        if x < lo-1.5*(hi-lo) or x > hi+1.5*(hi-lo):
            reason.append("tukey")
        if scale and 0.6744897501960817*abs(x-center)/scale > 3.5:
            reason.append("modified_z")
        if reason:
            result[i] = reason
    return result


def predictor_advisories(rows, plans, declared):
    candidates = set()
    for plan in plans:
        selected = plan.get("predictors", plan.get("covariates", plan.get("x", [])))
        candidates.update([selected] if isinstance(selected, str) else selected or [])
    notes = []
    for name in sorted(candidates-set(declared or {})):
        try:
            values = {float(r[name]) for r in rows if r.get(name)}
        except (ValueError, OverflowError):
            continue
        if 2 <= len(values) <= 6 and all(v.is_integer() for v in values):
            notes.append(f"{name} has {len(values)} integer levels and no declared role. "
                         "Confirm its numeric coding against the study dictionary.")
    return notes


def select_auto(plan, rows, roles):
    """Resolve a declared design before estimating effects. Never select on the observed p-value."""
    if plan.get("method") != "auto":
        return plan
    if plan.get("before") or plan.get("time") or plan.get("visit"):
        chosen = "wilcoxon" if plan.get("ordinal") else "paired_t"
    elif plan.get("predictors"):
        chosen = "ols"
    elif plan.get("group"):
        key = plan["group"]
        labels = plan.get("levels") or sorted({r[key] for r in rows if r[key]})
        categorical = roles.get(plan.get("outcome")) in ("categorical", "binary", "coded_group", "text")
        if plan.get("event") is not None or plan.get("type") == "categorical" or categorical:
            chosen = "chi_square"
        elif plan.get("ordinal"):
            chosen = "mann_whitney" if len(labels) == 2 else "kruskal"
        else:
            chosen = "welch_t" if len(labels) == 2 else "welch_anova"
    elif plan.get("x") and plan.get("y"):
        chosen = "spearman" if plan.get("ordinal") else "pearson"
    elif plan.get("outcome"):
        chosen = "describe"
    else:
        raise ValueError("Automatic selection needs a declared outcome, pair or association")
    plan = dict(plan, method=chosen, requested_method="auto")
    if plan.get("type") == "auto":
        del plan["type"]
    return plan


def quality_table(raw, ledger):
    held = {r["record"]: r["first_record"] for r in ledger["duplicates"]}
    flags = defaultdict(lambda: defaultdict(list))
    for name in ("missing", "mismatches", "outliers"):
        for entry in ledger[name]:
            key = entry["column"]
            if entry.get("methods"):
                key += " ["+",".join(entry["methods"])+"]"
            flags[entry["record"]][name].append(key)
    rows = []
    for i in range(1, len(raw)+1):
        def cells(label):
            return " | ".join(sorted(flags[i][label]))
        rows.append([i, cells("missing"), held.get(i, ""), cells("mismatches"), cells("outliers")])
    return csv_bytes(["record", "missing", "duplicate_of", "mismatches", "outliers"], rows)


def describe(points, analysis_id):
    groups = defaultdict(list)
    for point in points:
        groups[point["group"]].append(point["y"])
    for group, vals in groups.items():
        yield [analysis_id, group, len(vals), statistics.fmean(vals),
               statistics.stdev(vals) if len(vals) > 1 else None, statistics.median(vals), min(vals), max(vals)]


def review_assumptions(entry):
    test = entry["method"]
    info = {"method": test, "n": entry["n"], "independence": "Confirm sampling units in the study design."}
    if entry["type"] == "categorical":
        info.update(min_expected=entry.get("min_expected"), test_used=entry.get("test_used"),
                    event=entry.get("event"), categories=entry.get("categories"))
    elif test == "ols":
        info.update(covariance="HC3", cooks_threshold=4/entry["n"] if entry["n"] else None,
                    influential=entry.get("influential"), reset2=entry.get("reset2"), refit=entry.get("refit"))
    elif test in ("pearson", "spearman"):
        info.update(interval=entry.get("ci_method"), distinct_x=len({p["x"] for p in entry["points"]}),
                    distinct_y=len({p["y"] for p in entry["points"]}))
    else:
        try:
            from scipy import stats
        except ImportError:
            stats = None
        groups = defaultdict(list)
        for p in entry["points"]:
            groups[p["group"] or "included"].append(p["y"])
        info["shapiro_p"] = {}
        for label, values in groups.items():
            usable = stats is not None and 3 <= len(values) <= 5000 and len(set(values)) > 1
            info["shapiro_p"][label] = float(stats.shapiro(values)[1]) if usable else None
        info["levene_median_p"] = None
        if stats is not None and len(groups) >= 2 and all(len(g) >= 2 for g in groups.values()):
            deviations = []
            for values in groups.values():
                center = statistics.median(values)
                deviations.append([abs(v-center) for v in values])
            if any(len(set(dev)) > 1 for dev in deviations):
                value = float(stats.levene(*groups.values(), center="median")[1])
                if math.isfinite(value):
                    info["levene_median_p"] = value
    return info


def overview(entries):
    height = 45+len(entries)*40
    width = 760
    max_n = max(1, *(e["n"] for e in entries))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<g font-family="sans-serif" font-size="13" fill="#102535">',
             '<text x="12" y="21" font-weight="bold">Included observations by analysis</text>']
    for i, entry in enumerate(entries):
        y = 49+40*i
        extent = 402*entry["n"]/max_n
        label = html.escape(entry["analysis_id"])
        compact = label if len(label) <= 30 else html.escape(entry["analysis_id"][:27])+"…"
        parts.extend([f'<text x="12" y="{y}"><title>{label}</title>{compact}</text>',
                      f'<rect x="270" y="{y-14}" height="18" width="{extent:.4f}" fill="#0072B2"/>',
                      f'<text x="{280+extent:.4f}" y="{y}">{entry["n"]}</text>'])
    return ("\n".join(parts+["</g></svg>", ""])).encode()


def tables(raw, cleaned, columns, ledger, entries, assumptions, evidence):
    all_columns = [*columns, *sorted(set(cleaned[0])-set(columns))]
    def data(records, names):
        return csv_bytes(names, ([r[k] for k in names] for r in records))
    comparisons, summaries = [], []
    for entry in entries:
        tag = entry["analysis_id"]
        if entry.get("categories"):
            for label, counts in zip(entry["levels"], entry["cells"]):
                for category, n in zip(entry["categories"], counts):
                    summaries.append([tag, label+" / "+category, n, None, None, None, None, None])
        else:
            summaries.extend(describe(entry["points"], tag))
        for c in entry.get("post_hoc", []):
            comparisons.append([tag, c["method"], *c["levels"], c["estimate"], c["p_value"], c["p_holm"]])
    return {"raw_snapshot.csv": data(raw, columns), "cleaned.csv": data(cleaned, all_columns),
            "row_quality.csv": quality_table(raw, ledger),
            "descriptives.csv": csv_bytes(["analysis_id", "group", "n", "mean", "sd", "median", "min", "max"], summaries),
            "posthoc.csv": csv_bytes(["analysis_id", "method", "first", "second", "estimate", "p_value", "p_holm"],
                                     comparisons),
            "assumptions.json": encode(assumptions), "analysis_evidence.json": encode(evidence),
            "figures/overview.svg": overview(entries)}


def review(frozen, primary, plans, bundle, losses, warnings):
    entries = bundle["analyses"]
    assumptions = {entry["analysis_id"]: review_assumptions(entry) for entry in entries}
    evidence = {"source_hashes": frozen["sources"], "subject": frozen["subject"],
                "column_roles": frozen["column_roles"], "analyses": entries, "design": plans,
                "warnings": warnings, "exclusions": losses, "raw_n": len(frozen["raw"]),
                "primary_n": len(primary), "duplicate_sensitivity": bundle.get("retained_duplicates")}
    return tables(frozen["raw"], primary, frozen["source_columns"], frozen["ledger"], entries, assumptions, evidence)


def legacy_review(records, profile, design, findings, ledger):
    entries, assumptions = [], {}
    for plan in design["hypotheses"]:
        tag = plan["tag"]
        result = findings[tag]
        points = []
        for i in result["used"]:
            row = records[i-1]
            y = row[plan["response"]]
            points.append({"group": row.get(plan.get("arm"), ""),
                           "y": int(y == plan["event"]) if plan["method"] == "fisher" else float(y)})
        entries.append({"analysis_id": tag, "n": len(points), "points": points})
        assumptions[tag] = {k: result[k] for k in ("shapiro", "levene", "reset2", "influential", "notes") if k in result}
    flags = dict(ledger, outliers=[])
    for col in records[0]:
        values = []
        for i, row in enumerate(records, 1):
            try:
                v = float(row[col])
            except ValueError:
                continue
            if math.isfinite(v):
                values.append((i, v))
        for i, methods in mark_extremes(values).items():
            flags["outliers"].append({"column": col, "record": i, "methods": methods})
    evidence = {"source_hashes": design["input_sha256"], "tests": findings, "design": design["hypotheses"],
                "column_roles": {k: info["role"] for k, info in profile["headings"].items()},
                "raw_n": len(records), "primary_n": len(records),
                "duplicate_handling": "Original hypotheses retain all rows and use test-specific exclusions."}
    return tables(records, records, list(records[0]), flags, entries, assumptions, evidence)


if __name__ == "__main__":
    argparse.ArgumentParser(description="Clinical review tables and assumption diagnostics.").parse_args()
