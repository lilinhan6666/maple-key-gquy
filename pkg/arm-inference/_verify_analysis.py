import sys; sys.dont_write_bytecode = True

"""Re-form analytic sets from ordinary source records and independently check all numeric evidence."""
import argparse
import math
from collections import Counter

try:
    import numpy as np
    from scipy import stats
except ImportError:
    np = stats = None


def _assert(test, message):
    if not test:
        raise ValueError(message)


def _equal(got, expected, field):
    if isinstance(expected, dict):
        _assert(isinstance(got, dict) and set(got) == set(expected), "Missing or extra keys in " + field)
        for k, child in expected.items():
            _equal(got[k], child, field+"."+k)
    elif isinstance(expected, list):
        _assert(isinstance(got, list) and len(got) == len(expected), "Wrong length in " + field)
        for i, child in enumerate(expected):
            _equal(got[i], child, field+"["+str(i)+"]")
    elif isinstance(expected, float):
        probability = field.endswith((".p_value", ".p_holm"))
        tolerance = 0.0 if probability else 1e-10
        # Independent QR and SVD fits amplify rounding in (1 - leverage)^-2 near unit leverage.
        # The influential subject list and the refit are checked separately.
        relative = 2e-7 if ".cooks_d[" in field else 2e-8
        if probability:
            _assert(type(got) in (float, int) and 0 <= got <= 1, "Invalid probability in " + field)
        _assert(type(got) in (float, int) and math.isfinite(got)
                and math.isclose(got, expected, rel_tol=relative, abs_tol=tolerance),
                "Numeric evidence differs at " + field)
    else:
        _assert(type(got) is type(expected) and got == expected, "Disagreement at " + field)


def _cell(value):
    return str(value).strip() if value is not None else ""


def _real(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        x = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return x if math.isfinite(x) else None


def _summary(values):
    n = len(values)
    if n == 0:
        return dict(n=0, mean=None, sd=None, median=None, min=None, max=None, ci95=None)
    ordered = sorted(values)
    center = math.fsum(ordered)/n
    median = (ordered[(n-1)//2] + ordered[n//2])/2
    sd = math.sqrt(math.fsum((value-center)**2 for value in values)/(n-1)) if n > 1 else None
    interval = None
    if sd is not None and stats is not None:
        width = float(stats.t.isf(.025, n-1))*sd/math.sqrt(n)
        interval = [center-width, center+width]
    return dict(n=n, mean=center, sd=sd, median=median, min=ordered[0], max=ordered[-1], ci95=interval)


def _adjust(items):
    finite = sorted((r["p_value"], i) for i, r in enumerate(items) if r["p_value"] is not None)
    maximum = 0.0
    for j, (p, index) in enumerate(finite):
        maximum = max(maximum, p*(len(items)-j))
        items[index]["p_holm"] = min(1.0, maximum)


def _prepare(spec, source, key):
    ident = spec.get("analysis_id", spec.get("id"))
    method = spec.get("method", spec.get("type", spec.get("kind")))
    arm = spec.get("group", spec.get("group_by", spec.get("treatment")))
    levels = spec.get("levels", spec.get("groups"))
    visit = spec.get("time", spec.get("visit"))
    if levels is None and arm and method not in ("paired_t", "wilcoxon"):
        values = [_cell(record.get(arm)) for record in source]
        levels = list(dict.fromkeys(v for v in values if v))
    if levels is not None:
        levels = list(map(_cell, levels))
    method = {"mwu": "mann_whitney", "hc3": "ols",
              "welch": "welch_anova" if levels and len(levels) > 2 else "welch_t"}.get(method, method)
    _assert(isinstance(ident, str) and ident.strip(), "Missing analysis identifier")
    if method in ("paired_t", "wilcoxon"):
        kind = "paired_compare"
        if visit and not levels:
            levels = list(map(_cell, [spec.get("before"), spec.get("after")]))
    elif method in ("pearson", "spearman"):
        kind = "correlation"
    elif method in ("chi_square", "fisher"):
        kind = "categorical"
    elif method in ("describe", "ols"):
        kind = method
    else:
        _assert(method in {"student_t", "welch_t", "anova", "welch_anova", "kruskal", "mann_whitney"},
                "Missing or unsupported method")
        kind = "group_compare"
    _assert(spec.get("type", spec.get("kind", kind)) == kind, "Ambiguous design")
    dependent = spec.get("outcome", spec.get("value", spec.get("response", spec.get("y"))))
    predictors = spec.get("predictors", spec.get("x"))
    if isinstance(predictors, str):
        predictors = [predictors]
    return dict(analysis_id=ident, type=kind, method=method, family=spec.get("family", "primary"),
                key=spec.get("subject", spec.get("subject_key", key)), outcome=dependent, levels=levels,
                visit=visit if kind == "paired_compare" else None, arm=arm, predictors=predictors,
                baseline=spec.get("before", spec.get("x")), followup=spec.get("after", spec.get("y")),
                event=_cell(spec.get("event")), x=spec.get("x"), y=spec.get("y"),
                post=spec.get("post_hoc", spec.get("posthoc", True)))


def _reconstruct(source, plan, omitted):
    """Index candidate rows by key, then reconstruct each subject's eligible data."""
    by_id = {}
    kind, visit, selected = plan["type"], plan["visit"], plan["levels"]

    def reject(subject, indexes, reason):
        omitted.append(dict(subject=subject, rows=indexes, reason=reason, analysis_id=plan["analysis_id"]))

    for row_no, row in enumerate(source, 1):
        sid = _cell(row.get(plan["key"]))
        if not sid:
            reject("", [row_no], "missing_subject")
        elif visit and _cell(row.get(visit)) not in selected:
            reject(sid, [row_no], "unselected_visit")
        else:
            by_id.setdefault(sid, []).append(row_no)
    plot, numeric, times = [], [], [[], []]
    responses = []
    for sid, indexes in by_id.items():
        records = [source[i-1] for i in indexes]
        row = records[0]
        name = ""
        if visit:
            values = []
            ticks = [_cell(rec.get(visit)) for rec in records]
            if len(ticks) != len(set(ticks)):
                reject(sid, indexes, "duplicate_visit")
                continue
            for t in selected:
                value = records[ticks.index(t)].get(plan["outcome"]) if t in ticks else None
                values.append(_real(value))
        elif len(records) != 1:
            reject(sid, indexes, "duplicate_subject")
            continue
        elif kind == "paired_compare":
            values = [_real(row.get(plan["baseline"])), _real(row.get(plan["followup"]))]
        elif kind == "correlation":
            values = [_real(row.get(plan["x"])), _real(row.get(plan["y"]))]
        elif kind == "ols":
            values = [_real(row.get(col)) for col in [plan["outcome"], *plan["predictors"]]]
        else:
            endpoint = row.get(plan["outcome"])
            if kind in ("categorical", "group_compare"):
                name = _cell(row.get(plan["arm"]))
                if name not in selected:
                    reject(sid, indexes, "unselected_group")
                    continue
            if kind == "categorical":
                if not _cell(endpoint):
                    reject(sid, indexes, "missing_response")
                    continue
                category = _cell(endpoint)
                if category not in responses:
                    responses.append(category)
                values = [int(category == plan["event"]) if plan["event"] else responses.index(category)+1]
            else:
                values = [_real(endpoint)]
        if kind == "paired_compare":
            for j in range(2):
                if values[j] is not None:
                    times[j].append(values[j])
            if None in values:
                reject(sid, indexes, "incomplete_pair")
                continue
        if None in values:
            reject(sid, indexes, "missing_or_invalid")
            continue
        numeric.append(values)
        px = values[1] if kind == "ols" else values[0] if kind == "correlation" else len(numeric)
        py = values[-1] if kind == "correlation" else values[0]
        if kind == "paired_compare":
            py = values[1] - values[0]
        plot.append(dict(subject=sid, group=name, x=px, y=py))
    if plan["event"]:
        _assert(len(set(responses) | {plan["event"]}) <= 2, "Expected a binary endpoint")
    else:
        plan["categories"] = responses
    return plot, numeric, times


def _ranks(data):
    histogram = Counter(data)
    lookup = {}
    cumulative = 0
    for key in sorted(histogram):
        lookup[key] = cumulative + (histogram[key]+1)/2
        cumulative += histogram[key]
    return [lookup[x] for x in data], sum(v**3-v for v in histogram.values())


def _contrast(left, right, method):
    pair = dict(p_value=None, p_holm=None, statistic=None, ci95=None, estimate=None)
    if not left or not right:
        return pair
    n1, n2 = len(left), len(right)
    if method == "mann_whitney":
        ranks, tied = _ranks(left+right)
        u = sum(ranks[:n1])-n1*(n1+1)/2
        n = n1+n2
        variance = n1*n2*(n+1-tied/(n*(n-1)))/12
        deviation = max(abs(u-n1*n2/2)-.5, 0.0)
        p = math.erfc(deviation/math.sqrt(2*variance)) if variance > 0 else 1.0
        pair.update(p_value=p, statistic=u, estimate=u/(n1*n2))
        return pair
    mean = float(np.mean(left)-np.mean(right))
    pair["estimate"] = mean
    if min(n1, n2) < 2 or (len(set(left)) == 1 and len(set(right)) == 1):
        return pair
    pooled = method == "student_t"
    test = stats.ttest_ind(left, right, equal_var=pooled)
    if hasattr(test, "confidence_interval"):
        bounds = list(map(float, test.confidence_interval(confidence_level=.95)))
        df = float(test.df)
    else:
        numerator, denominator = np.var(left, ddof=1), np.var(right, ddof=1)
        df = float(n1+n2-2)
        if pooled:
            variance = ((n1-1)*numerator+(n2-1)*denominator)/df*(1/n1+1/n2)
        else:
            va, vb = numerator/n1, denominator/n2
            variance = va+vb
            df = float(variance**2/(va*va/(n1-1)+vb*vb/(n2-1)))
        width = float(stats.t.isf(.025, df)*math.sqrt(variance))
        bounds = [mean-width, mean+width]
    pair.update(statistic=float(test.statistic), p_value=float(test.pvalue), ci95=bounds, df=df)
    return pair


def _overall(result, plan):
    labels = plan["levels"]
    groups = [[r["y"] for r in result["points"] if r["group"] == group] for group in labels]
    method = plan["method"]
    result["groups"] = {name: _summary(g) for name, g in zip(labels, groups)}
    if method in ("student_t", "welch_t", "mann_whitney"):
        result.update(_contrast(groups[0], groups[1], method))
        result["estimand"] = "probability_of_superiority" if method == "mann_whitney" else "first_minus_second"
        return
    result["estimand"] = {"anova": "eta_squared", "kruskal": "epsilon_squared",
                          "welch_anova": "approximate_partial_eta_squared"}[method]
    k, n = len(labels), result["n"]
    flat = [v for g in groups for v in g]
    if all(groups) and n > k and len(set(flat)) > 1:
        lengths = np.array([len(g) for g in groups])
        if method == "kruskal":
            ranks, ties = _ranks(flat)
            split = np.split(ranks, np.cumsum(lengths)[:-1])
            scale = 1 - ties/(n**3-n)
            score = float(12*sum(len(g)*(float(np.mean(g))-(n+1)/2)**2 for g in split)/(n*(n+1)*scale))
            result.update(df=k-1, statistic=score, estimate=(score-k+1)/(n-k),
                          p_value=float(stats.chi2.sf(score, k-1)))
        elif method == "anova" and any(len(set(g)) > 1 for g in groups):
            test = stats.f_oneway(*groups)
            fraction = sum(len(g)*(np.mean(g)-np.mean(flat))**2 for g in groups)/sum((flat-np.mean(flat))**2)
            result.update(df=[k-1, n-k], statistic=float(test.statistic),
                          p_value=float(test.pvalue), estimate=float(fraction))
        elif method == "welch_anova" and all(len(set(g)) > 1 for g in groups):
            means = np.array([np.mean(g) for g in groups])
            scaled = lengths/np.array([np.var(g, ddof=1) for g in groups])
            proportions = scaled/sum(scaled)
            correction = float(np.sum((1-proportions)**2/(lengths-1))/(k*k-1))
            denominator = 1/(3*correction)
            f = float(np.dot(scaled, (means - np.dot(proportions, means))**2)/((k-1)*(1+2*(k-2)*correction)))
            result.update(df=[k-1, denominator], statistic=f, p_value=float(stats.f.sf(f, k-1, denominator)),
                          estimate=f/(f+denominator/(k-1)))
    if k > 2 and plan["post"]:
        method = {"anova": "student_t", "welch_anova": "welch_t", "kruskal": "mann_whitney"}[method]
        pairs = []
        for i, left in enumerate(groups):
            for j in range(i+1, k):
                pair = _contrast(left, groups[j], method)
                pair.update(levels=[labels[i], labels[j]], method=method)
                pairs.append(pair)
        _adjust(pairs)
        result["post_hoc"] = pairs


def _paired(result, data, times):
    x, y = map(list, zip(*data))
    changes = [b-a for a, b in data]
    size = len(changes)
    difference = math.fsum(changes)/size
    result.update(marginal_before=_summary(times[0]), marginal_after=_summary(times[1]),
                  complete_before=_summary(x), complete_after=_summary(y), mean_difference=difference)
    if result["method"] == "paired_t":
        result.update(estimand="mean_after_minus_before", estimate=difference)
        if len(set(changes)) > 1:
            t, p = stats.ttest_rel(y, x)
            result.update(statistic=float(t), p_value=float(p), df=size-1, ci95=_summary(changes)["ci95"])
        return
    sample = [v for v in changes if v]
    result.update(estimand="median_after_minus_before", estimate=float(np.median(changes)))
    signs, ties = _ranks([abs(v) for v in sample])
    positive = sum(r for r, x in zip(signs, sample) if x > 0)
    rank = float(min(positive, sum(signs)-positive))
    m = len(signs)
    if m <= 30 and not ties:
        counts = [1]
        for value in range(1, m+1):
            counts += [0]*value
            for j in range(len(counts)-1, value-1, -1):
                counts[j] += counts[j-value]
        probability = min(1.0, 2.0*sum(counts[:int(rank)+1])/(2**m))
    else:
        sigma = math.sqrt(sum(v*v for v in signs)/4)
        z = max(0.0, sum(signs)/2-rank-.5)/sigma
        probability = math.erfc(z/math.sqrt(2))
    result.update(statistic=rank, p_value=probability)


def _correlation(result, data):
    x, y = zip(*data)
    result["estimand"] = "correlation"
    if len(data) < 3 or len(set(x)) < 2 or len(set(y)) < 2:
        return
    if result["method"] == "spearman":
        x, y = _ranks(x)[0], _ranks(y)[0]
    coefficient, probability = map(float, stats.pearsonr(x, y))
    if abs(coefficient) >= 1-1e-14:
        coefficient = math.copysign(1.0, coefficient)
        probability = 0.0
    result.update(statistic=coefficient, estimate=coefficient, p_value=probability)
    if len(data) > 3:
        interval = [coefficient]*2
        if abs(coefficient) < 1:
            center = float(np.arctanh(coefficient))
            radius = float(stats.norm.ppf(.975)/math.sqrt(len(data)-3))
            interval = [float(np.tanh(v)) for v in [center-radius, center+radius]]
        result.update(ci95=interval, ci_method="fisher_z" if result["method"] == "pearson" else "approximate_fisher_z")


def _table(result, plan, notes):
    levels, responses = plan["levels"], plan["categories"]
    counts = Counter((point["group"], point["y"]) for point in result["points"])
    rows = [[counts[(arm, pos)] for pos in range(1, len(responses)+1)] for arm in levels]
    result.update(levels=levels, categories=responses, cells=rows, test_used="chi_square",
                  estimand="cramers_v", cramers_v=None)
    row_totals = [sum(row) for row in rows]
    if min(row_totals) == 0 or len(responses) < 2:
        return
    col_totals = list(map(sum, zip(*rows)))
    n = sum(row_totals)
    expected = [[r*c/n for c in col_totals] for r in row_totals]
    stat = math.fsum((v-e)**2/e for row, exp in zip(rows, expected) for v, e in zip(row, exp))
    df = (len(levels)-1)*(len(responses)-1)
    strength = math.sqrt(stat/n/(min(len(levels), len(responses))-1))
    minimum = min(map(min, expected))
    result.update(estimate=strength, cramers_v=strength, min_expected=minimum, df=df,
                  statistic=stat, p_value=float(stats.chi2.sf(stat, df)), expected=expected)
    if minimum < 5:
        if df == 1:
            a, b = rows[0]
            c, d = rows[1]
            lo, hi = max(0, a-d), min(a+b, a+c)
            mass = lambda k: math.comb(a+b, k)*math.comb(c+d, a+c-k)
            observed = mass(a)
            prob = sum(x for x in map(mass, range(lo, hi+1)) if x <= observed)/math.comb(n, a+c)
            result.update(test_used="fisher", p_value=prob)
            notes.append(plan["analysis_id"] + ": sparse expected cells. Used two-sided Fisher exact test.")
        else:
            notes.append(plan["analysis_id"] + ": sparse contingency cells. Interpret the asymptotic p-value cautiously.")


def _categorical(result, plan, notes):
    if not plan["event"]:
        return _table(result, plan, notes)
    levels = plan["levels"]
    cells = [[sum(1 for item in result["points"] if item["group"] == label and item["y"] == event)
              for event in (1, 0)] for label in levels]
    result.update(levels=levels, event=plan["event"], cells=cells, test_used=result["method"],
                  estimand="risk_difference", odds_ratio=None)
    total = list(map(sum, cells))
    if not all(total):
        return
    risks = [cells[i][0]/total[i] for i in range(2)]
    intervals = []
    z = float(stats.norm.isf(.025))
    for row, n in zip(cells, total):
        center = (row[0]+z*z/2)/(n+z*z)
        offset = z*math.sqrt(row[0]*row[1]/n+z*z/4)/(n+z*z)
        intervals.append((center-offset, center+offset))
    diff = risks[0]-risks[1]
    lower = diff - math.sqrt((intervals[0][0]-risks[0])**2 + (intervals[1][1]-risks[1])**2)
    upper = diff + math.sqrt((intervals[0][1]-risks[0])**2 + (intervals[1][0]-risks[1])**2)
    result.update(risks=risks, risk_difference=diff, estimate=diff, ci95=[lower, upper],
                  ci_method="newcombe_wilson")
    (a, b), (c, d) = cells
    if b*c:
        result["odds_ratio"] = a*d/(b*c)
    result["min_expected"] = min(size*f/sum(total) for size in total for f in (a+c, b+d))
    if plan["method"] == "chi_square":
        result["cramers_v"] = None
        if result["min_expected"]:
            expected = [[ni*v/sum(total) for v in (a+c, b+d)] for ni in total]
            chi = sum((value-e)**2/e for row, wanted in zip(cells, expected) for value, e in zip(row, wanted))
            result["cramers_v"] = math.sqrt(chi/sum(total))
    if plan["method"] == "chi_square" and result["min_expected"] < 5:
        result["test_used"] = "fisher"
        notes.append(plan["analysis_id"] + ": sparse expected cells. Used two-sided Fisher exact test.")
    if result["test_used"] == "fisher":
        # Sum joint tables with fixed margins and mass no larger than that of the observed cells.
        lo, hi = max(0, a+c-total[1]), min(total[0], a+c)
        if hi-lo <= 500:
            obs = math.comb(a+b, a)*math.comb(c+d, c)
            weights = (math.comb(a+b, j)*math.comb(c+d, a+c-j) for j in range(lo, hi+1))
            p = sum(v for v in weights if v <= obs)/math.comb(a+b+c+d, a+c)
        else:
            p = float(stats.fisher_exact(cells, alternative="two-sided")[1])
        result.update(statistic=result["odds_ratio"], p_value=p)
    else:
        chi = (a*d-b*c)**2*sum(total)/((a+b)*(c+d)*(a+c)*(b+d))
        result.update(statistic=chi, p_value=math.erfc(math.sqrt(chi/2)), df=1)
    if not b*c:
        notes.append(plan["analysis_id"] + ": the sample odds ratio has a zero denominator.")


def _regression(result, plan, data, notes):
    response = np.array([row[0] for row in data], dtype=float)
    design = np.array([[1.0, *row[1:]] for row in data], dtype=float)
    n, p = design.shape
    labels = ["intercept", *plan["predictors"]]
    result["estimand"] = labels[1]
    if n <= p or np.linalg.matrix_rank(design) != p:
        return
    df = n-p
    inverse = np.linalg.pinv(design, rcond=1e-16)
    coefficients = inverse @ response
    prediction = design @ coefficients
    residuals = response - prediction
    diagonal = np.sum(design*inverse.T, axis=1)
    ss = float(np.sum(np.square(residuals)))
    threshold = 1e-24*max(1.0, float(np.sum(response**2)))
    result.update(df=df, estimate=float(coefficients[1]), coefficients={}, reset2=None, refit=None,
                  cooks_d=None, influential=[])
    se = None
    if np.max(diagonal) < 1-1e-12 and ss > threshold:
        squared = (residuals / (1-diagonal))**2
        sandwich = (inverse*squared) @ inverse.T
        se = np.sqrt(np.diag(sandwich))
        displacements = squared*diagonal/(p*ss/df)
        result["cooks_d"] = displacements.tolist()
        out = np.flatnonzero(displacements > 4/n)
        result["influential"] = [result["members"][j] for j in out]
        if len(out):
            x, y = np.delete(design, out, axis=0), np.delete(response, out)
            if len(y) > p and np.linalg.matrix_rank(x) == p:
                params = np.linalg.pinv(x, rcond=1e-16) @ y
                result["refit"] = dict(n=len(y), coefficients=dict(zip(labels, params.tolist())))
            else:
                notes.append(plan["analysis_id"] + ": influence refit has insufficient rank or residual degrees of freedom.")
        expanded = np.column_stack((design, prediction**2))
        if df > 1 and np.linalg.matrix_rank(expanded) == p+1:
            new_residuals = response-expanded @ (np.linalg.pinv(expanded, rcond=1e-16) @ response)
            augmented = float(np.dot(new_residuals, new_residuals))
            if augmented > threshold:
                test = max(0.0, (ss-augmented)/(augmented/(df-1)))
                result["reset2"] = dict(statistic=test, p_value=float(2*stats.t.sf(math.sqrt(test), df-1)))
    for j, name in enumerate(labels):
        beta = float(coefficients[j])
        evidence = dict(estimate=beta, se_hc3=None, p_value=None, ci95=None)
        if se is not None and se[j] > 0:
            t = beta/float(se[j])
            ci = list(map(float, stats.t.interval(.95, df, loc=beta, scale=se[j])))
            evidence.update(se_hc3=float(se[j]), p_value=float(2*stats.t.cdf(-abs(t), df)), ci95=ci)
            if j == 1:
                result.update(statistic=t, p_value=evidence["p_value"], ci95=ci)
        result["coefficients"][name] = evidence


def verify(rows, analyses, subject, bundle):
    """Check the exact disposition, numerical estimates and plot rows without trusting cached hashes."""
    _assert(rows and analyses and isinstance(bundle, dict), "Missing input or analysis evidence")
    expected, omitted, notes = [], [], []
    families = {}
    for spec in analyses:
        plan = _prepare(spec, rows, subject)
        kind, ident = plan["type"], plan["analysis_id"]
        _assert(not any(r["analysis_id"] == ident for r in expected), "Repeated analysis identifier")
        _assert(kind == "describe" or stats is not None, "SciPy and NumPy required to replay inference")
        points, values, margins = _reconstruct(rows, plan, omitted)
        result = dict(analysis_id=ident, method=plan["method"], type=kind, family=plan["family"],
                      points=points, members=[r["subject"] for r in points], n=len(points),
                      estimate=None, p_value=None, ci95=None, p_holm=None, ci_half_width=None, statistic=None)
        if not points:
            notes.append(ident + ": no eligible observations.")
        elif kind == "describe":
            summary = _summary([row[0] for row in values])
            result.update(summary=summary, estimand="mean", estimate=summary["mean"], ci95=summary["ci95"])
            if stats is None:
                notes.append(ident + ": SciPy unavailable. The mean interval is omitted.")
        elif kind == "group_compare":
            _overall(result, plan)
        elif kind == "paired_compare":
            _paired(result, values, margins)
        elif kind == "categorical":
            _categorical(result, plan, notes)
        elif kind == "correlation":
            _correlation(result, values)
        else:
            _regression(result, plan, values, notes)
        if kind != "describe":
            families.setdefault(plan["family"], []).append(result)
            if points and result["p_value"] is None:
                notes.append(ident + ": inference unavailable. Check sample size, variance and design rank.")
        if result["ci95"]:
            lo, hi = result["ci95"]
            result["ci_half_width"] = (hi-lo)*.5
        expected.append(result)
    _assert(any(r["n"] > 0 for r in expected), "All analysis memberships are empty")
    for family in families.values():
        _adjust(family)
    _equal(bundle, dict(analyses=expected, exclusions=omitted, warnings=notes), "analysis")
    return True


if __name__ == "__main__":
    argparse.ArgumentParser(description="Independent subject-level replay used by the delivery audit.").print_help()
