"""13+ statistical methods (describe, auto, welch_t, student_t, mann_whitney, anova, welch_anova, kruskal, paired_t, wilcoxon, pearson, spearman, chi_square rxc, fisher, ols) + editable SVG diagnostics."""

import sys

sys.dont_write_bytecode = True

import hashlib
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None

try:
    from scipy import stats as sp_stats  # type: ignore
except ImportError:
    sp_stats = None

from lib.ingest_and_quality import (
    STRICT_BLOCKED_ROLES,
    is_missing,
    is_obvious_category_code_name,
    parse_float,
)

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _quantile(s_vals: Sequence[float], q: float) -> float:
    n = len(s_vals)
    if n == 0:
        return float("nan")
    if n == 1:
        return s_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    return s_vals[lo] * (1.0 - (pos - lo)) + s_vals[hi] * (pos - lo)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _t_crit(df: float) -> float:
    if df <= 0:
        return 1.959963984540054
    if sp_stats is not None:
        return float(sp_stats.t.ppf(0.975, df))
    z = 1.959963984540054
    return z + (z**3 + z) / (4.0 * df)


def _t_p2(t_val: float, df: float) -> float:
    if sp_stats is not None and df > 0:
        return float(2.0 * sp_stats.t.sf(abs(t_val), df))
    return float(2.0 * (1.0 - _norm_cdf(abs(t_val))))


def _f_p(f_val: float, df1: float, df2: float) -> float:
    if f_val <= 0:
        return 1.0
    if sp_stats is not None and df1 > 0 and df2 > 0:
        return float(sp_stats.f.sf(f_val, df1, df2))
    z = ((f_val ** (1.0 / 3.0)) * (1.0 - 2.0 / (9.0 * df2)) - (1.0 - 2.0 / (9.0 * df1))) / math.sqrt(
        2.0 / (9.0 * df1) + (f_val ** (2.0 / 3.0)) * 2.0 / (9.0 * df2)
    )
    return float(max(0.0, min(1.0, 1.0 - _norm_cdf(z))))


def _chi2_p(stat: float, df: int) -> float:
    if stat <= 0:
        return 1.0
    if sp_stats is not None and df > 0:
        return float(sp_stats.chi2.sf(stat, df))
    z = ((stat / df) ** (1.0 / 3.0) - (1.0 - 2.0 / (9.0 * df))) / math.sqrt(2.0 / (9.0 * df))
    return float(max(0.0, min(1.0, 1.0 - _norm_cdf(z))))


def _holm(pvals: Sequence[float]) -> List[float]:
    m = len(pvals)
    idx = sorted(enumerate(pvals), key=lambda kv: kv[1])
    out = [0.0] * m
    run_max = 0.0
    for r, (orig_i, p) in enumerate(idx):
        run_max = max(run_max, min(1.0, p * (m - r)))
        out[orig_i] = run_max
    return out


def _normality_test(vals: Sequence[float]) -> Dict[str, Any]:
    n = len(vals)
    if n < 3 or _sd(vals) < 1e-12:
        return {"test": "shapiro", "n": n, "stat": None, "p_value": None, "normal_ok": None, "note": "insufficient_or_zero_variance"}
    if sp_stats is not None and n <= 5000:
        w, p = sp_stats.shapiro(vals)
        return {"test": "shapiro", "n": n, "stat": round(float(w), 6), "p_value": round(float(p), 8), "normal_ok": float(p) >= 0.05}
    m, s = _mean(vals), _sd(vals)
    skew = sum(((x - m) / s) ** 3 for x in vals) / n
    kurt = sum(((x - m) / s) ** 4 for x in vals) / n - 3.0
    jb = (n / 6.0) * (skew * skew + 0.25 * kurt * kurt)
    p = _chi2_p(jb, 2)
    return {"test": "jarque_bera", "n": n, "stat": round(jb, 6), "p_value": round(p, 8), "normal_ok": p >= 0.05}


def _variance_homogeneity(arrays: Sequence[Sequence[float]]) -> Dict[str, Any]:
    if len(arrays) < 2 or any(len(a) < 2 for a in arrays):
        return {"test": "levene", "stat": None, "p_value": None, "equal_var_ok": None}
    if all(_sd(a) < 1e-12 for a in arrays):
        return {"test": "levene_brown_forsythe", "stat": None, "p_value": None, "equal_var_ok": None, "note": "zero_variance"}
    if sp_stats is not None:
        try:
            st, p = sp_stats.levene(*arrays, center="median")
            return {"test": "levene_brown_forsythe", "stat": round(float(st), 6), "p_value": round(float(p), 8), "equal_var_ok": float(p) >= 0.05}
        except Exception:
            pass
    sds = [_sd(a) for a in arrays]
    mx, mn = max(sds), max(min(sds), 1e-12)
    ratio = (mx / mn) ** 2
    return {"test": "variance_ratio_fallback", "stat": round(ratio, 4), "p_value": None, "equal_var_ok": ratio <= 4.0}


def _describe_col(vals: Sequence[float]) -> Dict[str, Any]:
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "median": None, "q1": None, "q3": None, "iqr": None, "min": None, "max": None, "ci_95": None}
    s = sorted(vals)
    m, sd = _mean(s), _sd(s)
    q1, med, q3 = _quantile(s, 0.25), _quantile(s, 0.5), _quantile(s, 0.75)
    half = _t_crit(n - 1) * (sd / math.sqrt(n)) if n > 1 else 0.0
    return {
        "n": n, "mean": round(m, 6), "sd": round(sd, 6), "median": round(med, 6),
        "q1": round(q1, 6), "q3": round(q3, 6), "iqr": round(q3 - q1, 6),
        "min": round(s[0], 6), "max": round(s[-1], 6),
        "ci_95": [round(m - half, 6), round(m + half, 6)],
    }


def _ranks(xs: Sequence[float]) -> List[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j + 2) / 2.0
        for k in range(i, j + 1):
            out[order[k]] = avg
        i = j + 1
    return out


def _two_group(xs: Sequence[float], ys: Sequence[float], method: str, g0: str, g1: str) -> Dict[str, Any]:
    n1, n2 = len(xs), len(ys)
    m1, m2 = _mean(xs), _mean(ys)
    sd1, sd2 = _sd(xs), _sd(ys)
    diff = m1 - m2
    direction = f"{g0} > {g1}" if diff > 0 else (f"{g0} < {g1}" if diff < 0 else f"{g0} = {g1}")
    if sd1 < 1e-12 and sd2 < 1e-12:
        return {
            "method": method, "n": n1 + n2, "estimate": round(diff, 6), "ci_95": None,
            "stat": None, "df": None, "p_value": None, "effect_size_name": "hedges_g", "effect_size": None,
            "direction": direction, "estimation_stopped": True, "estimation_stopped_reason": "zero_variance_in_both_groups",
        }
    v1, v2 = sd1 * sd1, sd2 * sd2
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / max(n1 + n2 - 2, 1))
    hedges_g = ((diff / sp) * (1.0 - 3.0 / max(4.0 * (n1 + n2) - 9.0, 1.0))) if sp > 1e-15 else 0.0

    if method == "mann_whitney":
        if sp_stats is not None:
            r = sp_stats.mannwhitneyu(xs, ys, alternative="two-sided")
            stat, pval = float(r.statistic), float(r.pvalue)
        else:
            u1 = sum(1.0 if a > b else (0.5 if a == b else 0.0) for a in xs for b in ys)
            mu = n1 * n2 / 2.0
            sig = math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12.0)
            stat, pval = u1, float(2.0 * (1.0 - _norm_cdf(abs((u1 - mu) / max(sig, 1e-12)))))
        rb = (2.0 * stat) / max(n1 * n2, 1) - 1.0
        # Hodges-Lehmann median pairwise diff + approximate CI
        pdiffs = sorted(a - b for a in xs for b in ys)
        hl_est = _quantile(pdiffs, 0.5)
        return {
            "method": "mann_whitney", "n": n1 + n2, "estimate": round(hl_est, 6),
            "mean_diff": round(diff, 6), "ci_95": [round(_quantile(pdiffs, 0.025), 6), round(_quantile(pdiffs, 0.975), 6)],
            "stat": round(stat, 6), "df": None, "p_value": round(pval, 8),
            "effect_size_name": "rank_biserial_r", "effect_size": round(rb, 6),
            "direction": direction, "estimation_stopped": False,
        }

    if method == "student_t":
        se = sp * math.sqrt(1.0 / n1 + 1.0 / n2)
        df = float(n1 + n2 - 2)
    else:
        method = "welch_t"
        se = math.sqrt(v1 / n1 + v2 / n2)
        den = ((v1 / n1) ** 2) / max(n1 - 1, 1) + ((v2 / n2) ** 2) / max(n2 - 1, 1)
        df = ((v1 / n1 + v2 / n2) ** 2) / max(den, 1e-15)
    t_s = diff / se if se > 1e-15 else 0.0
    pval = _t_p2(t_s, df)
    half = _t_crit(df) * se
    return {
        "method": method, "n": n1 + n2, "estimate": round(diff, 6), "se": round(se, 6),
        "ci_95": [round(diff - half, 6), round(diff + half, 6)],
        "stat": round(t_s, 6), "df": round(df, 4), "p_value": round(pval, 8),
        "effect_size_name": "hedges_g", "effect_size": round(hedges_g, 6),
        "direction": direction, "estimation_stopped": False,
    }


def _mat_inv(mat: List[List[float]]) -> List[List[float]]:
    n = len(mat)
    aug = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            raise ValueError("singular_design_matrix")
        aug[col], aug[piv] = aug[piv], aug[col]
        sc = aug[col][col]
        aug[col] = [v / sc for v in aug[col]]
        for r in range(n):
            if r != col:
                f = aug[r][col]
                aug[r] = [aug[r][c] - f * aug[col][c] for c in range(2 * n)]
    return [row[n:] for row in aug]


def _fit_ols(X_rows: List[List[float]], y_vals: List[float], names: List[str]) -> Dict[str, Any]:
    n, p = len(y_vals), len(names)
    if n <= p + 1:
        raise ValueError(f"ols_insufficient_df:n={n},p={p}")
    df_r = float(n - p)
    if np is not None:
        X = np.asarray(X_rows, dtype=float)
        y = np.asarray(y_vals, dtype=float)
        xtx_inv = np.linalg.inv(X.T @ X)
        beta = xtx_inv @ (X.T @ y)
        yhat = X @ beta
        resid = y - yhat
        sse = float(resid @ resid)
        sst = float(np.sum((y - np.mean(y)) ** 2))
        mse = sse / df_r
        cov_o = mse * xtx_inv
        hat = np.einsum("ij,jk,ik->i", X, xtx_inv, X)
        hc3_w = (resid ** 2) / np.maximum((1.0 - hat) ** 2, 1e-12)
        cov_h = xtx_inv @ (X.T @ (X * hc3_w[:, None])) @ xtx_inv
        beta_l, yhat_l, resid_l, hat_l = [float(b) for b in beta], [float(v) for v in yhat], [float(v) for v in resid], [float(v) for v in hat]
        se_o = [float(math.sqrt(max(cov_o[i, i], 0.0))) for i in range(p)]
        se_h = [float(math.sqrt(max(cov_h[i, i], 0.0))) for i in range(p)]
    else:
        xtx = [[sum(X_rows[k][i] * X_rows[k][j] for k in range(n)) for j in range(p)] for i in range(p)]
        xty = [sum(X_rows[k][i] * y_vals[k] for k in range(n)) for i in range(p)]
        inv = _mat_inv(xtx)
        beta_l = [sum(inv[i][j] * xty[j] for j in range(p)) for i in range(p)]
        yhat_l = [sum(X_rows[k][j] * beta_l[j] for j in range(p)) for k in range(n)]
        resid_l = [y_vals[k] - yhat_l[k] for k in range(n)]
        sse = sum(e * e for e in resid_l)
        ym = _mean(y_vals)
        sst = sum((v - ym) ** 2 for v in y_vals)
        mse = sse / df_r
        se_o = [math.sqrt(max(mse * inv[i][i], 0.0)) for i in range(p)]
        hat_l = [sum(X_rows[k][i] * inv[i][j] * X_rows[k][j] for i in range(p) for j in range(p)) for k in range(n)]
        w = [(resid_l[k] ** 2) / max((1.0 - hat_l[k]) ** 2, 1e-12) for k in range(n)]
        meat = [[sum(X_rows[k][i] * w[k] * X_rows[k][j] for k in range(n)) for j in range(p)] for i in range(p)]
        tmp = [[sum(inv[i][m] * meat[m][j] for m in range(p)) for j in range(p)] for i in range(p)]
        cov_h = [[sum(tmp[i][m] * inv[m][j] for m in range(p)) for j in range(p)] for i in range(p)]
        se_h = [math.sqrt(max(cov_h[i][i], 0.0)) for i in range(p)]

    r2 = 1.0 - sse / sst if sst > 1e-15 else 0.0
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1) / df_r
    t_c = _t_crit(df_r)
    coefs = {}
    for i, nm in enumerate(names):
        b, so, sh = beta_l[i], se_o[i], se_h[i]
        to, th = (b / so if so > 1e-15 else 0.0), (b / sh if sh > 1e-15 else 0.0)
        coefs[nm] = {
            "coef": round(b, 6), "se": round(so, 6), "t": round(to, 6), "p_value": round(_t_p2(to, df_r), 8),
            "ci_95": [round(b - t_c * so, 6), round(b + t_c * so, 6)],
            "se_hc3": round(sh, 6), "t_hc3": round(th, 6), "p_value_hc3": round(_t_p2(th, df_r), 8),
            "ci_95_hc3": [round(b - t_c * sh, 6), round(b + t_c * sh, 6)],
        }
    cooks = [((resid_l[i] ** 2) / max(p * mse, 1e-15)) * (hat_l[i] / max((1.0 - hat_l[i]) ** 2, 1e-12)) for i in range(n)]
    return {"n": n, "df_resid": df_r, "sse": sse, "r2": round(r2, 6), "adj_r2": round(adj_r2, 6), "coefficients": coefs, "yhat": yhat_l, "resid": resid_l, "cooks_d": cooks}


def _select_auto_method(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Tuple[str, str]:
    """Assumption-driven automatic method selector for method='auto'."""
    if spec.get("row_col") and spec.get("col_col"):
        rc, cc = str(spec["row_col"]), str(spec["col_col"])
        r_lv = sorted(set(str(r.get(rc)) for r in rows if not is_missing(r.get(rc))))
        c_lv = sorted(set(str(r.get(cc)) for r in rows if not is_missing(r.get(cc))))
        if len(r_lv) == 2 and len(c_lv) == 2 and len(rows) < 40:
            return "fisher", "2x2_small_sample_fisher_exact"
        return "chi_square", f"{len(r_lv)}x{len(c_lv)}_contingency_chi_square"
    if spec.get("pre_col") and spec.get("post_col"):
        diffs = [parse_float(r.get(spec["post_col"])) - parse_float(r.get(spec["pre_col"])) for r in rows if parse_float(r.get(spec["pre_col"])) is not None and parse_float(r.get(spec["post_col"])) is not None]
        nt = _normality_test(diffs)
        return ("paired_t", "normal_paired_diffs") if nt.get("normal_ok") is not False else ("wilcoxon", "non_normal_paired_diffs")
    if spec.get("x") and spec.get("y"):
        if isinstance(spec["x"], list) and len(spec["x"]) > 1:
            return "ols", "multi_predictor_ols_hc3"
        xc = spec["x"][0] if isinstance(spec["x"], list) else str(spec["x"])
        yc = str(spec["y"])
        xs = [v for r in rows if (v := parse_float(r.get(xc))) is not None]
        ys = [v for r in rows if (v := parse_float(r.get(yc))) is not None]
        if _normality_test(xs).get("normal_ok") is not False and _normality_test(ys).get("normal_ok") is not False:
            return "pearson", "bivariate_normality_plausible"
        return "spearman", "non_normal_rank_correlation"
    if spec.get("value_col") and spec.get("group_col"):
        val_c, grp_c = str(spec["value_col"]), str(spec["group_col"])
        grouped: Dict[str, List[float]] = {}
        for r in rows:
            g, v = r.get(grp_c), parse_float(r.get(val_c))
            if not is_missing(g) and v is not None:
                grouped.setdefault(str(g), []).append(v)
        arrays = [grouped[k] for k in sorted(grouped.keys())]
        all_norm = all(_normality_test(a).get("normal_ok") is not False for a in arrays)
        eq_var = _variance_homogeneity(arrays).get("equal_var_ok") is not False
        if len(arrays) == 2:
            if not all_norm:
                return "mann_whitney", "two_group_non_normal"
            return ("student_t", "two_group_normal_equal_var") if eq_var else ("welch_t", "two_group_normal_unequal_var")
        if not all_norm:
            return "kruskal", "multi_group_non_normal"
        return ("anova", "multi_group_normal_equal_var") if eq_var else ("welch_anova", "multi_group_normal_unequal_var")
    return "describe", "single_variable_descriptive"


def _is_low_card_int_series(rows: Sequence[Dict[str, Any]], col: str) -> bool:
    nums = [fv for r in rows if (fv := parse_float(r.get(col))) is not None]
    if len(nums) < 6:
        return False
    if not all(abs(v - round(v)) < 1e-9 for v in nums):
        return False
    uniq = set(int(round(v)) for v in nums)
    return 2 <= len(uniq) <= 6 and len(nums) >= max(6, len(uniq) * 2)


def _check_continuous_predictors(
    rows: Sequence[Dict[str, Any]],
    tid: str,
    cols: Sequence[str],
    low_card_int_cols: Sequence[str],
    column_roles: Optional[Dict[str, str]],
    advisory_int_cols: Optional[Sequence[str]],
    allow_int_cont: bool,
) -> List[str]:
    """Hard-block ONLY explicit categorical/group/identifier roles or obvious category-code names; return advisory cols otherwise."""
    if allow_int_cont:
        return []
    exp_roles = {str(k): str(v).strip().lower() for k, v in (column_roles or {}).items()}
    strict_set = set(low_card_int_cols or ())
    adv_set = set(advisory_int_cols or ())
    blocked: List[str] = []
    advisories: List[str] = []

    for c in cols:
        role = exp_roles.get(c, "")
        if role in STRICT_BLOCKED_ROLES:
            blocked.append(c)
            continue
        if role == "continuous":
            if c in adv_set or _is_low_card_int_series(rows, c):
                advisories.append(c)
            continue
        if is_obvious_category_code_name(c) and (c in strict_set or _is_low_card_int_series(rows, c)):
            blocked.append(c)
            continue
        if c in adv_set or c in strict_set or _is_low_card_int_series(rows, c):
            advisories.append(c)

    if blocked:
        raise ValueError(f"low_cardinality_integer_group_used_as_continuous:{tid}:{','.join(blocked)}")
    return sorted(set(advisories))


def run_confirmatory_test(
    rows: Sequence[Dict[str, Any]],
    spec: Dict[str, Any],
    low_card_int_cols: Sequence[str] = (),
    column_roles: Optional[Dict[str, str]] = None,
    advisory_int_cols: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Execute one confirmatory statistical test across 13+ standard methods (describe, auto, group, paired, corr, categorical rxc, ols)."""
    tid = str(spec["id"])
    method = str(spec["method"]).lower()
    allow_int_cont = bool(spec.get("allow_integer_code_as_continuous", False))

    if method == "auto":
        chosen, rationale = _select_auto_method(rows, spec)
        sub_spec = dict(spec)
        sub_spec["method"] = chosen
        res = run_confirmatory_test(rows, sub_spec, low_card_int_cols, column_roles=column_roles, advisory_int_cols=advisory_int_cols)
        res["requested_method"] = "auto"
        res["selected_method"] = chosen
        res["selection_rationale"] = rationale
        return res

    if method == "describe":
        val_c = str(spec["value_col"])
        grp_c = spec.get("group_col")
        all_vals = [v for r in rows if (v := parse_float(r.get(val_c))) is not None]
        ov = _describe_col(all_vals)
        by_group: Dict[str, Any] = {}
        plot_d: Dict[str, List[float]] = {}
        if grp_c:
            grouped: Dict[str, List[float]] = {}
            for r in rows:
                g, v = r.get(str(grp_c)), parse_float(r.get(val_c))
                if not is_missing(g) and v is not None:
                    grouped.setdefault(str(g), []).append(v)
            for g in sorted(grouped.keys()):
                by_group[g] = _describe_col(grouped[g])
                plot_d[g] = grouped[g]
        else:
            plot_d[val_c] = all_vals
        return {
            "id": tid, "method": "describe", "value_col": val_c, "group_col": grp_c, "unit": spec.get("unit", ""),
            "n": ov["n"], "estimate": ov["mean"], "ci_95": ov["ci_95"], "median": ov["median"], "iqr": ov["iqr"], "sd": ov["sd"],
            "stat": None, "df": None, "p_value": None, "effect_size_name": "iqr", "effect_size": ov["iqr"],
            "direction": "descriptive_summary", "by_group": by_group,
            "assumptions": {"normality": _normality_test(all_vals)}, "posthoc_holm": [], "estimation_stopped": ov["n"] == 0,
            "plot_data": plot_d if all_vals else None,
        }

    if method in ("welch_t", "student_t", "mann_whitney", "anova", "welch_anova", "kruskal"):
        val_c, grp_c = str(spec["value_col"]), str(spec["group_col"])
        grouped: Dict[str, List[float]] = {}
        for r in rows:
            g, v = r.get(grp_c), parse_float(r.get(val_c))
            if not is_missing(g) and v is not None:
                grouped.setdefault(str(g), []).append(v)
        g_order = [str(g) for g in spec["groups"] if str(g) in grouped] if spec.get("groups") else sorted(grouped.keys())
        if len(g_order) < 2:
            return {"id": tid, "method": method, "n": 0, "estimation_stopped": True, "estimation_stopped_reason": "fewer_than_2_groups"}
        norm_checks = {g: _normality_test(grouped[g]) for g in g_order}
        arrays = [grouped[g] for g in g_order]
        var_check = _variance_homogeneity(arrays)
        if method in ("welch_t", "student_t", "mann_whitney"):
            res = _two_group(arrays[0], arrays[1], method, g_order[0], g_order[1])
            res.update({"id": tid, "value_col": val_c, "group_col": grp_c, "groups": g_order[:2], "unit": spec.get("unit", ""), "assumptions": {"normality": norm_checks, "homogeneity": var_check}, "posthoc_holm": [], "plot_data": {g: grouped[g] for g in g_order[:2]}})
            return res

        k = len(arrays)
        tot_n = sum(len(a) for a in arrays)
        if all(_sd(a) < 1e-12 for a in arrays):
            return {"id": tid, "method": method, "n": tot_n, "groups": g_order, "estimation_stopped": True, "estimation_stopped_reason": "zero_variance_all_groups", "posthoc_holm": []}
        if method == "kruskal":
            if sp_stats is not None:
                kr = sp_stats.kruskal(*arrays)
                stat, pval = float(kr.statistic), float(kr.pvalue)
            else:
                all_it = sorted((v, gi) for gi, a in enumerate(arrays) for v in a)
                rks = _ranks([x[0] for x in all_it])
                rsum = [0.0] * k
                for (_, gi), rk in zip(all_it, rks):
                    rsum[gi] += rk
                stat = (12.0 / (tot_n * (tot_n + 1))) * sum((rsum[i] ** 2) / len(arrays[i]) for i in range(k)) - 3.0 * (tot_n + 1)
                pval = _chi2_p(stat, k - 1)
            df_str, eff_n, eff_v, ph_m = f"{k - 1}", "epsilon_squared", max(0.0, (stat - k + 1) / max(tot_n - k, 1)), "mann_whitney"
        elif method == "welch_anova":
            ws = [len(a) / max(_sd(a) ** 2, 1e-12) for a in arrays]
            wsum = sum(ws)
            xb = sum(w * _mean(a) for w, a in zip(ws, arrays)) / wsum
            num = sum(w * (_mean(a) - xb) ** 2 for w, a in zip(ws, arrays)) / (k - 1)
            lam = sum(((1.0 - w / wsum) ** 2) / max(len(a) - 1, 1) for w, a in zip(ws, arrays))
            stat = num / max(1.0 + (2.0 * (k - 2) / max(k * k - 1, 1)) * lam, 1e-15)
            df2 = (k * k - 1) / max(3.0 * lam, 1e-12)
            pval = _f_p(stat, float(k - 1), df2)
            df_str, eff_n, eff_v, ph_m = f"{k - 1}, {df2:.2f}", "omega_sq_approx", max(0.0, (stat - 1) * (k - 1) / max((stat - 1) * (k - 1) + tot_n, 1)), "welch_t"
        else:
            gm = _mean([v for a in arrays for v in a])
            ssb = sum(len(a) * (_mean(a) - gm) ** 2 for a in arrays)
            ssw = sum((v - _mean(a)) ** 2 for a in arrays for v in a)
            stat = (ssb / (k - 1)) / max(ssw / (tot_n - k), 1e-15)
            pval = _f_p(stat, float(k - 1), float(tot_n - k))
            df_str, eff_n, eff_v, ph_m = f"{k - 1}, {tot_n - k}", "eta_squared", ssb / max(ssb + ssw, 1e-15), "welch_t"

        pairs, raw_ps = [], []
        for i in range(k):
            for j in range(i + 1, k):
                pw = _two_group(arrays[i], arrays[j], ph_m, g_order[i], g_order[j])
                pairs.append({"analysis_id": tid, "group_a": g_order[i], "group_b": g_order[j], "method": ph_m, "estimate": pw.get("estimate"), "p_raw": pw.get("p_value", 1.0)})
                raw_ps.append(pw.get("p_value") if pw.get("p_value") is not None else 1.0)
        for pair, ph in zip(pairs, _holm(raw_ps)):
            pair["p_holm"] = round(ph, 8)
            pair["significant"] = ph < 0.05
        means = [_mean(a) for a in arrays]
        hi_g, lo_g = g_order[means.index(max(means))], g_order[means.index(min(means))]
        return {
            "id": tid, "method": method, "value_col": val_c, "group_col": grp_c, "groups": g_order, "unit": spec.get("unit", ""),
            "n": tot_n, "estimate": round(max(means) - min(means), 6), "ci_95": None,
            "stat": round(stat, 6), "df": df_str, "p_value": round(pval, 8),
            "effect_size_name": eff_n, "effect_size": round(eff_v, 6), "direction": f"max:{hi_g} > min:{lo_g}",
            "assumptions": {"normality": norm_checks, "homogeneity": var_check}, "posthoc_holm": pairs, "estimation_stopped": False,
            "plot_data": {g: grouped[g] for g in g_order},
        }

    if method in ("paired_t", "wilcoxon"):
        id_c = spec.get("id_col")
        pre_c = str(spec.get("pre_col") or spec.get("before_col") or spec.get("col1") or "")
        post_c = str(spec.get("post_col") or spec.get("after_col") or spec.get("col2") or "")
        if not pre_c or not post_c:
            return {"id": tid, "method": method, "n": 0, "estimation_stopped": True, "estimation_stopped_reason": "missing_pre_or_post_col", "posthoc_holm": []}
        pairs_d: List[Tuple[str, float, float]] = []
        for idx, r in enumerate(rows):
            sid = str(r.get(str(id_c), "")).strip() if id_c else f"row_{idx + 1}"
            a, b = parse_float(r.get(pre_c)), parse_float(r.get(post_c))
            if sid and a is not None and b is not None:
                pairs_d.append((sid, a, b))
        if len(pairs_d) < 2:
            return {"id": tid, "method": method, "n": len(pairs_d), "estimation_stopped": True, "estimation_stopped_reason": "insufficient_pairs", "posthoc_holm": []}
        diffs = [b - a for _, a, b in pairs_d]
        md, sd = _mean(diffs), _sd(diffs)
        if sd < 1e-12:
            return {"id": tid, "method": method, "n": len(diffs), "estimate": round(md, 6), "estimation_stopped": True, "estimation_stopped_reason": "zero_variance_in_differences", "posthoc_holm": []}
        se = sd / math.sqrt(len(diffs))
        df = float(len(diffs) - 1)
        half = _t_crit(df) * se
        if method == "wilcoxon" and sp_stats is not None:
            try:
                wr = sp_stats.wilcoxon([b for _, _, b in pairs_d], [a for _, a, _ in pairs_d], alternative="two-sided")
                stat, pval = float(wr.statistic), float(wr.pvalue)
            except ValueError as exc:
                return {"id": tid, "method": method, "n": len(diffs), "estimate": round(md, 6), "estimation_stopped": True, "estimation_stopped_reason": f"wilcoxon_zero_diff_or_error:{exc}", "posthoc_holm": []}
        else:
            stat = md / se
            pval = _t_p2(stat, df)
        pair_warns = ["paired_by_row_index_no_id_col"] if not id_c else []
        return {
            "id": tid, "method": method, "n": len(diffs), "unit": spec.get("unit", ""),
            "estimate": round(md, 6), "se": round(se, 6), "ci_95": [round(md - half, 6), round(md + half, 6)],
            "stat": round(stat, 6), "df": df, "p_value": round(pval, 8),
            "effect_size_name": "cohens_dz", "effect_size": round(md / sd, 6),
            "direction": f"{post_c} > {pre_c}" if md > 0 else f"{post_c} <= {pre_c}",
            "assumptions": {"diff_normality": _normality_test(diffs), "paired_by": str(id_c) if id_c else "row_index"},
            "warnings": pair_warns,
            "posthoc_holm": [], "estimation_stopped": False,
            "plot_data": {"pre": [a for _, a, _ in pairs_d], "post": [b for _, _, b in pairs_d]},
        }

    if method in ("pearson", "spearman"):
        xc, yc = str(spec["x"]), str(spec["y"])
        adv_cols = _check_continuous_predictors(rows, tid, [xc, yc], low_card_int_cols, column_roles, advisory_int_cols, allow_int_cont)
        pts = [(vx, vy) for r in rows if (vx := parse_float(r.get(xc))) is not None and (vy := parse_float(r.get(yc))) is not None]
        if len(pts) < 3:
            return {"id": tid, "method": method, "n": len(pts), "estimation_stopped": True, "estimation_stopped_reason": "n_lt_3", "posthoc_holm": []}
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if _sd(xs) < 1e-12 or _sd(ys) < 1e-12:
            return {"id": tid, "method": method, "n": len(pts), "estimation_stopped": True, "estimation_stopped_reason": "zero_variance", "posthoc_holm": []}
        a, b = (_ranks(xs), _ranks(ys)) if method == "spearman" else (xs, ys)
        ma, mb = _mean(a), _mean(b)
        r_v = max(-1.0, min(1.0, sum((u - ma) * (v - mb) for u, v in zip(a, b)) / math.sqrt(sum((u - ma) ** 2 for u in a) * sum((v - mb) ** 2 for v in b))))
        if abs(r_v) >= 0.9999999:
            pval, ci = 0.0, [round(r_v, 6), round(r_v, 6)]
        else:
            t_s = r_v * math.sqrt((len(pts) - 2) / max(1.0 - r_v * r_v, 1e-15))
            pval = _t_p2(t_s, float(len(pts) - 2))
            ci = [round(math.tanh(math.atanh(r_v) - 1.959964 / math.sqrt(len(pts) - 3)), 6), round(math.tanh(math.atanh(r_v) + 1.959964 / math.sqrt(len(pts) - 3)), 6)] if len(pts) > 3 else None
        assump_corr: Dict[str, Any] = {"x_normality": _normality_test(xs), "y_normality": _normality_test(ys)}
        warns_corr: List[str] = []
        if adv_cols:
            assump_corr["low_cardinality_integer_predictor_advisory"] = adv_cols
            warns_corr.append(f"low_cardinality_integer_predictor_advisory:{','.join(adv_cols)}")
        return {
            "id": tid, "method": method, "x": xc, "y": yc, "n": len(pts), "unit": "r",
            "estimate": round(r_v, 6), "ci_95": ci, "stat": round(r_v, 6), "df": len(pts) - 2, "p_value": round(pval, 8),
            "effect_size_name": "r_squared", "effect_size": round(r_v * r_v, 6),
            "direction": "positive" if r_v > 0 else "negative",
            "assumptions": assump_corr, "warnings": warns_corr,
            "posthoc_holm": [], "estimation_stopped": False, "plot_data": {"x": xs, "y": ys},
        }

    if method in ("chi_square", "fisher"):
        rc, cc = str(spec["row_col"]), str(spec["col_col"])
        cnt: Dict[Tuple[str, str], int] = {}
        rs_s, cs_s = set(), set()
        for r in rows:
            rv, cv = r.get(rc), r.get(cc)
            if not is_missing(rv) and not is_missing(cv):
                rs_s.add(str(rv))
                cs_s.add(str(cv))
                cnt[(str(rv), str(cv))] = cnt.get((str(rv), str(cv)), 0) + 1
        r_lv, c_lv = sorted(rs_s), sorted(cs_s)
        tbl = [[cnt.get((a, b), 0) for b in c_lv] for a in r_lv]
        n = sum(sum(rw) for rw in tbl)
        rsum = [sum(rw) for rw in tbl]
        csum = [sum(tbl[i][j] for i in range(len(r_lv))) for j in range(len(c_lv))]
        if n < 4 or len(r_lv) < 2 or len(c_lv) < 2 or any(s == 0 for s in rsum) or any(s == 0 for s in csum):
            return {"id": tid, "method": method, "n": n, "table": tbl, "estimation_stopped": True, "estimation_stopped_reason": "degenerate_sparse_table", "posthoc_holm": []}
        exp = [[rsum[i] * csum[j] / n for j in range(len(c_lv))] for i in range(len(r_lv))]
        min_e = min(e for rw in exp for e in rw)
        chi2 = sum(((tbl[i][j] - exp[i][j]) ** 2) / exp[i][j] for i in range(len(r_lv)) for j in range(len(c_lv)))
        df = (len(r_lv) - 1) * (len(c_lv) - 1)
        cv = math.sqrt(chi2 / (n * max(min(len(r_lv) - 1, len(c_lv) - 1), 1)))
        is_2x2 = len(r_lv) == 2 and len(c_lv) == 2
        stopped, stop_r = False, None
        if method == "chi_square" and min_e < 1.0:
            stopped, stop_r = True, f"sparse_expected_lt_1:{min_e:.3f}"
            pval = float(sp_stats.fisher_exact(tbl)[1]) if (is_2x2 and sp_stats is not None) else None
        elif method == "fisher" and is_2x2 and sp_stats is not None:
            pval = float(sp_stats.fisher_exact(tbl)[1])
        else:
            pval = _chi2_p(chi2, df)
        or_v, or_ci, rd_v, rd_ci = None, None, None, None
        if is_2x2:
            a, b, c, d = tbl[0][0], tbl[0][1], tbl[1][0], tbl[1][1]
            p1, p2 = a / (a + b), c / (c + d)
            rd_v = round(p1 - p2, 6)
            se_rd = math.sqrt(p1 * (1 - p1) / (a + b) + p2 * (1 - p2) / (c + d))
            rd_ci = [round(rd_v - 1.959964 * se_rd, 6), round(rd_v + 1.959964 * se_rd, 6)]
            if min(a, b, c, d) == 0:
                stopped, stop_r = True, stop_r or "zero_cell_in_2x2_or_stopped"
            else:
                or_raw = (a * d) / (b * c)
                se_l = math.sqrt(1 / a + 1 / b + 1 / c + 1 / d)
                or_v = round(or_raw, 6)
                or_ci = [round(math.exp(math.log(or_raw) - 1.959964 * se_l), 6), round(math.exp(math.log(or_raw) + 1.959964 * se_l), 6)]
        est_out = rd_v if is_2x2 else round(cv, 6)
        unit_out = "risk_diff" if is_2x2 else "cramers_v"
        return {
            "id": tid, "method": method, "n": n, "shape": f"{len(r_lv)}x{len(c_lv)}", "row_levels": r_lv, "col_levels": c_lv, "table": tbl, "unit": unit_out,
            "estimate": est_out, "ci_95": rd_ci, "risk_difference": rd_v, "rd_ci_95": rd_ci, "odds_ratio": or_v, "or_ci_95": or_ci,
            "cramers_v": round(cv, 6), "stat": round(chi2, 6), "df": df, "p_value": round(pval, 8) if pval is not None else None,
            "effect_size_name": "cramers_v", "effect_size": round(cv, 6), "direction": "associated" if (pval is not None and pval < 0.05) else "no_clear_assoc",
            "assumptions": {"min_expected": round(min_e, 4), "table_shape": f"{len(r_lv)}x{len(c_lv)}"},
            "posthoc_holm": [], "estimation_stopped": stopped, "estimation_stopped_reason": stop_r,
        }

    if method == "ols":
        yc = str(spec["y"])
        xcs = [str(c) for c in (spec["x"] if isinstance(spec["x"], list) else [spec["x"]])]
        adv_cols = _check_continuous_predictors(rows, tid, xcs, low_card_int_cols, column_roles, advisory_int_cols, allow_int_cont)
        X_r, y_v, r_ids = [], [], []
        for idx, r in enumerate(rows):
            yv = parse_float(r.get(yc))
            xvs = [parse_float(r.get(c)) for c in xcs]
            if yv is not None and all(v is not None for v in xvs):
                X_r.append([1.0] + [float(v) for v in xvs])
                y_v.append(yv)
                r_ids.append(str(r.get(spec.get("id_col", ""), f"row_{idx + 1}")))
        if len(y_v) <= len(xcs) + 2 or _sd(y_v) < 1e-12:
            return {"id": tid, "method": "ols", "n": len(y_v), "estimation_stopped": True, "estimation_stopped_reason": "zero_variance_or_insufficient_n", "posthoc_holm": []}
        names = ["intercept"] + xcs
        fit = _fit_ols(X_r, y_v, names)
        res_norm = _normality_test(fit["resid"])
        reset_f, reset_p = 0.0, 1.0
        if fit["n"] > len(names) + 2:
            try:
                aug = _fit_ols([row + [yh * yh] for row, yh in zip(X_r, fit["yhat"])], y_v, names + ["yhat_sq"])
                df_u = float(fit["n"] - len(names) - 1)
                reset_f = max(0.0, (fit["sse"] - aug["sse"]) / max(aug["sse"] / df_u, 1e-15))
                reset_p = _f_p(reset_f, 1.0, df_u)
            except ValueError:
                pass
        thr = 4.0 / fit["n"]
        infl = [i for i, d in enumerate(fit["cooks_d"]) if d > thr]
        infl_ids = [r_ids[i] for i in infl]
        refit = None
        if infl and (fit["n"] - len(infl)) > len(names) + 1:
            try:
                rf = _fit_ols([X_r[i] for i in range(fit["n"]) if i not in infl], [y_v[i] for i in range(fit["n"]) if i not in infl], names)
                refit = {"n": rf["n"], "excluded_ids": infl_ids, "r2": rf["r2"], "coefficients": rf["coefficients"]}
            except ValueError:
                pass
        px = fit["coefficients"][xcs[0]]
        assump_ols: Dict[str, Any] = {
            "residual_normality": res_norm,
            "ramsey_reset2": {"f_stat": round(reset_f, 6), "p_value": round(reset_p, 8), "specification_ok": reset_p >= 0.05},
        }
        warns_ols: List[str] = []
        if adv_cols:
            assump_ols["low_cardinality_integer_predictor_advisory"] = adv_cols
            warns_ols.append(f"low_cardinality_integer_predictor_advisory:{','.join(adv_cols)}")
        return {
            "id": tid, "method": "ols", "y": yc, "x": xcs, "n": fit["n"], "unit": spec.get("unit", ""),
            "estimate": px["coef"], "ci_95": px["ci_95"], "ci_95_hc3": px["ci_95_hc3"],
            "stat": px["t_hc3"], "df": fit["df_resid"], "p_value": px["p_value"], "p_value_hc3": px["p_value_hc3"],
            "r2": fit["r2"], "adj_r2": fit["adj_r2"], "effect_size_name": "r_squared", "effect_size": fit["r2"],
            "direction": "positive_slope" if px["coef"] > 0 else "negative_slope",
            "coefficients": fit["coefficients"], "influential_ids": infl_ids, "cooks_d_refit": refit,
            "assumptions": assump_ols, "warnings": warns_ols,
            "posthoc_holm": [], "estimation_stopped": False, "plot_data": {"yhat": fit["yhat"], "resid": fit["resid"]},
        }

    raise ValueError(f"unsupported_stat_method:{method}")


def run_auto_exploratory(tables: Dict[str, Dict[str, Any]], quality_by_table: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Run disclosed auto_exploratory descriptives + full continuous-column group screening (up to 20 cols) + Holm + core correlations."""
    descriptives: List[Dict[str, Any]] = []
    screenings: List[Dict[str, Any]] = []
    for tname, tbl in tables.items():
        qinfo = quality_by_table[tname]
        rows_clean = qinfo.get("cleaned_rows", tbl["rows"])
        roles = qinfo["column_roles"]
        strict_cols = list(qinfo.get("strict_categorical_cols") or [])
        adv_cols = list(qinfo.get("advisory_low_card_int_cols") or [])
        cont_cols = [c for c, rl in roles.items() if rl == "continuous"]
        grp_cols = [c for c, rl in roles.items() if rl in ("categorical", "low_cardinality_integer_group")]

        for c in cont_cols:
            vals = [v for r in rows_clean if (v := parse_float(r.get(c))) is not None]
            d = _describe_col(vals)
            d.update({"table": tname, "column": c})
            descriptives.append(d)

        # Pick primary grouping column (prefer 2..6 unique groups, then 2..10)
        main_grp = None
        for limit in (6, 10):
            for gc in grp_cols:
                uniq_g = sorted(set(str(r.get(gc, "")) for r in rows_clean if not is_missing(r.get(gc))))
                if 2 <= len(uniq_g) <= limit:
                    main_grp = gc
                    break
            if main_grp is not None:
                break

        stem = Path(tname.replace("::", "_")).stem
        if main_grp and cont_cols:
            for vc in cont_cols[:20]:
                tid = f"explore_{stem}_{vc}_by_{main_grp}"
                try:
                    res = run_confirmatory_test(
                        rows_clean,
                        {"id": tid, "method": "auto", "value_col": vc, "group_col": main_grp},
                        strict_cols,
                        column_roles=roles,
                        advisory_int_cols=adv_cols,
                    )
                except Exception as exc:
                    res = {
                        "id": tid, "method": "auto", "value_col": vc, "group_col": main_grp, "n": 0,
                        "estimation_stopped": True, "estimation_stopped_reason": str(exc),
                        "posthoc_holm": [], "assumptions": {}, "warnings": [str(exc)],
                    }
                res["table"] = tname
                res["exploratory"] = True
                screenings.append(res)

        if len(cont_cols) >= 2:
            cands = cont_cols[:20]
            corr_pairs: List[Tuple[str, str]] = []
            target_c = cands[-1]
            for xc in cands[:-1][:4]:
                if (xc, target_c) not in corr_pairs:
                    corr_pairs.append((xc, target_c))
            for i in range(min(3, len(cands))):
                for j in range(i + 1, min(3, len(cands))):
                    pair = (cands[i], cands[j])
                    if pair not in corr_pairs and (pair[1], pair[0]) not in corr_pairs:
                        corr_pairs.append(pair)
            for xc, yc in corr_pairs[:6]:
                tid = f"explore_corr_{stem}_{xc}_vs_{yc}"
                try:
                    res = run_confirmatory_test(
                        rows_clean,
                        {"id": tid, "method": "auto", "x": xc, "y": yc},
                        strict_cols,
                        column_roles=roles,
                        advisory_int_cols=adv_cols,
                    )
                except Exception as exc:
                    res = {
                        "id": tid, "method": "auto", "x": xc, "y": yc, "n": 0,
                        "estimation_stopped": True, "estimation_stopped_reason": str(exc),
                        "posthoc_holm": [], "assumptions": {}, "warnings": [str(exc)],
                    }
                res["table"] = tname
                res["exploratory"] = True
                screenings.append(res)

    valid_p_idx = [i for i, r in enumerate(screenings) if isinstance(r.get("p_value"), (int, float))]
    if valid_p_idx:
        adj = _holm([screenings[i]["p_value"] for i in valid_p_idx])
        for i, p_adj in zip(valid_p_idx, adj):
            screenings[i]["p_holm_family"] = round(p_adj, 8)

    return {"mode": "auto_exploratory", "descriptives": descriptives, "results": screenings}


def compute_svg_fingerprint(values: Any) -> str:
    payload = json.dumps(values, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def write_editable_diagnostic_svg(result: Dict[str, Any], out_svg: Path) -> Optional[Dict[str, Any]]:
    """Write 100% editable vector SVG diagnostic plot with embedded data-fingerprint for drift verification."""
    pdata = result.get("plot_data")
    if not pdata:
        return None
    w, h = 520, 300
    root = ET.Element(f"{{{SVG_NS}}}svg", {"width": str(w), "height": str(h), "viewBox": f"0 0 {w} {h}"})
    ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": "0", "y": "0", "width": str(w), "height": str(h), "fill": "#FFFFFF"})
    title = f"{result['id']} ({result['method']}, n={result.get('n')})"
    t_el = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": str(w // 2), "y": "24", "text-anchor": "middle", "font-family": "Arial, sans-serif", "font-size": "13px", "fill": "#1E293B"})
    t_el.text = title
    ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": "56", "y": "40", "width": "430", "height": "210", "fill": "#F8FAFC", "stroke": "#CBD5E1", "stroke-width": "1"})

    fp_payload: Any = {}
    if "yhat" in pdata and "resid" in pdata:
        xs = [round(v, 5) for v in pdata["yhat"]]
        ys = [round(v, 5) for v in pdata["resid"]]
        fp_payload = {"kind": "resid_vs_fitted", "yhat": xs, "resid": ys}
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys + [0.0]), max(ys + [0.0])
        dx, dy = max(xmax - xmin, 1e-9), max(ymax - ymin, 1e-9)
        y0 = 240 - ((0.0 - ymin) / dy) * 190
        ET.SubElement(root, f"{{{SVG_NS}}}line", {"x1": "56", "y1": f"{y0:.1f}", "x2": "486", "y2": f"{y0:.1f}", "stroke": "#E07A5F", "stroke-dasharray": "4,3", "stroke-width": "1.2"})
        for xv, yv in zip(xs, ys):
            px = 66 + ((xv - xmin) / dx) * 410
            py = 240 - ((yv - ymin) / dy) * 190
            ET.SubElement(root, f"{{{SVG_NS}}}circle", {"cx": f"{px:.1f}", "cy": f"{py:.1f}", "r": "3.5", "fill": "#1B4F72"})
    elif "x" in pdata and "y" in pdata:
        xs = [round(v, 5) for v in pdata["x"]]
        ys = [round(v, 5) for v in pdata["y"]]
        fp_payload = {"kind": "scatter", "x": xs, "y": ys}
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        dx, dy = max(xmax - xmin, 1e-9), max(ymax - ymin, 1e-9)
        for xv, yv in zip(xs, ys):
            px = 66 + ((xv - xmin) / dx) * 410
            py = 240 - ((yv - ymin) / dy) * 190
            ET.SubElement(root, f"{{{SVG_NS}}}circle", {"cx": f"{px:.1f}", "cy": f"{py:.1f}", "r": "3.5", "fill": "#2E86AB"})
    else:
        series_means = {k: round(_mean(vs), 5) for k, vs in pdata.items() if vs}
        fp_payload = {"kind": "group_means", "means": series_means}
        keys = list(series_means.keys())
        vals = [series_means[k] for k in keys]
        vmax = max(vals + [1.0])
        step = 400 / max(len(keys), 1)
        for i, k in enumerate(keys):
            v = series_means[k]
            bh = max(4.0, (v / vmax) * 175.0)
            bx = 76 + i * step
            by = 245 - bh
            ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": f"{bx:.1f}", "y": f"{by:.1f}", "width": f"{min(60.0, step * 0.55):.1f}", "height": f"{bh:.1f}", "fill": "#2E86AB"})
            lbl = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": f"{bx + min(30.0, step * 0.27):.1f}", "y": "266", "text-anchor": "middle", "font-family": "Arial, sans-serif", "font-size": "11px", "fill": "#1E293B"})
            lbl.text = str(k)

    fp = compute_svg_fingerprint(fp_payload)
    root.set("data-analysis-id", str(result["id"]))
    root.set("data-fingerprint", fp)
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(out_svg, encoding="utf-8", xml_declaration=True)
    return {"analysis_id": result["id"], "file": out_svg.name, "rel_path": f"figures/{out_svg.name}", "fingerprint": fp}
