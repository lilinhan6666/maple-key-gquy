import sys; sys.dont_write_bytecode = True

import argparse
import itertools
import json
import math
import re
import statistics
import warnings
from decimal import Decimal
from fractions import Fraction


_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_INTERCEPT = "(intercept)"


def _dependencies():
    try:
        import numpy as np
        from scipy import stats
    except ImportError:
        return None, None
    return np, stats


def _f_probability(f, num, den):
    """F survival probability from the regularized incomplete beta continued fraction."""
    if f <= 0:
        return 1.0
    x = den/(den+num*f)
    if not 0 < x < 1:
        return float(x)
    a, b = den/2, num/2
    flip = x > (a+1)/(a+b+2)
    if flip:
        x, a, b = 1-x, b, a
    normalizer = math.exp(math.lgamma(a+b)-math.lgamma(a)-math.lgamma(b)
                          + a*math.log(x) + b*math.log1p(-x))/a
    tiny = 1e-280
    c = 1.0
    d = 1/(1-(a+b)*x/(a+1) or tiny)
    fraction = d
    for m in range(1, 2001):
        v = a+2*m
        for delta in (m*(b-m)*x/((v-1)*v), -(a+m)*(a+b+m)*x/(v*(v+1))):
            d = 1/((1+delta*d) or tiny)
            c = (1+delta/c) or tiny
            ratio = c*d
            fraction *= ratio
        if abs(ratio-1) < 3e-15:
            value = min(1.0, max(0.0, normalizer*fraction))
            return 1-value if flip else value
    raise ValueError("Distribution tail did not converge")


def _ratio_test(batches):
    n = sum(map(len, batches))
    k = len(batches)
    mean = statistics.fmean(itertools.chain.from_iterable(batches))
    within = math.fsum((len(v)-1)*statistics.variance(v) for v in batches if len(v) > 1)
    if within == 0 or n == k:
        return None
    between = math.fsum(len(v)*(statistics.fmean(v)-mean)**2 for v in batches)
    f = between*(n-k)/(within*(k-1))
    return f, _f_probability(f, k-1, n-k)


def _rank_test(batches, method):
    ordered = sorted((v, i) for i, group in enumerate(batches) for v in group)
    n = len(ordered)
    sums = [0.0]*len(batches)
    ties = start = 0
    for _, tied in itertools.groupby(ordered, key=lambda pair: pair[0]):
        entries = list(tied)
        width = len(entries)
        ties += (width-1)*width*(width+1)
        for _, group in entries:
            sums[group] += start+(width+1)/2
        start += width
    if method == "mwu":
        m, k = map(len, batches)
        stat = sums[0]-m*(m+1)/2
        var = m*k*((n+1)-ties/(n*(n-1)))/12
        centered = max(0, abs(stat-m*k/2)-0.5)
        return stat, math.erfc(centered/math.sqrt(2*var)) if var > 0 else 1.0
    between = sum((total-len(g)*(n+1)/2)**2/len(g) for total, g in zip(sums, batches))
    h = 12*between/(n*(n+1))/(1-ties/(n**3-n))
    x = h/2
    degrees = len(batches)-1
    prob = math.erfc(math.sqrt(x)) if degrees % 2 else math.exp(-x)
    for order in range(1 if degrees % 2 else 2, degrees, 2):
        if x > 0:
            prob += math.exp(order/2*math.log(x)-x-math.lgamma(1+order/2))
    return h, min(1.0, prob)


def _exact_probability(a, b, c, d):
    # Choose event positions in each arm conditional on both row totals.
    n1, n2 = a+b, c+d
    events = a+c
    observed = math.comb(n1, a)*math.comb(n2, c)
    weights = (math.comb(n1, x)*math.comb(n2, events-x)
               for x in range(max(0, events-n2), min(n1, events)+1))
    return sum(w for w in weights if w <= observed)/math.comb(n1+n2, events)


def _numeric(text):
    if not text or not _DECIMAL.fullmatch(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def _subset(records, spec):
    method = spec["method"]
    response = spec["response"]
    if method == "ols":
        columns = spec["covariates"] + [response]
        if not spec["covariates"] or len(set(columns)) != len(columns) or _INTERCEPT in columns:
            raise ValueError("Declare distinct predictors and response without a reserved intercept")
    else:
        levels = spec["levels"]
        if len(levels) < 2 or len(levels) != len(set(levels)) or not all(levels):
            raise ValueError("Specify at least two distinct, nonempty group levels")
        if method in ("mwu", "fisher") and len(levels) != 2:
            raise ValueError("Exactly two ordered levels are required")
    included, omitted, data = [], [], []
    for position, row in enumerate(records, 1):
        if method == "ols":
            entry = [row[key] for key in columns]
            eligible = all(_numeric(s) is not None for s in entry)
        else:
            arm, raw = row[spec["arm"]], row[response]
            value = raw if method == "fisher" else _numeric(raw)
            eligible = arm in levels and value is not None and value != ""
            entry = (arm, value)
        if eligible:
            included.append(position)
            data.append(entry)
        else:
            omitted.append(position)
    if not data:
        raise ValueError("No complete measurements for this test")
    return included, omitted, data


def _diagnostics(stats, batches, notes):
    normal = {}
    for name, values in batches.items():
        normal[name] = None
        if not 3 <= len(values) <= 5000 or min(values) == max(values):
            notes.append(f"Shapiro-Wilk for {name} needs 3 to 5000 observations with variation.")
            continue
        if stats is None:
            continue
        w, p = stats.shapiro(values)
        if math.isfinite(w) and math.isfinite(p):
            normal[name] = {"w": float(w), "p": float(p)}
        else:
            notes.append(f"Shapiro-Wilk for {name} was numerically undefined.")
    dispersion = None
    if stats is None:
        notes.append("Shapiro-Wilk unavailable without SciPy. No normality assumption was inferred.")
    if stats is None and all(len(v) >= 2 for v in batches.values()):
        deviations = []
        for values in batches.values():
            center = statistics.median(values)
            deviations.append([abs(x-center) for x in values])
        test = _ratio_test(deviations)
        if test is not None:
            dispersion = {"f": test[0], "p": test[1]}
    elif all(len(v) >= 2 for v in batches.values()):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            f, p = stats.levene(*batches.values(), center="median")
        if math.isfinite(f) and math.isfinite(p):
            dispersion = {"f": float(f), "p": float(p)}
    if dispersion is None:
        notes.append("Median-centered Levene requires replicated groups and varying absolute deviations.")
    return normal, dispersion


def _pair_effects(groups, notes):
    effects = []
    for first, second in itertools.combinations(groups, 2):
        a, b = groups[first], groups[second]
        m, n = a["n"], b["n"]
        df = m + n - 2
        item = {"first": first, "second": second, "g": None, "ci95": None}
        effects.append(item)
        if min(m, n) < 2 or a["sd"] == b["sd"] == 0:
            notes.append(f"Hedges' g for {first} versus {second} requires positive pooled variance and replication.")
            continue
        pooled = math.sqrt(((m-1)*a["sd"]**2 + (n-1)*b["sd"]**2) / df)
        # The exact small-sample multiplier avoids an approximation when df is low.
        j = math.exp(math.lgamma(df/2) - 0.5*math.log(df/2) - math.lgamma((df-1)/2))
        g = j * (a["average"] - b["average"]) / pooled
        se = math.sqrt(j*j*(1/m + 1/n) + g*g/(2*df))
        width = statistics.NormalDist().inv_cdf(0.975) * se
        item.update(g=g, ci95=[g-width, g+width])
    return effects


def _welch(groups, stats):
    if any(g["n"] < 2 for g in groups):
        raise ValueError("Welch requires replication in each group")
    means = [g["average"] for g in groups]
    variances = [g["sd"]**2 / g["n"] for g in groups]
    k = len(groups)
    if k == 2:
        total = sum(variances)
        if not total:
            raise ValueError("Welch t requires nonzero combined variance")
        t = (means[0]-means[1])/math.sqrt(total)
        df = total**2 / sum(v*v/(g["n"]-1) for v, g in zip(variances, groups))
        return "t", t, [df], (2*stats.t.sf(abs(t), df) if stats else _f_probability(t*t, 1, df))
    if not all(variances):
        raise ValueError("Welch F requires variation within every group")
    weights = [1/v for v in variances]
    total = math.fsum(weights)
    center = math.fsum(w*x for w, x in zip(weights, means)) / total
    correction = math.fsum((1-w/total)**2/(g["n"]-1) for w, g in zip(weights, groups))
    between = math.fsum(w*(x-center)**2 for w, x in zip(weights, means)) / (k-1)
    f = between / (1 + 2*(k-2)*correction/(k*k-1))
    df = (k*k-1)/(3*correction)
    return "F", f, [k-1, df], (stats.f.sf(f, k-1, df) if stats else _f_probability(f, k-1, df))


def _recommend(normal, dispersion, groups):
    if any(g["sd"] == 0 for g in groups.values()):
        return "Zero variance in at least one arm. Review precision and the observed range."
    if any(item and item["p"] < 0.05 for item in normal.values()):
        return "Normality screen flagged an arm. Consider a rank-based sensitivity comparison."
    if dispersion and dispersion["p"] < 0.05:
        return "Spread differs across arms. Consider Welch inference for a mean contrast."
    if dispersion is None or any(item is None for item in normal.values()):
        return "Assumptions remain unresolved. Review raw distributions before interpreting mean contrasts."
    return "The screens did not flag normality or spread. A comparison of means may be suitable."


def _continuous(spec, data, stats, notes):
    batches = {label: [] for label in spec["levels"]}
    for label, value in data:
        batches[label].append(value)
    if not all(batches.values()):
        raise ValueError("A declared group has no complete readings")
    groups = {label: {"n": len(v), "average": math.fsum(v)/len(v),
                      "sd": statistics.stdev(v) if len(v) > 1 else None}
              for label, v in batches.items()}
    method = spec["method"]
    k = len(groups)
    normal, dispersion = _diagnostics(stats, batches, notes)
    notes.append(_recommend(normal, dispersion, groups) + " The prespecified method was retained.")
    fixed = sum(g["sd"] == 0 for g in groups.values())
    undefined = ((method == "welch" and (fixed == k or (k > 2 and fixed)))
                 or (method == "anova" and len(data) > k and not any(g["sd"] for g in groups.values()))
                 or (method == "kruskal" and len({x for _, x in data}) == 1))
    if undefined:
        notes.append("Zero variance prevents this statistic. No primary or adjusted p value is available.")
        label = "H" if method == "kruskal" else "t" if method == "welch" and k == 2 else "F"
        return {"statistic_name": label, "statistic": None, "p_raw": None, "df": [], "groups": groups,
                "shapiro": normal, "levene": dispersion, "hedges": _pair_effects(groups, notes)}
    if method == "anova":
        if len(data) <= k:
            raise ValueError("ANOVA requires residual degrees of freedom")
        statistic, p = stats.f_oneway(*batches.values()) if stats else _ratio_test(list(batches.values()))
        label, df = "F", [k-1, len(data)-k]
    elif method == "welch":
        label, statistic, df, p = _welch(list(groups.values()), stats)
    elif method == "kruskal":
        statistic, p = stats.kruskal(*batches.values()) if stats else _rank_test(list(batches.values()), method)
        label, df = "H", [k-1]
    elif method == "mwu":
        if stats:
            statistic, p = stats.mannwhitneyu(*batches.values(), alternative="two-sided",
                                               method="asymptotic", use_continuity=True)
        else:
            statistic, p = _rank_test(list(batches.values()), method)
        label, df = "U", []
    else:
        raise ValueError(f"Unknown test {method!r}")
    return {"statistic_name": label, "statistic": float(statistic), "p_raw": float(p),
            "df": df, "groups": groups, "shapiro": normal, "levene": dispersion,
            "hedges": _pair_effects(groups, notes)}


def _difference_interval(a, b, c, d):
    # Combine separate Wilson distances for the first-minus-second risk difference.
    z = statistics.NormalDist().inv_cdf(0.975)

    def distances(events, count):
        p = events/count
        center = (events+z*z/2)/(count+z*z)
        h = z*math.sqrt(count*p*(1-p)+z*z/4)/(count+z*z)
        return p-center+h, center+h-p

    lo1, hi1 = distances(a, a+b)
    lo2, hi2 = distances(c, c+d)
    change = a/(a+b)-c/(c+d)
    return [change-math.hypot(lo1, hi2), change+math.hypot(hi1, lo2)]


def _binary(spec, data, stats, notes):
    event = spec["event"]
    possible = {v for _, v in data}
    if len(possible) != 2 or event not in possible:
        raise ValueError("Fisher requires two observed response levels including the specified event")
    cells = [[0, 0], [0, 0]]
    for arm, observed in data:
        cells[spec["levels"].index(arm)][int(observed != event)] += 1
    (a, b), (c, d) = cells
    if not (a+b and c+d):
        raise ValueError("Fisher requires both declared arms")
    odds = (a*d)/(b*c) if b*c else None
    if odds is None:
        notes.append("The sample odds ratio has a zero denominator. No continuity correction was applied.")
    p = (stats.fisher_exact(cells, alternative="two-sided")[1] if stats
         else _exact_probability(a, b, c, d))
    return {"statistic_name": "OR", "statistic": odds, "p_raw": float(p), "df": [],
            "cells": cells, "risk_difference": a/(a+b) - c/(c+d), "odds_ratio": odds,
            "risk_ci95": _difference_interval(a, b, c, d)}


def _rational(text):
    v = Decimal(text)
    if not v:
        return Fraction(0)
    if abs(v.as_tuple().exponent) > 10000:
        raise ValueError("The OLS decimal exponent exceeds the supported precision")
    return Fraction(v)


def _normal_solution(data, inverse=False):
    # Build the augmented cross-product system using original decimal cells.
    p = len(data[0])
    system = [[Fraction(0) for _ in range(p+1)] for _ in range(p)]
    for raw in data:
        vector = [Fraction(1)] + [_rational(s) for s in raw]
        for i in range(p):
            for j in range(i, p+1):
                system[i][j] += vector[i]*vector[j]
    for i in range(p):
        for j in range(i):
            system[i][j] = system[j][i]
    if inverse:
        for i, row in enumerate(system):
            row.extend(Fraction(i == j) for j in range(p))
    for column in range(p):
        pivot = system[column][column]
        if not pivot:
            raise ValueError("Singular OLS design")
        system[column] = [x/pivot for x in system[column]]
        for i in range(p):
            if i != column:
                row = system[i]
                system[i] = [x-row[column]*y for x, y in zip(row, system[column])]
    if inverse:
        return [row[p] for row in system], [row[p+1:] for row in system]
    return [float(row[-1]) for row in system]


def _fit(data, keys, np):
    p = len(keys)
    if len(data) <= p:
        raise ValueError("OLS needs positive residual degrees of freedom")
    array = np.asarray(data, dtype=float)
    y = array[:, -1]
    x = np.column_stack((np.ones(len(data)), array[:, :-1]))
    norms = np.linalg.norm(x, axis=0)
    if not np.all(np.isfinite(norms)) or np.any(norms == 0):
        raise ValueError("OLS contains a zero or unrepresentable design column")
    scaled = x/norms
    if np.linalg.cond(scaled) > 1e10:
        raise ValueError("OLS design is singular or ill-conditioned")
    q, r = np.linalg.qr(scaled, mode="reduced")
    left_inverse = np.linalg.solve(r, q.T) / norms[:, None]
    beta = _normal_solution(data)
    if not np.allclose(left_inverse @ y, beta, rtol=1e-7, atol=1e-10):
        raise ValueError("Numerical OLS disagrees with the exact decimal solution")
    return dict(zip(keys, beta)), x, y, q, left_inverse


def _reset(fitted, y, q, residual, stats, np, notes):
    df = len(y) - q.shape[1] - 1
    # Residualize the added squared fitted term against the original design.
    added = (fitted - np.mean(fitted))**2
    orthogonal = added - q @ (q.T @ added)
    length = np.linalg.norm(orthogonal)
    if df <= 0 or length <= 1e-12*np.linalg.norm(added):
        notes.append("RESET-2 has insufficient residual degrees of freedom or a redundant squared term.")
        return None
    direction = orthogonal / length
    component = float(direction @ residual)
    errors = residual - direction*component
    remaining = float(errors @ errors)
    if remaining <= 1e-24 * float(residual @ residual):
        notes.append("RESET-2 has no remaining residual variance after augmentation.")
        return None
    f = component**2 * df / remaining
    return {"f": f, "p": float(stats.f.sf(f, 1, df)), "df": [1, df]}


def _portable_linear(spec, data, indices, notes):
    """Compute HC3 and influence from the rational normal system and its inverse."""
    keys = [_INTERCEPT, *spec["covariates"]]
    n, p = len(data), len(keys)
    df = n-p
    if df <= 0:
        raise ValueError("OLS needs positive residual degrees of freedom")
    beta, inverse = _normal_solution(data, inverse=True)
    rows = [[Fraction(1), *map(_rational, row[:-1])] for row in data]
    outcomes = [_rational(row[-1]) for row in data]

    def product(a, b):
        return sum(x*y for x, y in zip(a, b))

    fitted = [product(beta, row) for row in rows]
    residual = [y-f for y, f in zip(outcomes, fitted)]
    ss = product(residual, residual)
    left = [[product(weights, row) for row in rows] for weights in inverse]
    influence = [product(row, column) for row, column in zip(rows, zip(*left))]
    if ss <= 0 or max(influence) >= 1:
        raise ValueError("HC3 requires positive residual variation and leverage below one")
    adjusted = [r/(1-h) for r, h in zip(residual, influence)]
    errors = [math.sqrt(float(sum((w*r)**2 for w, r in zip(weights, adjusted)))) for weights in left]
    if min(errors) <= 0:
        raise ValueError("Undefined HC3 standard error")
    cooks = [float(r*r*h*df/(p*ss)) for r, h in zip(adjusted, influence)]
    flagged = [i for i, c in zip(indices, cooks) if c > 4/n]
    refit = None
    if flagged:
        removed = set(flagged)
        kept = [(i, row) for i, row in zip(indices, data) if i not in removed]
        try:
            if len(kept) <= p:
                raise ValueError("Insufficient residual degrees of freedom")
            alternative = _normal_solution([row for _, row in kept])
            refit = {"used": [i for i, _ in kept], "coefficients": dict(zip(keys, alternative))}
        except ValueError as reason:
            notes.append(f"Influence refit unavailable. {reason}.")
    else:
        notes.append("No observations exceeded Cook's 4/n threshold, so a refit would be identical.")
    squared = [x*x for x in fitted]
    projection = [product(weights, squared) for weights in left]
    extra = [s-product(row, projection) for s, row in zip(squared, rows)]
    size = product(extra, extra)
    gain = product(extra, residual)**2/size if size else 0
    reset = None
    if df > 1 and size and gain < ss:
        f = float(gain*(df-1)/(ss-gain))
        reset = {"f": f, "p": _f_probability(f, 1, df-1), "df": [1, df-1]}
    else:
        notes.append("RESET requires an independent extra term, degrees of freedom and residual variation.")
    low, high = 0.0, 16.0
    for _ in range(64):
        trial = (low+high)/2
        if _f_probability(trial*trial, 1, df) > 0.05:
            low = trial
        else:
            high = trial
    coeffs = dict(zip(keys, map(float, beta)))
    se = dict(zip(keys, errors))
    ci = {k: [v-high*se[k], v+high*se[k]] for k, v in coeffs.items()}
    tails = {k: _f_probability((v/se[k])**2, 1, df) for k, v in coeffs.items()}
    first = keys[1]
    return {"statistic_name": "t", "statistic": coeffs[first]/se[first], "df": [df],
            "p_raw": tails[first], "coefficients": coeffs, "hc3_se": se, "ci95": ci,
            "term_p": tails, "cook_d": cooks, "influential": flagged, "refit": refit, "reset2": reset}


def _linear(spec, data, indices, np, stats, notes):
    if np is None:
        return _portable_linear(spec, data, indices, notes)
    keys = [_INTERCEPT] + spec["covariates"]
    coefficients, x, y, q, jac = _fit(data, keys, np)
    n, p = x.shape
    df = n-p
    fitted = x @ np.asarray(list(coefficients.values()))
    residual = y - fitted
    sse = float(residual @ residual)
    leverage = np.sum(q*q, axis=1)
    if sse <= 1e-26*float(y @ y) or np.any(1-leverage <= 1e-12):
        raise ValueError("HC3 requires nonzero residual variation and leverage below one")
    adjusted = residual/(1-leverage)
    errors = np.linalg.norm(jac*adjusted, axis=1)
    if np.any(errors <= 0) or not np.all(np.isfinite(errors)):
        raise ValueError("Undefined HC3 standard error")
    critical = float(stats.t.ppf(0.975, df))
    se = dict(zip(keys, map(float, errors)))
    intervals = {k: [v-critical*se[k], v+critical*se[k]] for k, v in coefficients.items()}
    tails = {k: float(2*stats.t.sf(abs(v/se[k]), df)) for k, v in coefficients.items()}
    cooks = (adjusted**2 * leverage / (p*sse/df)).tolist()
    flagged = [row for row, distance in zip(indices, cooks) if distance > 4/n]
    refit = None
    if flagged:
        remove = set(flagged)
        retained = [(row, point) for row, point in zip(indices, data) if row not in remove]
        try:
            alternate = _fit([point for row, point in retained], keys, np)[0]
            refit = {"used": [row for row, point in retained], "coefficients": alternate}
        except (ValueError, np.linalg.LinAlgError) as reason:
            notes.append(f"Influence refit unavailable. {reason}.")
    else:
        notes.append("No observations exceeded Cook's 4/n threshold, so a refit would be identical.")
    reset = _reset(fitted, y, q, residual, stats, np, notes)
    first = keys[1]
    return {"statistic_name": "t", "statistic": coefficients[first]/se[first], "df": [df],
            "p_raw": tails[first], "coefficients": coefficients, "hc3_se": se, "ci95": intervals,
            "term_p": tails, "cook_d": cooks, "influential": flagged, "refit": refit, "reset2": reset}


def evaluate(records, hypotheses):
    """Evaluate the declared primary tests, then adjust within each named family."""
    if not hypotheses:
        raise ValueError("Declare at least one hypothesis")
    np, stats = _dependencies()
    linear_error = np.linalg.LinAlgError if np is not None else ArithmeticError
    results, families, tags = [], {}, set()
    for spec in hypotheses:
        tag, method, family = spec["tag"], spec["method"], spec["family"]
        if tag in tags:
            raise ValueError("Duplicate hypothesis tag")
        tags.add(tag)
        notes = [] if stats else ["Standard-library calculation. NumPy and SciPy were unavailable."]
        try:
            used, omitted, data = _subset(records, spec)
            if method == "ols":
                output = _linear(spec, data, used, np, stats, notes)
            elif method == "fisher":
                output = _binary(spec, data, stats, notes)
            else:
                output = _continuous(spec, data, stats, notes)
            if output["p_raw"] is not None and not 0 <= output["p_raw"] <= 1:
                raise ValueError("The primary p-value is undefined")
            output.update(tag=tag, method=method, family=family, used=used, omitted=omitted, notes=notes)
            json.dumps(output, allow_nan=False)
        except (KeyError, ValueError, ArithmeticError, linear_error) as exc:
            raise ValueError(f"Cannot evaluate {tag!r}: {exc}") from exc
        results.append(output)
        families.setdefault(family, []).append(output)
    for group in families.values():
        ceiling = 0.0
        for output in group:
            output["p_holm"] = None
        estimable = [item for item in group if item["p_raw"] is not None]
        for rank, output in enumerate(sorted(estimable, key=lambda item: item["p_raw"])):
            ceiling = max(ceiling, output["p_raw"]*(len(group)-rank))
            output["p_holm"] = min(1.0, ceiling)
    return results


if __name__ == "__main__":
    argparse.ArgumentParser(description="Numerical routines for the run-tests subcommand.").print_help()
