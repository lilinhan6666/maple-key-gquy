import sys; sys.dont_write_bytecode = True

"""Declared comparisons on source rows. Keep membership independent across outcomes."""
import argparse
import itertools
import math
import statistics
from collections import defaultdict

try:
    import numpy as np
    from scipy import stats
except ImportError:
    np = stats = None


DESIGNS = {
    "describe": ("describe",),
    "group_compare": ("welch_t", "student_t", "mann_whitney", "anova", "welch_anova", "kruskal"),
    "paired_compare": ("paired_t", "wilcoxon"),
    "correlation": ("pearson", "spearman"),
    "ols": ("ols",),
    "categorical": ("fisher", "chi_square"),
}


def _text(value):
    return "" if value is None else str(value).strip()


def _number(value):
    try:
        numeric = float(value) if not isinstance(value, bool) else math.nan
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if math.isfinite(numeric) else None


def _design(spec, rows, subject):
    kind = spec.get("type", spec.get("kind"))
    method = spec.get("method", kind)
    method = {"mwu": "mann_whitney", "hc3": "ols"}.get(method, method)
    aid = spec.get("analysis_id", spec.get("id"))
    if not isinstance(aid, str) or not aid.strip():
        raise ValueError("Give each analysis a nonblank analysis_id")
    key = spec.get("subject", spec.get("subject_key", subject))
    group = spec.get("group", spec.get("group_by", spec.get("treatment")))
    visit = spec.get("time", spec.get("visit"))
    endpoint = spec.get("outcome", spec.get("value", spec.get("response", spec.get("y"))))
    levels = spec.get("levels", spec.get("groups"))
    if group and levels is None and method not in ("paired_t", "wilcoxon"):
        levels = list(dict.fromkeys(_text(r.get(group)) for r in rows if _text(r.get(group))))
    if levels is not None:
        if not isinstance(levels, list) or not all(isinstance(x, (str, int, float)) for x in levels):
            raise ValueError("levels must be a list of distinct labels")
        levels = [_text(x) for x in levels]
        if len(levels) != len(set(levels)) or not all(levels):
            raise ValueError("Duplicate or empty level")
    if method == "welch":
        method = "welch_anova" if levels and len(levels) > 2 else "welch_t"
    chosen = next((t for t, names in DESIGNS.items() if method in names), None)
    if not chosen or (kind and kind != chosen):
        raise ValueError("Unknown or incompatible analysis type and method")
    predictors = []
    if chosen == "paired_compare":
        if visit:
            levels = levels or [_text(spec.get("before")), _text(spec.get("after"))]
            if len(levels) != 2 or not all(levels) or levels[0] == levels[1]:
                raise ValueError("Long-format pairs require two distinct ordered visits")
            fields = [visit, endpoint]
        else:
            fields = [spec.get("before", spec.get("x")), spec.get("after", spec.get("y"))]
    elif chosen == "correlation":
        fields = [spec.get("x"), spec.get("y")]
    elif chosen == "ols":
        predictors = spec.get("predictors", spec.get("x"))
        if isinstance(predictors, str):
            predictors = [predictors]
        if not isinstance(predictors, list) or not predictors or "intercept" in predictors:
            raise ValueError("Declare an ordered, nonempty set of OLS predictors")
        fields = [endpoint, *predictors]
    elif chosen in ("group_compare", "categorical"):
        if not levels or len(levels) < 2 or (method not in ("anova", "welch_anova", "kruskal", "chi_square") and len(levels) != 2):
            raise ValueError("Specify the ordered levels required by the group comparison")
        fields = [group, endpoint]
    else:
        fields = [endpoint]
    if not all(isinstance(f, str) and f and any(f in r for r in rows) for f in [key, *fields]):
        raise ValueError("A requested subject or analysis column is missing")
    if len(set(fields)) != len(fields):
        raise ValueError("Use distinct analysis columns")
    event = _text(spec.get("event"))
    if method == "fisher" and not event:
        raise ValueError("Name the event label for a binary endpoint")
    if method == "chi_square" and event and len(levels) > 2:
        raise ValueError("Omit event for a multi-arm contingency table")
    family = spec.get("family", "primary")
    if not isinstance(family, str) or not family.strip():
        raise ValueError("A correction family must be nonempty text")
    return {"analysis_id": aid, "family": family, "method": method, "type": chosen,
            "subject": key, "fields": fields, "levels": levels, "predictors": predictors,
            "long": chosen == "paired_compare" and bool(visit), "event": event,
            "post_hoc": spec.get("post_hoc", spec.get("posthoc", True))}


def _collect(rows, d, excluded):
    key, aid, cols = d["subject"], d["analysis_id"], d["fields"]
    grouped = defaultdict(list)
    pairs, points, values = [[], []], [], []
    observed = {}

    def omit(who, indexes, reason):
        excluded.append({"analysis_id": aid, "subject": who, "rows": indexes, "reason": reason})

    for index, row in enumerate(rows, 1):
        who = _text(row.get(key))
        if not who:
            omit("", [index], "missing_subject")
        elif d["long"] and _text(row.get(cols[0])) not in d["levels"]:
            omit(who, [index], "unselected_visit")
        else:
            grouped[who].append((index, row))
    for who, visits in grouped.items():
        indexes = [i for i, row in visits]
        if d["long"]:
            timeline = {_text(row.get(cols[0])): row.get(cols[1]) for i, row in visits}
            if len(timeline) != len(visits):
                omit(who, indexes, "duplicate_visit")
                continue
            cells = [timeline.get(t) for t in d["levels"]]
        elif len(visits) > 1:
            omit(who, indexes, "duplicate_subject")
            continue
        else:
            cells = [visits[0][1].get(c) for c in cols]
        label = ""
        kind = d["type"]
        if kind in ("group_compare", "categorical"):
            label = _text(cells.pop(0))
            if label not in d["levels"]:
                omit(who, indexes, "unselected_group")
                continue
        if kind == "categorical":
            level = _text(cells[0])
            if not level:
                omit(who, indexes, "missing_response")
                continue
            code = observed.setdefault(level, len(observed)+1)
            numbers = [int(level == d["event"]) if d["event"] else code]
        else:
            numbers = [_number(v) for v in cells]
            if kind == "paired_compare":
                for j, v in enumerate(numbers):
                    if v is not None:
                        pairs[j].append(v)
            if None in numbers:
                omit(who, indexes, "incomplete_pair" if kind == "paired_compare" else "missing_or_invalid")
                continue
        x, y = len(points) + 1, numbers[0]
        if kind == "correlation":
            x, y = numbers
        elif kind == "ols":
            x = numbers[1]
        elif kind == "paired_compare":
            y = numbers[1] - numbers[0]
        points.append({"subject": who, "group": label, "x": x, "y": y})
        values.append(numbers)
    if d["type"] == "categorical" and not d["event"]:
        d["categories"] = list(observed)
    if d["event"] and len(set(observed) | {d["event"]}) > 2:
        raise ValueError("Binary analysis received more than two response labels")
    return points, values, pairs


def _interval(center, half):
    return [float(center - half), float(center + half)]


def _summary(data):
    n = len(data)
    mean = statistics.fmean(data) if n else None
    sd = statistics.stdev(data) if n > 1 else None
    ci = None
    if sd is not None and stats is not None:
        ci = _interval(mean, stats.t.ppf(0.975, n-1) * sd / math.sqrt(n))
    return {"n": n, "mean": mean, "sd": sd, "median": statistics.median(data) if n else None,
            "min": min(data, default=None), "max": max(data, default=None), "ci95": ci}


def _holm(records):
    ordered = sorted((r for r in records if r["p_value"] is not None), key=lambda r: r["p_value"])
    previous = 0.0
    for i, row in enumerate(ordered):
        previous = min(1.0, max(previous, row["p_value"] * (len(records)-i)))
        row["p_holm"] = previous


def _two_groups(a, b, method):
    m, n = len(a), len(b)
    outcome = {"estimate": None, "p_value": None, "p_holm": None, "ci95": None, "statistic": None}
    if not m or not n:
        return outcome
    delta = statistics.fmean(a) - statistics.fmean(b)
    if method == "mann_whitney":
        test = stats.mannwhitneyu(a, b, use_continuity=True, alternative="two-sided", method="asymptotic")
        outcome.update(estimate=float(test.statistic)/(m*n), statistic=float(test.statistic),
                       p_value=float(test.pvalue) if len(set(a + b)) > 1 else 1.0)
        return outcome
    outcome["estimate"] = delta
    if min(m, n) < 2:
        return outcome
    va, vb = statistics.variance(a), statistics.variance(b)
    pooled = ((m-1)*va + (n-1)*vb)/(m+n-2)
    if pooled == 0:
        return outcome
    if method == "student_t":
        df = m+n-2
        se = math.sqrt(pooled * (1/m+1/n))
    else:
        df = (va/m+vb/n)**2/((va/m)**2/(m-1)+(vb/n)**2/(n-1))
        se = math.sqrt(va/m+vb/n)
    t = delta/se
    outcome.update(statistic=t, df=float(df), ci95=_interval(delta, stats.t.ppf(.975, df)*se),
                   p_value=float(2*stats.t.sf(abs(t), df)))
    return outcome


def _omnibus(groups, method):
    sizes = list(map(len, groups))
    n, k = sum(sizes), len(sizes)
    if min(sizes) < 1 or n <= k or len(set(itertools.chain.from_iterable(groups))) < 2:
        return {}
    if method == "kruskal":
        test = stats.kruskal(*groups)
        return {"statistic": float(test.statistic), "p_value": float(test.pvalue),
                "estimate": float((test.statistic-k+1)/(n-k)), "df": k-1}
    means = [statistics.fmean(g) for g in groups]
    variances = [statistics.variance(g) if len(g) > 1 else 0 for g in groups]
    if method == "anova":
        within = sum((m-1)*v for m, v in zip(sizes, variances))
        if within == 0:
            return {}
        grand = statistics.fmean(itertools.chain.from_iterable(groups))
        between = sum(m*(x-grand)**2 for m, x in zip(sizes, means))
        ratio = between*(n-k)/((k-1)*within)
        df = n-k
    else:
        if not all(variances):
            return {}
        weights = [m/v for m, v in zip(sizes, variances)]
        total = sum(weights)
        center = sum(w*x for w, x in zip(weights, means))/total
        adjust = sum((1-w/total)**2/(m-1) for w, m in zip(weights, sizes))
        ratio = sum(w*(x-center)**2 for w, x in zip(weights, means))/(k-1)
        ratio /= 1 + 2*(k-2)*adjust/(k*k-1)
        df = (k*k-1)/(3*adjust)
    return {"statistic": ratio, "df": [k-1, df], "p_value": float(stats.f.sf(ratio, k-1, df)),
            "estimate": ratio*(k-1)/(ratio*(k-1)+df)}


def _compare(record, d):
    method, labels = d["method"], d["levels"]
    groups = [[row["y"] for row in record["points"] if row["group"] == level] for level in labels]
    record["groups"] = {name: _summary(values) for name, values in zip(labels, groups)}
    if method in ("student_t", "welch_t", "mann_whitney"):
        record.update(_two_groups(*groups, method))
        record["estimand"] = "probability_of_superiority" if method == "mann_whitney" else "first_minus_second"
        return
    record.update(_omnibus(groups, method))
    record["estimand"] = {"kruskal": "epsilon_squared", "anova": "eta_squared",
                          "welch_anova": "approximate_partial_eta_squared"}[method]
    if d["post_hoc"] and len(labels) > 2:
        pair_method = {"anova": "student_t", "welch_anova": "welch_t", "kruskal": "mann_whitney"}[method]
        pairs = []
        for i, j in itertools.combinations(range(len(labels)), 2):
            result = _two_groups(groups[i], groups[j], pair_method)
            pairs.append(dict(result, levels=[labels[i], labels[j]], method=pair_method))
        _holm(pairs)
        record["post_hoc"] = pairs


def _paired(record, values, marginals):
    before, after = [_summary(list(column)) for column in zip(*values)]
    diff = [p["y"] for p in record["points"]]
    avg, n = statistics.fmean(diff), len(diff)
    record.update(marginal_before=_summary(marginals[0]), marginal_after=_summary(marginals[1]),
                  complete_before=before, complete_after=after, mean_difference=avg,
                  estimate=avg, estimand="mean_after_minus_before")
    if record["method"] == "wilcoxon":
        record.update(estimate=statistics.median(diff), estimand="median_after_minus_before")
        if not any(diff):
            record.update(statistic=0.0, p_value=1.0)
        else:
            # Exact sign permutations for small untied samples, tie-corrected approximation otherwise.
            nonzero = [x for x in diff if x]
            exact = len(nonzero) <= 30 and len(set(map(abs, nonzero))) == len(nonzero)
            test = stats.wilcoxon(nonzero, method="exact" if exact else "approx",
                                  alternative="two-sided", correction=not exact)
            record.update(statistic=float(test.statistic), p_value=float(test.pvalue))
    elif n > 1 and statistics.variance(diff) > 0:
        se = statistics.stdev(diff)/math.sqrt(n)
        t = avg/se
        record.update(statistic=t, df=n-1, ci95=_interval(avg, stats.t.ppf(.975, n-1)*se),
                      p_value=float(2*stats.t.sf(abs(t), n-1)))


def _correlate(record, values):
    x, y = zip(*values)
    n = len(values)
    record["estimand"] = "correlation"
    if n < 3 or min(len(set(x)), len(set(y))) == 1:
        return
    if record["method"] == "spearman":
        x, y = stats.rankdata(x), stats.rankdata(y)
    r = float(np.corrcoef(x, y)[0, 1])
    if abs(r) >= 1 - 1e-14:
        r = math.copysign(1.0, r)
    p = 0.0 if abs(r) == 1 else float(2*stats.t.sf(abs(r)*math.sqrt((n-2)/(1-r*r)), n-2))
    record.update(estimate=r, statistic=r, p_value=p)
    if n > 3:
        ci = [r, r] if abs(r) == 1 else [math.tanh(math.atanh(r)+s*1.959963984540054/math.sqrt(n-3))
                                          for s in (-1, 1)]
        record.update(ci95=ci, ci_method="fisher_z" if record["method"] == "pearson" else "approximate_fisher_z")


def _contingency(record, d, issues):
    levels, categories = d["levels"], d["categories"]
    cells = [[0] * len(categories) for _ in levels]
    index = {label: i for i, label in enumerate(levels)}
    for point in record["points"]:
        cells[index[point["group"]]][point["y"]-1] += 1
    record.update(levels=levels, categories=categories, cells=cells, test_used="chi_square",
                  estimand="cramers_v", cramers_v=None)
    if len(categories) < 2 or not all(map(sum, cells)):
        return
    chi, p, df, expected = stats.chi2_contingency(cells, correction=False)
    v = math.sqrt(float(chi)/(record["n"]*min(len(levels)-1, len(categories)-1)))
    record.update(estimate=v, cramers_v=v, min_expected=float(expected.min()), df=int(df),
                  statistic=float(chi), p_value=float(p), expected=expected.tolist())
    if expected.min() < 5:
        if len(levels) == len(categories) == 2:
            record.update(test_used="fisher", p_value=float(stats.fisher_exact(cells)[1]))
            issues.append(d["analysis_id"] + ": sparse expected cells. Used two-sided Fisher exact test.")
        else:
            issues.append(d["analysis_id"] + ": sparse contingency cells. Interpret the asymptotic p-value cautiously.")


def _binary(record, d, issues):
    counts = []
    for label in d["levels"]:
        sample = [p["y"] for p in record["points"] if p["group"] == label]
        counts.append([sum(sample), len(sample)-sum(sample)])
    record.update(levels=d["levels"], event=d["event"], cells=counts, test_used=d["method"],
                  estimand="risk_difference", odds_ratio=None)
    (a, b), (c, e) = counts
    n, m = a+b, c+e
    if not n or not m:
        return
    risk1, risk2 = a/n, c/m
    rd = risk1-risk2
    z = 1.959963984540054

    def wilson(risk, size):
        center = (risk + z*z/(2*size))/(1+z*z/size)
        radius = z/(1+z*z/size)*math.sqrt(risk*(1-risk)/size + z*z/(4*size*size))
        return center-radius, center+radius

    lo, hi = wilson(risk1, n)
    low, high = wilson(risk2, m)
    record.update(estimate=rd, risk_difference=rd, risks=[risk1, risk2],
                  odds_ratio=(a*e)/(b*c) if b*c else None,
                  ci95=[rd-math.hypot(risk1-lo, high-risk2), rd+math.hypot(hi-risk1, risk2-low)],
                  ci_method="newcombe_wilson")
    minimum = min(n, m)*min(a+c, b+e)/(n+m)
    record["min_expected"] = minimum
    if d["method"] == "chi_square":
        record["cramers_v"] = abs(a*e-b*c)/math.sqrt(n*m*(a+c)*(b+e)) if minimum else None
    if d["method"] == "chi_square" and minimum < 5:
        record["test_used"] = "fisher"
        issues.append(d["analysis_id"] + ": sparse expected cells. Used two-sided Fisher exact test.")
    if record["test_used"] == "fisher":
        record.update(statistic=record["odds_ratio"], p_value=float(stats.fisher_exact(counts)[1]))
    else:
        statistic, p, _, _ = stats.chi2_contingency(counts, correction=False)
        record.update(statistic=float(statistic), p_value=float(p), df=1)
    if b*c == 0:
        issues.append(d["analysis_id"] + ": the sample odds ratio has a zero denominator.")


def _ols(record, d, values, issues):
    matrix = np.asarray(values, dtype=float)
    y = matrix[:, 0]
    x = np.column_stack((np.ones(len(y)), matrix[:, 1:]))
    names = ["intercept", *d["predictors"]]
    n, k = x.shape
    record["estimand"] = names[1]
    if n <= k or np.linalg.matrix_rank(x) < k:
        return
    q, r = np.linalg.qr(x)
    coefficients = np.linalg.solve(r, q.T @ y)
    fitted = x @ coefficients
    errors = y - fitted
    df = n-k
    rss = float(errors @ errors)
    leverage = np.einsum("ij,ij->i", q, q)
    quantile = float(stats.t.ppf(.975, df))
    uncertainty = None
    record.update(df=df, estimate=float(coefficients[1]), coefficients={}, reset2=None, refit=None,
                  cooks_d=None, influential=[])
    if np.all(leverage < 1-1e-12) and rss > 1e-24 * max(1.0, float(y @ y)):
        scaled = errors/(1-leverage)
        influence = np.linalg.solve(r, q.T)*scaled
        uncertainty = np.linalg.norm(influence, axis=1)
        cook = leverage * scaled**2 * (df/(k*rss))
        record["cooks_d"] = [float(v) for v in cook]
        keep = cook <= 4/n
        record["influential"] = [key for key, ok in zip(record["members"], keep) if not ok]
        if not keep.all() and sum(keep) > k and np.linalg.matrix_rank(x[keep]) == k:
            refit = np.linalg.lstsq(x[keep], y[keep], rcond=None)[0]
            record["refit"] = {"n": int(sum(keep)), "coefficients": dict(zip(names, map(float, refit)))}
        if not keep.all() and record["refit"] is None:
            issues.append(d["analysis_id"] + ": influence refit has insufficient rank or residual degrees of freedom.")
        augmented = np.column_stack((x, fitted**2))
        if df > 1 and np.linalg.matrix_rank(augmented) > k:
            residual = y-augmented @ np.linalg.lstsq(augmented, y, rcond=None)[0]
            extra_rss = float(residual @ residual)
            if extra_rss > 1e-24 * max(1.0, float(y @ y)):
                f = max(0.0, (rss/extra_rss-1)*(df-1))
                record["reset2"] = {"statistic": f, "p_value": float(stats.f.sf(f, 1, df-1))}
    for j, (name, value) in enumerate(zip(names, coefficients)):
        detail = {"estimate": float(value), "se_hc3": None, "ci95": None, "p_value": None}
        if uncertainty is not None and uncertainty[j] > 0:
            se = float(uncertainty[j])
            detail.update(se_hc3=se, ci95=_interval(value, quantile*se),
                          p_value=float(2*stats.t.sf(abs(value/se), df)))
        record["coefficients"][name] = detail
    primary = record["coefficients"][names[1]]
    record.update(ci95=primary["ci95"], p_value=primary["p_value"])
    if primary["se_hc3"]:
        record["statistic"] = record["estimate"]/primary["se_hc3"]


def analyze(rows, analyses, subject):
    """Fit predeclared analyses independently and return JSON-safe file evidence."""
    if not rows or not isinstance(analyses, list) or not analyses or not all(isinstance(s, dict) for s in analyses):
        raise ValueError("Provide source rows and a nonempty list of analyses")
    results, excluded, issues = [], [], []
    families = defaultdict(list)
    for spec in analyses:
        d = _design(spec, rows, subject)
        aid, kind = d["analysis_id"], d["type"]
        if any(entry["analysis_id"] == aid for entry in results):
            raise ValueError("Duplicate analysis_id")
        if stats is None and kind != "describe":
            raise ValueError("Install SciPy and NumPy for prespecified inference")
        points, values, marginals = _collect(rows, d, excluded)
        record = {key: d[key] for key in ("analysis_id", "family", "method", "type")}
        record.update(members=[row["subject"] for row in points], points=points, n=len(points),
                      estimate=None, statistic=None, p_value=None, p_holm=None, ci95=None, ci_half_width=None)
        if points:
            if kind == "describe":
                summary = _summary([row["y"] for row in points])
                record.update(summary=summary, estimate=summary["mean"], estimand="mean", ci95=summary["ci95"])
            elif kind == "group_compare":
                _compare(record, d)
            elif kind == "paired_compare":
                _paired(record, values, marginals)
            elif kind == "correlation":
                _correlate(record, values)
            elif kind == "categorical":
                if d["event"]:
                    _binary(record, d, issues)
                else:
                    _contingency(record, d, issues)
            elif kind == "ols":
                _ols(record, d, values, issues)
        if not points:
            issues.append(aid + ": no eligible observations.")
        elif kind != "describe" and record["p_value"] is None:
            issues.append(aid + ": inference unavailable. Check sample size, variance and design rank.")
        elif kind == "describe" and stats is None:
            issues.append(aid + ": SciPy unavailable. The mean interval is omitted.")
        if record["ci95"] is not None:
            record["ci_half_width"] = (record["ci95"][1]-record["ci95"][0])/2
        if kind != "describe":
            families[d["family"]].append(record)
        results.append(record)
    if not any(entry["n"] for entry in results):
        raise ValueError("No analysis has eligible members")
    for family in families.values():
        _holm(family)
    return {"analyses": results, "exclusions": excluded, "warnings": issues}


if __name__ == "__main__":
    argparse.ArgumentParser(description="Prespecified analysis routines used by the atomic toolbox.").print_help()
