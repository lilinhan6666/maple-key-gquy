"""Standard statistical inference engine (6 presets), key-based pairing, HC3/Cook's D/RESET-2, and 1.5xIQR sensitivity."""

import sys

sys.dont_write_bytecode = True

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None

try:
    from scipy import stats as sp_stats  # type: ignore
except ImportError:
    sp_stats = None

from lib.ingest_clean import is_missing_value, parse_number


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _sd(xs: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def _quantile(sorted_xs: Sequence[float], q: float) -> float:
    n = len(sorted_xs)
    if n == 0:
        return float("nan")
    if n == 1:
        return sorted_xs[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return sorted_xs[lo] * (1.0 - frac) + sorted_xs[hi] * frac


def _t_crit(df: float, alpha: float = 0.05) -> float:
    if df <= 0:
        return 1.959963984540054
    if sp_stats is not None:
        return float(sp_stats.t.ppf(1.0 - alpha / 2.0, df))
    # Cornish-Fisher approximation fallback when scipy absent
    z = 1.959963984540054
    return z + (z**3 + z) / (4.0 * df) + (5 * z**5 + 16 * z**3 + 3 * z) / (96.0 * df * df)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _t_sf_two_sided(t_stat: float, df: float) -> float:
    if sp_stats is not None and df > 0:
        return float(2.0 * sp_stats.t.sf(abs(t_stat), df))
    return float(2.0 * (1.0 - _norm_cdf(abs(t_stat))))


def _f_sf(f_stat: float, df1: float, df2: float) -> float:
    if f_stat <= 0:
        return 1.0
    if sp_stats is not None and df1 > 0 and df2 > 0:
        return float(sp_stats.f.sf(f_stat, df1, df2))
    # Normal approximation fallback
    z = ((f_stat ** (1.0 / 3.0)) * (1.0 - 2.0 / (9.0 * df2)) - (1.0 - 2.0 / (9.0 * df1))) / math.sqrt(
        2.0 / (9.0 * df1) + (f_stat ** (2.0 / 3.0)) * 2.0 / (9.0 * df2)
    )
    return float(max(0.0, min(1.0, 1.0 - _norm_cdf(z))))


def _chi2_sf(stat: float, df: int) -> float:
    if stat <= 0:
        return 1.0
    if sp_stats is not None and df > 0:
        return float(sp_stats.chi2.sf(stat, df))
    z = ((stat / df) ** (1.0 / 3.0) - (1.0 - 2.0 / (9.0 * df))) / math.sqrt(2.0 / (9.0 * df))
    return float(max(0.0, min(1.0, 1.0 - _norm_cdf(z))))


def _holm_adjust(pvals: Sequence[float]) -> List[float]:
    m = len(pvals)
    indexed = sorted(enumerate(pvals), key=lambda kv: kv[1])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, (orig_i, p) in enumerate(indexed):
        adj = min(1.0, p * (m - rank))
        running_max = max(running_max, adj)
        adjusted[orig_i] = running_max
    return adjusted


def iqr_fence_filter(rows: Sequence[Dict[str, Any]], cols: Sequence[str], k: float = 1.5) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Filter rows outside [Q1 - 1.5*IQR, Q3 + 1.5*IQR] on specified numeric columns."""
    bounds: Dict[str, Tuple[float, float]] = {}
    for col in cols:
        vals = sorted(v for r in rows if (v := parse_number(r.get(col))) is not None)
        if len(vals) >= 4:
            q1 = _quantile(vals, 0.25)
            q3 = _quantile(vals, 0.75)
            iqr = q3 - q1
            bounds[col] = (q1 - k * iqr, q3 + k * iqr)
    kept: List[Dict[str, Any]] = []
    removed_keys: List[str] = []
    for r in rows:
        outside = False
        for col, (lo, hi) in bounds.items():
            v = parse_number(r.get(col))
            if v is not None and (v < lo or v > hi):
                outside = True
                break
        if outside:
            removed_keys.append(str(r.get("_row_key", "")))
        else:
            kept.append(r)
    return kept, removed_keys


def _describe_values(vals: Sequence[float], missing: int) -> Dict[str, Any]:
    n = len(vals)
    if n == 0:
        return {"n": 0, "missing": missing, "mean": None, "sd": None, "median": None, "q1": None, "q3": None, "iqr": None, "min": None, "max": None, "ci_95": None}
    s = sorted(vals)
    m = _mean(s)
    sd = _sd(s)
    q1 = _quantile(s, 0.25)
    med = _quantile(s, 0.5)
    q3 = _quantile(s, 0.75)
    se = sd / math.sqrt(n) if n > 1 else 0.0
    half = _t_crit(n - 1) * se if n > 1 else 0.0
    return {
        "n": n,
        "missing": missing,
        "mean": round(m, 6),
        "sd": round(sd, 6),
        "median": round(med, 6),
        "q1": round(q1, 6),
        "q3": round(q3, 6),
        "iqr": round(q3 - q1, 6),
        "min": round(s[0], 6),
        "max": round(s[-1], 6),
        "ci_95": [round(m - half, 6), round(m + half, 6)],
    }


def run_describe(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Dict[str, Any]:
    col = str(spec["column"])
    by = spec.get("by")
    included_keys: List[str] = []
    vals: List[float] = []
    missing = 0
    for r in rows:
        v = parse_number(r.get(col))
        if v is None:
            missing += 1
        else:
            vals.append(v)
            included_keys.append(str(r["_row_key"]))

    out: Dict[str, Any] = {
        "analysis_id": spec["id"],
        "preset": "describe",
        "column": col,
        "by": by,
        "n": len(vals),
        "included_keys": included_keys,
        "overall": _describe_values(vals, missing),
    }
    if by:
        groups: Dict[str, List[float]] = {}
        g_miss: Dict[str, int] = {}
        for r in rows:
            gv = r.get(str(by))
            if is_missing_value(gv):
                continue
            gk = str(gv)
            v = parse_number(r.get(col))
            if v is None:
                g_miss[gk] = g_miss.get(gk, 0) + 1
            else:
                groups.setdefault(gk, []).append(v)
        out["by_group"] = {g: _describe_values(vs, g_miss.get(g, 0)) for g, vs in sorted(groups.items())}
    return out


def _two_group_test(xs: Sequence[float], ys: Sequence[float], method: str) -> Dict[str, Any]:
    n1, n2 = len(xs), len(ys)
    m1, m2 = _mean(xs), _mean(ys)
    sd1, sd2 = _sd(xs), _sd(ys)
    v1, v2 = sd1 * sd1, sd2 * sd2
    diff = m1 - m2
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / max(n1 + n2 - 2, 1))
    j_corr = 1.0 - 3.0 / max(4.0 * (n1 + n2) - 9.0, 1.0)
    hedges_g = ((diff / sp) * j_corr) if sp > 1e-15 else 0.0

    if method == "mann_whitney":
        if sp_stats is not None:
            u_res = sp_stats.mannwhitneyu(xs, ys, alternative="two-sided")
            stat, pval = float(u_res.statistic), float(u_res.pvalue)
        else:
            u1 = sum(1.0 if a > b else (0.5 if a == b else 0.0) for a in xs for b in ys)
            mu = n1 * n2 / 2.0
            sig = math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12.0)
            z = (u1 - mu) / max(sig, 1e-12)
            stat, pval = u1, float(2.0 * (1.0 - _norm_cdf(abs(z))))
        rb_r = 1.0 - (2.0 * stat) / max(n1 * n2, 1)
        return {
            "method": "mann_whitney",
            "stat": round(stat, 6),
            "p_value": round(pval, 8),
            "estimate": round(diff, 6),
            "effect_size_name": "rank_biserial_r",
            "effect_size": round(-rb_r, 6),
            "ci_95": None,
        }

    if method == "student_t":
        se = sp * math.sqrt(1.0 / n1 + 1.0 / n2)
        df = float(n1 + n2 - 2)
    else:
        method = "welch_t"
        se = math.sqrt(v1 / n1 + v2 / n2)
        num = (v1 / n1 + v2 / n2) ** 2
        den = ((v1 / n1) ** 2) / max(n1 - 1, 1) + ((v2 / n2) ** 2) / max(n2 - 1, 1)
        df = num / max(den, 1e-15)

    t_stat = diff / se if se > 1e-15 else 0.0
    pval = _t_sf_two_sided(t_stat, df)
    half = _t_crit(df) * se
    return {
        "method": method,
        "stat": round(t_stat, 6),
        "df": round(df, 4),
        "p_value": round(pval, 8),
        "estimate": round(diff, 6),
        "se": round(se, 6),
        "ci_95": [round(diff - half, 6), round(diff + half, 6)],
        "effect_size_name": "hedges_g",
        "effect_size": round(hedges_g, 6),
    }


def run_group_compare(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Dict[str, Any]:
    val_col = str(spec["value_col"])
    grp_col = str(spec["group_col"])
    method = str(spec.get("method", "welch_t")).lower()
    explicit_order = spec.get("groups")

    grouped: Dict[str, List[float]] = {}
    included_keys: List[str] = []
    for r in rows:
        g = r.get(grp_col)
        v = parse_number(r.get(val_col))
        if is_missing_value(g) or v is None:
            continue
        gk = str(g)
        if explicit_order and gk not in explicit_order:
            continue
        grouped.setdefault(gk, []).append(v)
        included_keys.append(str(r["_row_key"]))

    group_names = [str(g) for g in explicit_order if str(g) in grouped] if explicit_order else sorted(grouped.keys())
    if len(group_names) < 2:
        raise ValueError(f"group_compare_requires_at_least_2_groups:{spec['id']}")

    group_summary = {g: _describe_values(grouped[g], 0) for g in group_names}
    total_n = sum(len(grouped[g]) for g in group_names)

    if len(group_names) == 2 and method in ("welch_t", "student_t", "mann_whitney"):
        res = _two_group_test(grouped[group_names[0]], grouped[group_names[1]], method)
        res.update(
            {
                "analysis_id": spec["id"],
                "preset": "group_compare",
                "value_col": val_col,
                "group_col": grp_col,
                "groups": group_names,
                "n": total_n,
                "included_keys": included_keys,
                "group_summary": group_summary,
                "posthoc_holm": [],
            }
        )
        return res

    # Multi-group (k >= 2): anova, welch_anova, kruskal + Holm pairwise post-hoc
    arrays = [grouped[g] for g in group_names]
    k = len(arrays)
    if method == "kruskal":
        if sp_stats is not None:
            k_res = sp_stats.kruskal(*arrays)
            stat, pval = float(k_res.statistic), float(k_res.pvalue)
        else:
            # Rank-based Kruskal-Wallis H
            all_items = sorted((v, gi) for gi, arr in enumerate(arrays) for v in arr)
            ranks: List[float] = [0.0] * len(all_items)
            i = 0
            while i < len(all_items):
                j = i
                while j + 1 < len(all_items) and all_items[j + 1][0] == all_items[i][0]:
                    j += 1
                avg_r = (i + j + 2) / 2.0
                for idx in range(i, j + 1):
                    ranks[idx] = avg_r
                i = j + 1
            r_sums = [0.0] * k
            for (_, gi), rk in zip(all_items, ranks):
                r_sums[gi] += rk
            n_tot = len(all_items)
            stat = (12.0 / (n_tot * (n_tot + 1))) * sum((r_sums[gi] ** 2) / len(arrays[gi]) for gi in range(k)) - 3.0 * (n_tot + 1)
            pval = _chi2_sf(stat, k - 1)
        eff_name = "epsilon_squared"
        eff_val = max(0.0, (stat - k + 1) / max(total_n - k, 1))
        df_info: Dict[str, Any] = {"df": k - 1}
        posthoc_method = "mann_whitney"
    elif method == "welch_anova":
        ws = [len(a) / max(_sd(a) ** 2, 1e-12) for a in arrays]
        w_sum = sum(ws)
        x_bar = sum(w * _mean(a) for w, a in zip(ws, arrays)) / w_sum
        num = sum(w * (_mean(a) - x_bar) ** 2 for w, a in zip(ws, arrays)) / (k - 1)
        lam = sum(((1.0 - w / w_sum) ** 2) / max(len(a) - 1, 1) for w, a in zip(ws, arrays))
        den = 1.0 + (2.0 * (k - 2) / max(k * k - 1, 1)) * lam
        stat = num / max(den, 1e-15)
        df1 = float(k - 1)
        df2 = (k * k - 1) / max(3.0 * lam, 1e-12)
        pval = _f_sf(stat, df1, df2)
        eff_name = "omega_squared_approx"
        eff_val = max(0.0, (stat - 1.0) * df1 / max((stat - 1.0) * df1 + total_n, 1.0))
        df_info = {"df1": round(df1, 4), "df2": round(df2, 4)}
        posthoc_method = "welch_t"
    else:
        method = "anova"
        grand = _mean([v for a in arrays for v in a])
        ss_b = sum(len(a) * (_mean(a) - grand) ** 2 for a in arrays)
        ss_w = sum((v - _mean(a)) ** 2 for a in arrays for v in a)
        df1, df2 = float(k - 1), float(total_n - k)
        stat = (ss_b / max(df1, 1.0)) / max(ss_w / max(df2, 1.0), 1e-15)
        pval = _f_sf(stat, df1, df2)
        eff_name = "eta_squared"
        eff_val = ss_b / max(ss_b + ss_w, 1e-15)
        df_info = {"df1": df1, "df2": df2}
        posthoc_method = "welch_t"

    # Pairwise Holm post-hoc
    pairs: List[Dict[str, Any]] = []
    raw_ps: List[float] = []
    for i in range(k):
        for j in range(i + 1, k):
            pw = _two_group_test(arrays[i], arrays[j], posthoc_method)
            pairs.append(
                {
                    "group_a": group_names[i],
                    "group_b": group_names[j],
                    "method": posthoc_method,
                    "stat": pw["stat"],
                    "estimate": pw["estimate"],
                    "p_raw": pw["p_value"],
                }
            )
            raw_ps.append(pw["p_value"])
    adj_ps = _holm_adjust(raw_ps)
    for pair, p_adj in zip(pairs, adj_ps):
        pair["p_holm"] = round(p_adj, 8)
        pair["significant"] = p_adj < 0.05

    out = {
        "analysis_id": spec["id"],
        "preset": "group_compare",
        "method": method,
        "value_col": val_col,
        "group_col": grp_col,
        "groups": group_names,
        "n": total_n,
        "included_keys": included_keys,
        "stat": round(stat, 6),
        "p_value": round(pval, 8),
        "effect_size_name": eff_name,
        "effect_size": round(eff_val, 6),
        "group_summary": group_summary,
        "posthoc_holm": pairs,
    }
    out.update(df_info)
    return out


def run_paired_compare(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Dict[str, Any]:
    """Key-based paired_t or wilcoxon; NEVER align by row index; report both paired & marginal diffs."""
    method = str(spec.get("method", "paired_t")).lower()
    id_col = str(spec.get("id_col", "_row_key"))

    pre_by_id: Dict[str, float] = {}
    post_by_id: Dict[str, float] = {}
    key_to_rowkeys: Dict[str, List[str]] = {}

    if spec.get("pre_col") and spec.get("post_col"):
        pre_c, post_c = str(spec["pre_col"]), str(spec["post_col"])
        for r in rows:
            sid = str(r.get(id_col, "")).strip()
            if not sid:
                continue
            rk = str(r["_row_key"])
            pv, qv = parse_number(r.get(pre_c)), parse_number(r.get(post_c))
            if pv is not None:
                pre_by_id[sid] = pv
                key_to_rowkeys.setdefault(sid, []).append(rk)
            if qv is not None:
                post_by_id[sid] = qv
                if rk not in key_to_rowkeys.get(sid, []):
                    key_to_rowkeys.setdefault(sid, []).append(rk)
    else:
        val_c = str(spec["value_col"])
        time_c = str(spec["time_col"])
        pre_lv, post_lv = str(spec["pre_level"]), str(spec["post_level"])
        for r in rows:
            sid = str(r.get(id_col, "")).strip()
            lv = str(r.get(time_c, "")).strip()
            v = parse_number(r.get(val_c))
            if not sid or v is None:
                continue
            rk = str(r["_row_key"])
            if lv == pre_lv:
                pre_by_id[sid] = v
                key_to_rowkeys.setdefault(sid, []).append(rk)
            elif lv == post_lv:
                post_by_id[sid] = v
                key_to_rowkeys.setdefault(sid, []).append(rk)

    paired_ids = sorted(set(pre_by_id.keys()) & set(post_by_id.keys()))
    unpaired_pre = sorted(set(pre_by_id.keys()) - set(post_by_id.keys()))
    unpaired_post = sorted(set(post_by_id.keys()) - set(pre_by_id.keys()))
    if len(paired_ids) < 2:
        raise ValueError(f"paired_compare_insufficient_pairs:{spec['id']}:n_pairs={len(paired_ids)}")

    pre_paired = [pre_by_id[sid] for sid in paired_ids]
    post_paired = [post_by_id[sid] for sid in paired_ids]
    diffs = [post_by_id[sid] - pre_by_id[sid] for sid in paired_ids]

    n_pairs = len(diffs)
    mean_diff = _mean(diffs)
    sd_diff = _sd(diffs)
    se_diff = sd_diff / math.sqrt(n_pairs)
    df = float(n_pairs - 1)
    half = _t_crit(df) * se_diff
    cohens_dz = mean_diff / sd_diff if sd_diff > 1e-15 else 0.0

    if method == "wilcoxon":
        nonzero = [d for d in diffs if abs(d) > 1e-15]
        if not nonzero:
            stat, pval = 0.0, 1.0
        elif sp_stats is not None:
            w_res = sp_stats.wilcoxon(post_paired, pre_paired, alternative="two-sided", zero_method="wilcox")
            stat, pval = float(w_res.statistic), float(w_res.pvalue)
        else:
            # Signed-rank normal approximation fallback
            ranked = sorted((abs(d), 1 if d > 0 else -1) for d in nonzero)
            w_pos = sum(i + 1 for i, (_, sgn) in enumerate(ranked) if sgn > 0)
            m_nz = len(nonzero)
            stat = min(w_pos, m_nz * (m_nz + 1) / 2.0 - w_pos)
            mu = m_nz * (m_nz + 1) / 4.0
            sig = math.sqrt(m_nz * (m_nz + 1) * (2 * m_nz + 1) / 24.0)
            z = (w_pos - mu) / max(sig, 1e-12)
            pval = float(2.0 * (1.0 - _norm_cdf(abs(z))))
    else:
        method = "paired_t"
        stat = mean_diff / se_diff if se_diff > 1e-15 else 0.0
        pval = _t_sf_two_sided(stat, df)

    pre_all = list(pre_by_id.values())
    post_all = list(post_by_id.values())
    marg_pre = _mean(pre_all)
    marg_post = _mean(post_all)

    included_row_keys: List[str] = []
    for sid in paired_ids:
        for rk in key_to_rowkeys.get(sid, [sid]):
            if rk not in included_row_keys:
                included_row_keys.append(rk)

    return {
        "analysis_id": spec["id"],
        "preset": "paired_compare",
        "method": method,
        "id_col": id_col,
        "n": n_pairs,
        "n_pairs": n_pairs,
        "paired_subject_ids": paired_ids,
        "included_keys": included_row_keys,
        "unpaired_pre_ids": unpaired_pre,
        "unpaired_post_ids": unpaired_post,
        "paired_pre_mean": round(_mean(pre_paired), 6),
        "paired_post_mean": round(_mean(post_paired), 6),
        "estimate": round(mean_diff, 6),
        "paired_mean_diff": round(mean_diff, 6),
        "paired_sd_diff": round(sd_diff, 6),
        "se": round(se_diff, 6),
        "df": df,
        "stat": round(stat, 6),
        "p_value": round(pval, 8),
        "ci_95": [round(mean_diff - half, 6), round(mean_diff + half, 6)],
        "effect_size_name": "cohens_dz",
        "effect_size": round(cohens_dz, 6),
        "marginal_pre_n": len(pre_all),
        "marginal_pre_mean": round(marg_pre, 6),
        "marginal_post_n": len(post_all),
        "marginal_post_mean": round(marg_post, 6),
        "marginal_mean_diff": round(marg_post - marg_pre, 6),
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
        for idx in range(i, j + 1):
            out[order[idx]] = avg
        i = j + 1
    return out


def run_correlation(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Dict[str, Any]:
    x_col, y_col = str(spec["x"]), str(spec["y"])
    method = str(spec.get("method", "pearson")).lower()
    xs: List[float] = []
    ys: List[float] = []
    included_keys: List[str] = []
    for r in rows:
        vx, vy = parse_number(r.get(x_col)), parse_number(r.get(y_col))
        if vx is not None and vy is not None:
            xs.append(vx)
            ys.append(vy)
            included_keys.append(str(r["_row_key"]))
    n = len(xs)
    if n < 3:
        raise ValueError(f"correlation_requires_n_ge_3:{spec['id']}")

    a = _ranks(xs) if method == "spearman" else xs
    b = _ranks(ys) if method == "spearman" else ys
    ma, mb = _mean(a), _mean(b)
    num = sum((u - ma) * (v - mb) for u, v in zip(a, b))
    den = math.sqrt(sum((u - ma) ** 2 for u in a) * sum((v - mb) ** 2 for v in b))
    r_val = max(-1.0, min(1.0, num / den)) if den > 1e-15 else 0.0
    if abs(r_val) >= 0.9999999:
        pval = 0.0
        ci_95 = [round(r_val, 6), round(r_val, 6)]
    else:
        t_stat = r_val * math.sqrt((n - 2) / max(1.0 - r_val * r_val, 1e-15))
        pval = _t_sf_two_sided(t_stat, float(n - 2))
        if n > 3:
            z = math.atanh(r_val)
            se_z = 1.0 / math.sqrt(n - 3)
            z_crit = 1.959963984540054
            ci_95 = [round(math.tanh(z - z_crit * se_z), 6), round(math.tanh(z + z_crit * se_z), 6)]
        else:
            ci_95 = None

    return {
        "analysis_id": spec["id"],
        "preset": "correlation",
        "method": "spearman" if method == "spearman" else "pearson",
        "x": x_col,
        "y": y_col,
        "n": n,
        "included_keys": included_keys,
        "estimate": round(r_val, 6),
        "r": round(r_val, 6),
        "p_value": round(pval, 8),
        "ci_95": ci_95,
    }


def _mat_invert_pure(mat: List[List[float]]) -> List[List[float]]:
    n = len(mat)
    aug = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            raise ValueError("singular_design_matrix")
        aug[col], aug[piv] = aug[piv], aug[col]
        scale = aug[col][col]
        aug[col] = [v / scale for v in aug[col]]
        for r in range(n):
            if r != col:
                f = aug[r][col]
                aug[r] = [aug[r][c] - f * aug[col][c] for c in range(2 * n)]
    return [row[n:] for row in aug]


def _fit_ols_core(X_rows: List[List[float]], y_vals: List[float], names: List[str]) -> Dict[str, Any]:
    n = len(y_vals)
    p = len(names)
    if n <= p + 1:
        raise ValueError(f"ols_insufficient_df:n={n},p={p}")
    df_resid = float(n - p)

    if np is not None:
        X = np.asarray(X_rows, dtype=float)
        y = np.asarray(y_vals, dtype=float)
        xtx_inv = np.linalg.inv(X.T @ X)
        beta = xtx_inv @ (X.T @ y)
        yhat = X @ beta
        resid = y - yhat
        sse = float(resid @ resid)
        sst = float(np.sum((y - np.mean(y)) ** 2))
        mse = sse / df_resid
        cov_ols = mse * xtx_inv
        hat_diag = np.einsum("ij,jk,ik->i", X, xtx_inv, X)
        hc3_weights = (resid ** 2) / np.maximum((1.0 - hat_diag) ** 2, 1e-12)
        meat = X.T @ (X * hc3_weights[:, None])
        cov_hc3 = xtx_inv @ meat @ xtx_inv
        beta_l = [float(b) for b in beta]
        yhat_l = [float(v) for v in yhat]
        resid_l = [float(v) for v in resid]
        se_ols = [float(math.sqrt(max(cov_ols[i, i], 0.0))) for i in range(p)]
        se_hc3 = [float(math.sqrt(max(cov_hc3[i, i], 0.0))) for i in range(p)]
        hat_l = [float(h) for h in hat_diag]
    else:
        xtx = [[sum(X_rows[k][i] * X_rows[k][j] for k in range(n)) for j in range(p)] for i in range(p)]
        xty = [sum(X_rows[k][i] * y_vals[k] for k in range(n)) for i in range(p)]
        xtx_inv = _mat_invert_pure(xtx)
        beta_l = [sum(xtx_inv[i][j] * xty[j] for j in range(p)) for i in range(p)]
        yhat_l = [sum(X_rows[k][j] * beta_l[j] for j in range(p)) for k in range(n)]
        resid_l = [y_vals[k] - yhat_l[k] for k in range(n)]
        sse = sum(e * e for e in resid_l)
        ym = _mean(y_vals)
        sst = sum((v - ym) ** 2 for v in y_vals)
        mse = sse / df_resid
        se_ols = [math.sqrt(max(mse * xtx_inv[i][i], 0.0)) for i in range(p)]
        hat_l = [sum(X_rows[k][i] * xtx_inv[i][j] * X_rows[k][j] for i in range(p) for j in range(p)) for k in range(n)]
        hc3_w = [(resid_l[k] ** 2) / max((1.0 - hat_l[k]) ** 2, 1e-12) for k in range(n)]
        meat = [[sum(X_rows[k][i] * hc3_w[k] * X_rows[k][j] for k in range(n)) for j in range(p)] for i in range(p)]
        tmp_m = [[sum(xtx_inv[i][m] * meat[m][j] for m in range(p)) for j in range(p)] for i in range(p)]
        cov_hc3 = [[sum(tmp_m[i][m] * xtx_inv[m][j] for m in range(p)) for j in range(p)] for i in range(p)]
        se_hc3 = [math.sqrt(max(cov_hc3[i][i], 0.0)) for i in range(p)]

    r2 = 1.0 - sse / sst if sst > 1e-15 else 0.0
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1) / df_resid
    df_model = float(p - 1)
    f_stat = ((sst - sse) / max(df_model, 1.0)) / max(mse, 1e-15) if p > 1 else 0.0
    f_p = _f_sf(f_stat, df_model, df_resid) if p > 1 else 1.0
    t_c = _t_crit(df_resid)

    coefs: Dict[str, Dict[str, Any]] = {}
    for i, nm in enumerate(names):
        b = beta_l[i]
        s_o, s_r = se_ols[i], se_hc3[i]
        t_o = b / s_o if s_o > 1e-15 else 0.0
        t_r = b / s_r if s_r > 1e-15 else 0.0
        coefs[nm] = {
            "coef": round(b, 6),
            "se": round(s_o, 6),
            "t": round(t_o, 6),
            "p_value": round(_t_sf_two_sided(t_o, df_resid), 8),
            "ci_95": [round(b - t_c * s_o, 6), round(b + t_c * s_o, 6)],
            "se_hc3": round(s_r, 6),
            "t_hc3": round(t_r, 6),
            "p_value_hc3": round(_t_sf_two_sided(t_r, df_resid), 8),
            "ci_95_hc3": [round(b - t_c * s_r, 6), round(b + t_c * s_r, 6)],
        }

    cooks_d = [
        ((resid_l[i] ** 2) / max(p * mse, 1e-15)) * (hat_l[i] / max((1.0 - hat_l[i]) ** 2, 1e-12))
        for i in range(n)
    ]
    return {
        "n": n,
        "df_resid": df_resid,
        "sse": sse,
        "r2": round(r2, 6),
        "adj_r2": round(adj_r2, 6),
        "f_stat": round(f_stat, 6),
        "f_p_value": round(f_p, 8),
        "coefficients": coefs,
        "yhat": yhat_l,
        "cooks_d": cooks_d,
    }


def run_ols(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Dict[str, Any]:
    y_col = str(spec["y"])
    x_cols = [str(c) for c in (spec["x"] if isinstance(spec["x"], list) else [spec["x"]])]
    X_rows: List[List[float]] = []
    y_vals: List[float] = []
    included_keys: List[str] = []
    for r in rows:
        yv = parse_number(r.get(y_col))
        xvs = [parse_number(r.get(c)) for c in x_cols]
        if yv is not None and all(v is not None for v in xvs):
            X_rows.append([1.0] + [float(v) for v in xvs])
            y_vals.append(yv)
            included_keys.append(str(r["_row_key"]))

    names = ["intercept"] + x_cols
    fit = _fit_ols_core(X_rows, y_vals, names)
    n = fit["n"]
    p = len(names)

    # Ramsey RESET-2 test (augment with yhat^2)
    reset2_f, reset2_p = 0.0, 1.0
    if n > p + 2:
        try:
            X_aug = [row + [yh * yh] for row, yh in zip(X_rows, fit["yhat"])]
            aug_fit = _fit_ols_core(X_aug, y_vals, names + ["yhat_sq"])
            sse_r, sse_u = fit["sse"], aug_fit["sse"]
            df_u = float(n - (p + 1))
            reset2_f = max(0.0, ((sse_r - sse_u) / 1.0) / max(sse_u / df_u, 1e-15))
            reset2_p = _f_sf(reset2_f, 1.0, df_u)
        except ValueError:
            pass

    # Cook's D > 4/n detection & automatic refit
    cook_thr = 4.0 / n
    infl_idx = [i for i, d in enumerate(fit["cooks_d"]) if d > cook_thr]
    infl_keys = [included_keys[i] for i in infl_idx]
    cooks_refit = None
    if infl_idx and (n - len(infl_idx)) > p + 1:
        keep_X = [X_rows[i] for i in range(n) if i not in infl_idx]
        keep_y = [y_vals[i] for i in range(n) if i not in infl_idx]
        try:
            rf = _fit_ols_core(keep_X, keep_y, names)
            cooks_refit = {
                "n": rf["n"],
                "excluded_keys": infl_keys,
                "r2": rf["r2"],
                "coefficients": rf["coefficients"],
            }
        except ValueError:
            cooks_refit = None

    primary_x = x_cols[0]
    px_info = fit["coefficients"][primary_x]
    return {
        "analysis_id": spec["id"],
        "preset": "ols",
        "y": y_col,
        "x": x_cols,
        "n": n,
        "included_keys": included_keys,
        "r2": fit["r2"],
        "adj_r2": fit["adj_r2"],
        "f_stat": fit["f_stat"],
        "f_p_value": fit["f_p_value"],
        "estimate": px_info["coef"],
        "p_value": px_info["p_value"],
        "ci_95": px_info["ci_95"],
        "p_value_hc3": px_info["p_value_hc3"],
        "ci_95_hc3": px_info["ci_95_hc3"],
        "coefficients": fit["coefficients"],
        "cooks_d_threshold": round(cook_thr, 6),
        "influential_keys": infl_keys,
        "cooks_d_refit": cooks_refit,
        "ramsey_reset2": {
            "f_stat": round(reset2_f, 6),
            "p_value": round(reset2_p, 8),
            "specification_ok": reset2_p >= 0.05,
        },
    }


def _fisher_2x2_exact_p(a: int, b: int, c: int, d: int) -> float:
    if sp_stats is not None:
        return float(sp_stats.fisher_exact([[a, b], [c, d]], alternative="two-sided")[1])
    # Pure-Python hypergeometric exact two-sided test
    r1, r2 = a + b, c + d
    c1, n = a + c, a + b + c + d

    def _prob(x: int) -> float:
        return (math.comb(r1, x) * math.comb(r2, c1 - x)) / math.comb(n, c1)

    p_obs = _prob(a)
    lo = max(0, c1 - r2)
    hi = min(r1, c1)
    return min(1.0, sum(_prob(x) for x in range(lo, hi + 1) if _prob(x) <= p_obs + 1e-12))


def run_categorical(rows: Sequence[Dict[str, Any]], spec: Dict[str, Any]) -> Dict[str, Any]:
    row_col, col_col = str(spec["row_col"]), str(spec["col_col"])
    method = str(spec.get("method", "fisher")).lower()
    counts: Dict[Tuple[str, str], int] = {}
    r_levels_set, c_levels_set = set(), set()
    included_keys: List[str] = []
    for r in rows:
        rv, cv = r.get(row_col), r.get(col_col)
        if is_missing_value(rv) or is_missing_value(cv):
            continue
        rs, cs = str(rv), str(cv)
        r_levels_set.add(rs)
        c_levels_set.add(cs)
        counts[(rs, cs)] = counts.get((rs, cs), 0) + 1
        included_keys.append(str(r["_row_key"]))

    r_levels = [str(x) for x in spec["row_levels"]] if spec.get("row_levels") else sorted(r_levels_set)
    c_levels = [str(x) for x in spec["col_levels"]] if spec.get("col_levels") else sorted(c_levels_set)
    table = [[counts.get((rl, cl), 0) for cl in c_levels] for rl in r_levels]
    n = sum(sum(row) for row in table)
    row_sums = [sum(row) for row in table]
    col_sums = [sum(table[i][j] for i in range(len(r_levels))) for j in range(len(c_levels))]

    # Sparse-table safe stop-estimation check
    if n < 4 or len(r_levels) < 2 or len(c_levels) < 2 or any(s == 0 for s in row_sums) or any(s == 0 for s in col_sums):
        return {
            "analysis_id": spec["id"],
            "preset": "categorical",
            "method": method,
            "row_col": row_col,
            "col_col": col_col,
            "row_levels": r_levels,
            "col_levels": c_levels,
            "table": table,
            "n": n,
            "included_keys": included_keys,
            "estimation_stopped": True,
            "estimation_stopped_reason": "degenerate_or_zero_marginal_table",
            "p_value": None,
            "odds_ratio": None,
            "risk_difference": None,
        }

    is_2x2 = len(r_levels) == 2 and len(c_levels) == 2
    expected = [[row_sums[i] * col_sums[j] / n for j in range(len(c_levels))] for i in range(len(r_levels))]
    min_exp = min(e for row in expected for e in row)
    chi2_stat = sum(((table[i][j] - expected[i][j]) ** 2) / expected[i][j] for i in range(len(r_levels)) for j in range(len(c_levels)))
    df = (len(r_levels) - 1) * (len(c_levels) - 1)
    cramers_v = math.sqrt(chi2_stat / (n * max(min(len(r_levels) - 1, len(c_levels) - 1), 1)))

    stopped = False
    stop_reason = None
    if method == "chi_square" and min_exp < 1.0:
        stopped = True
        stop_reason = f"sparse_expected_count_lt_1:min_expected={min_exp:.3f}"
        pval = _fisher_2x2_exact_p(table[0][0], table[0][1], table[1][0], table[1][1]) if is_2x2 else None
    elif method == "fisher" and is_2x2:
        pval = _fisher_2x2_exact_p(table[0][0], table[0][1], table[1][0], table[1][1])
    else:
        pval = _chi2_sf(chi2_stat, df)

    or_val, or_ci, rd_val, rd_ci = None, None, None, None
    if is_2x2:
        a, b, c, d = table[0][0], table[0][1], table[1][0], table[1][1]
        p1, p2 = a / (a + b), c / (c + d)
        rd_val = round(p1 - p2, 6)
        se_rd = math.sqrt(p1 * (1.0 - p1) / (a + b) + p2 * (1.0 - p2) / (c + d))
        rd_ci = [round(rd_val - 1.959964 * se_rd, 6), round(rd_val + 1.959964 * se_rd, 6)]
        if min(a, b, c, d) == 0:
            stopped = True
            stop_reason = stop_reason or "zero_cell_in_2x2_odds_ratio_stopped"
        else:
            or_raw = (a * d) / (b * c)
            se_log_or = math.sqrt(1.0 / a + 1.0 / b + 1.0 / c + 1.0 / d)
            or_val = round(or_raw, 6)
            or_ci = [
                round(math.exp(math.log(or_raw) - 1.959964 * se_log_or), 6),
                round(math.exp(math.log(or_raw) + 1.959964 * se_log_or), 6),
            ]

    return {
        "analysis_id": spec["id"],
        "preset": "categorical",
        "method": method,
        "row_col": row_col,
        "col_col": col_col,
        "row_levels": r_levels,
        "col_levels": c_levels,
        "table": table,
        "n": n,
        "included_keys": included_keys,
        "chi2_stat": round(chi2_stat, 6),
        "df": df,
        "cramers_v": round(cramers_v, 6),
        "min_expected": round(min_exp, 4),
        "p_value": round(pval, 8) if pval is not None else None,
        "odds_ratio": or_val,
        "or_ci_95": or_ci,
        "risk_difference": rd_val,
        "rd_ci_95": rd_ci,
        "estimate": rd_val,
        "ci_95": rd_ci,
        "estimation_stopped": stopped,
        "estimation_stopped_reason": stop_reason,
    }


def run_all_analyses(rows: Sequence[Dict[str, Any]], analyses_specs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Run primary (retaining extremes) and 1.5xIQR sensitivity dual-track analyses with member keys."""
    runners = {
        "describe": run_describe,
        "group_compare": run_group_compare,
        "paired_compare": run_paired_compare,
        "correlation": run_correlation,
        "ols": run_ols,
        "categorical": run_categorical,
    }
    primary_results: List[Dict[str, Any]] = []
    sensitivity_results: List[Dict[str, Any]] = []
    member_map: Dict[str, List[str]] = {}

    for spec in analyses_specs:
        preset = str(spec["preset"]).lower()
        if preset not in runners:
            raise ValueError(f"unsupported_analysis_preset:{preset}")
        prim = runners[preset](rows, spec)
        primary_results.append(prim)
        member_map[str(spec["id"])] = list(prim.get("included_keys", []))

        # Dual-track 1.5xIQR sensitivity on continuous outcome columns
        iqr_cols: List[str] = []
        for k in ("column", "value_col", "pre_col", "post_col", "y"):
            if spec.get(k):
                iqr_cols.append(str(spec[k]))
        if preset == "correlation" and spec.get("x"):
            iqr_cols.append(str(spec["x"]))

        if iqr_cols:
            sens_rows, removed = iqr_fence_filter(rows, iqr_cols, k=1.5)
            try:
                sens = runners[preset](sens_rows, spec)
                sens["iqr_removed_keys"] = removed
                sens["iqr_removed_n"] = len(removed)
                p1, p2 = prim.get("p_value"), sens.get("p_value")
                sens["conclusion_stable"] = (
                    (p1 is not None and p2 is not None and (p1 < 0.05) == (p2 < 0.05))
                    if (p1 is not None and p2 is not None)
                    else True
                )
            except ValueError as exc:
                sens = {
                    "analysis_id": spec["id"],
                    "preset": preset,
                    "iqr_removed_keys": removed,
                    "iqr_removed_n": len(removed),
                    "skipped_reason": str(exc),
                    "conclusion_stable": False,
                }
            sensitivity_results.append(sens)

    return {
        "primary": primary_results,
        "sensitivity_iqr": sensitivity_results,
        "member_keys": member_map,
    }
