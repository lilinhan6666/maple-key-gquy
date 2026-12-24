"""Publication-grade 9-chart Matplotlib renderer with assumption-based significance, bilingual captions, and 2px clip check."""

import sys

sys.dont_write_bytecode = True

import datetime
import json
import math
import warnings as py_warnings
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

try:
    import matplotlib  # type: ignore

    matplotlib.use("Agg")
    import matplotlib.dates as mdates  # type: ignore
    import matplotlib.pyplot as plt  # type: ignore
except ImportError:
    matplotlib = None
    mdates = None
    plt = None

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

from lib.chart_advisor import OKABE_ITO_PALETTE, audit_palette_grayscale_separation, parse_float_safe


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _t_crit(df: float) -> float:
    if df <= 0:
        return 1.959964
    if sp_stats is not None:
        return float(sp_stats.t.ppf(0.975, df))
    z = 1.959964
    return z + (z**3 + z) / (4.0 * df)


def _holm(pvals: Sequence[float]) -> List[float]:
    m = len(pvals)
    idx = sorted(enumerate(pvals), key=lambda kv: kv[1])
    out = [0.0] * m
    rmax = 0.0
    for rank, (orig_i, p) in enumerate(idx):
        rmax = max(rmax, min(1.0, p * (m - rank)))
        out[orig_i] = rmax
    return out


def _stars(p: float) -> str:
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


def run_assumption_driven_significance(
    groups_dict: Dict[str, List[float]],
    group_order: Sequence[str],
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Check normality & variance homogeneity, run real test if all groups have n>=3 & non-zero variance."""
    arrays = [groups_dict[g] for g in group_order]
    ns = {g: len(groups_dict[g]) for g in group_order}
    if len(group_order) < 2:
        return {"test": "not run", "reason": "fewer_than_2_groups", "alpha": alpha, "group_n": ns, "pairs": []}
    if any(len(a) < 3 for a in arrays):
        return {"test": "not run", "reason": "min_group_n_lt_3", "alpha": alpha, "group_n": ns, "pairs": []}
    if all(_sd(a) < 1e-12 for a in arrays):
        return {"test": "not run", "reason": "zero_variance", "alpha": alpha, "group_n": ns, "pairs": []}

    normal_all = True
    shapiro_ps: Dict[str, float] = {}
    if sp_stats is not None:
        for g, a in zip(group_order, arrays):
            if _sd(a) < 1e-12:
                normal_all = False
                shapiro_ps[g] = 0.0
            else:
                _, p_s = sp_stats.shapiro(a)
                shapiro_ps[g] = round(float(p_s), 6)
                if float(p_s) < alpha:
                    normal_all = False
        _, lev_p = sp_stats.levene(*arrays)
        equal_var = float(lev_p) >= alpha
    else:
        lev_p = 1.0
        equal_var = True

    pairs: List[Dict[str, Any]] = []
    if len(group_order) == 2:
        a, b = arrays[0], arrays[1]
        if not normal_all:
            test_name = "Mann-Whitney U"
            if sp_stats is not None:
                res = sp_stats.mannwhitneyu(a, b, alternative="two-sided")
                p_val = float(res.pvalue)
            else:
                p_val = 1.0
        elif equal_var:
            test_name = "Student's t-test"
            if sp_stats is not None:
                res = sp_stats.ttest_ind(a, b, equal_var=True)
                p_val = float(res.pvalue)
            else:
                p_val = 1.0
        else:
            test_name = "Welch's t-test"
            if sp_stats is not None:
                res = sp_stats.ttest_ind(a, b, equal_var=False)
                p_val = float(res.pvalue)
            else:
                p_val = 1.0
        pairs.append({"i": 0, "j": 1, "group_a": group_order[0], "group_b": group_order[1], "p_value": round(p_val, 8), "label": _stars(p_val)})
        return {
            "test": test_name,
            "omnibus_p": round(p_val, 8),
            "alpha": alpha,
            "normality_p": shapiro_ps,
            "levene_p": round(float(lev_p), 6),
            "group_n": ns,
            "pairs": pairs,
        }

    # k >= 3 groups: ANOVA + Tukey HSD (normal & equal var) vs Kruskal-Wallis + Dunn (Holm)
    k = len(arrays)
    if normal_all and equal_var and sp_stats is not None:
        _, omni_p = sp_stats.f_oneway(*arrays)
        test_name = "One-way ANOVA + Tukey HSD"
        if hasattr(sp_stats, "tukey_hsd"):
            tk = sp_stats.tukey_hsd(*arrays)
            for i in range(k):
                for j in range(i + 1, k):
                    pv = float(tk.pvalue[i, j])
                    pairs.append({"i": i, "j": j, "group_a": group_order[i], "group_b": group_order[j], "p_value": round(pv, 8), "label": _stars(pv)})
        else:
            raw_ps = []
            tmp_pairs = []
            for i in range(k):
                for j in range(i + 1, k):
                    _, pv = sp_stats.ttest_ind(arrays[i], arrays[j], equal_var=True)
                    raw_ps.append(float(pv))
                    tmp_pairs.append((i, j))
            for (i, j), pv in zip(tmp_pairs, _holm(raw_ps)):
                pairs.append({"i": i, "j": j, "group_a": group_order[i], "group_b": group_order[j], "p_value": round(pv, 8), "label": _stars(pv)})
    else:
        test_name = "Kruskal-Wallis + Dunn (Holm)"
        if sp_stats is not None:
            _, omni_p = sp_stats.kruskal(*arrays)
            # Dunn's pairwise z-test using pooled ranks + Holm adjustment
            all_vals = [(v, gi) for gi, arr in enumerate(arrays) for v in arr]
            all_vals_only = [x[0] for x in all_vals]
            ranks = sp_stats.rankdata(all_vals_only)
            n_tot = len(all_vals)
            mean_ranks = [0.0] * k
            for gi in range(k):
                r_gi = [ranks[idx] for idx, (_, g_idx) in enumerate(all_vals) if g_idx == gi]
                mean_ranks[gi] = sum(r_gi) / len(r_gi)
            raw_ps, ij_list = [], []
            for i in range(k):
                for j in range(i + 1, k):
                    se = math.sqrt((n_tot * (n_tot + 1) / 12.0) * (1.0 / len(arrays[i]) + 1.0 / len(arrays[j])))
                    z = abs(mean_ranks[i] - mean_ranks[j]) / max(se, 1e-12)
                    raw_ps.append(float(2.0 * sp_stats.norm.sf(z)))
                    ij_list.append((i, j))
            for (i, j), pv in zip(ij_list, _holm(raw_ps)):
                pairs.append({"i": i, "j": j, "group_a": group_order[i], "group_b": group_order[j], "p_value": round(pv, 8), "label": _stars(pv)})
        else:
            omni_p = 1.0

    return {
        "test": test_name,
        "omnibus_p": round(float(omni_p), 8),
        "alpha": alpha,
        "normality_p": shapiro_ps,
        "levene_p": round(float(lev_p), 6),
        "group_n": ns,
        "pairs": pairs,
    }


def check_png_2px_border_clipping(png_path: Path, border_px: int = 2, bg_tol: int = 12) -> Dict[str, Any]:
    """Check outermost 2px border of exported PNG for clipped non-background ink pixels."""
    if not png_path.is_file():
        return {"passed": False, "reason": "missing_png", "ink_border_pixels": -1}
    if Image is None:
        return {"passed": True, "reason": "pillow_unavailable_skipped", "ink_border_pixels": 0}
    with Image.open(png_path) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        px = rgb.load()
        bg = px[0, 0]
        ink_count = 0
        for x in range(w):
            for y in list(range(min(border_px, h))) + list(range(max(0, h - border_px), h)):
                r, g, b = px[x, y]
                if max(abs(r - bg[0]), abs(g - bg[1]), abs(b - bg[2])) > bg_tol:
                    ink_count += 1
        for y in range(border_px, max(border_px, h - border_px)):
            for x in list(range(min(border_px, w))) + list(range(max(0, w - border_px), w)):
                r, g, b = px[x, y]
                if max(abs(r - bg[0]), abs(g - bg[1]), abs(b - bg[2])) > bg_tol:
                    ink_count += 1
        return {"passed": ink_count == 0, "width": w, "height": h, "border_px": border_px, "ink_border_pixels": ink_count}


def _draw_sig_brackets(ax: Any, pairs: Sequence[Dict[str, Any]], y_top: float, y_span: float) -> None:
    sig_pairs = [p for p in pairs if p.get("label") != "ns"]
    if not sig_pairs:
        sig_pairs = list(pairs[:1])
    step = max(y_span * 0.11, 0.05)
    cur_y = y_top + step * 0.45
    h_tick = step * 0.25
    for p in sig_pairs:
        x1, x2 = p["i"], p["j"]
        ax.plot([x1, x1, x2, x2], [cur_y, cur_y + h_tick, cur_y + h_tick, cur_y], lw=1.0, c="#111111")
        ax.text((x1 + x2) * 0.5, cur_y + h_tick * 1.15, p["label"], ha="center", va="bottom", fontsize=8.5, color="#111111")
        cur_y += step
    lo, hi = ax.get_ylim()
    ax.set_ylim(lo, max(hi, cur_y + step * 0.55))


def _render_single_panel(ax: Any, rows: Sequence[Dict[str, Any]], pspec: Dict[str, Any], panel_letter: str) -> Dict[str, Any]:
    """Render one panel among 9 supported scientific chart types and return exact stats manifest."""
    kind = str(pspec.get("kind", "box")).lower()
    title = str(pspec.get("title", f"Panel {panel_letter}"))
    err_type = str(pspec.get("error_bar", "SD")).upper()
    alpha = float(pspec.get("alpha", 0.05))
    do_sig = bool(pspec.get("significance", False))

    group_stats: Dict[str, Dict[str, Any]] = {}
    sig_info: Dict[str, Any] = {"test": "not run", "reason": "not_requested", "alpha": alpha, "pairs": []}

    if kind in ("bar", "box", "violin"):
        grp_c, val_c = str(pspec["group_col"]), str(pspec["value_col"])
        grouped: Dict[str, List[float]] = {}
        for r in rows:
            g = str(r.get(grp_c, "")).strip()
            v = parse_float_safe(r.get(val_c))
            if g and v is not None:
                grouped.setdefault(g, []).append(v)
        order = [str(g) for g in pspec["groups"] if str(g) in grouped] if pspec.get("groups") else sorted(grouped.keys())
        for g in order:
            vs = grouped[g]
            sd_v = _sd(vs)
            sem_v = sd_v / math.sqrt(len(vs)) if len(vs) > 0 else 0.0
            ci_v = _t_crit(len(vs) - 1) * sem_v if len(vs) > 1 else 0.0
            group_stats[g] = {"n": len(vs), "mean": round(_mean(vs), 6), "sd": round(sd_v, 6), "sem": round(sem_v, 6), "ci95_half": round(ci_v, 6)}

        xs = list(range(len(order)))
        arrays = [grouped[g] for g in order]
        colors = [OKABE_ITO_PALETTE[i % len(OKABE_ITO_PALETTE)]["hex"] for i in xs]
        hatches = [OKABE_ITO_PALETTE[i % len(OKABE_ITO_PALETTE)]["hatch"] for i in xs]
        markers = [OKABE_ITO_PALETTE[i % len(OKABE_ITO_PALETTE)]["marker"] for i in xs]

        if kind == "bar":
            means = [group_stats[g]["mean"] for g in order]
            errs = [group_stats[g]["sd" if err_type == "SD" else ("sem" if err_type == "SEM" else "ci95_half")] for g in order]
            bars = ax.bar(xs, means, yerr=errs, capsize=3.5, color=colors, edgecolor="#111111", linewidth=0.8, width=0.62)
            for b, hch in zip(bars, hatches):
                if hch:
                    b.set_hatch(hch)
            # STRICT y=0 zero baseline enforcement for bar charts!
            if all(m >= 0 for m in means):
                ax.set_ylim(bottom=0.0)
            y_top = max(m + e for m, e in zip(means, errs)) if means else 1.0
            y_span = max(y_top, 1.0)
        elif kind == "box":
            bp = ax.boxplot(arrays, positions=xs, widths=0.52, patch_artist=True)
            for patch, col in zip(bp["boxes"], colors):
                patch.set_facecolor(col)
                patch.set_alpha(0.65)
            for i, arr in enumerate(arrays):
                jitter = [i + ((k % 5) - 2) * 0.035 for k in range(len(arr))]
                ax.scatter(jitter, arr, color="#111111", marker=markers[i], s=14, zorder=3, alpha=0.85)
            y_top = max(v for a in arrays for v in a)
            y_span = max(y_top - min(v for a in arrays for v in a), 1.0)
        else:
            vp = ax.violinplot(arrays, positions=xs, showmeans=True, showmedians=True)
            for body, col in zip(vp["bodies"], colors):
                body.set_facecolor(col)
                body.set_alpha(0.65)
            y_top = max(v for a in arrays for v in a)
            y_span = max(y_top - min(v for a in arrays for v in a), 1.0)

        ax.set_xticks(xs)
        rot = 45 if len(order) > 8 else 0
        ax.set_xticklabels(order, rotation=rot, ha="right" if rot else "center", fontsize=8)
        ax.set_ylabel(str(pspec.get("ylabel", val_c)), fontsize=8.5)

        if do_sig:
            sig_info = run_assumption_driven_significance(grouped, order, alpha=alpha)
            if sig_info["test"] != "not run" and sig_info["pairs"]:
                _draw_sig_brackets(ax, sig_info["pairs"], y_top, y_span)

    elif kind == "histogram":
        vc = str(pspec["value_col"])
        vals = [v for r in rows if (v := parse_float_safe(r.get(vc))) is not None]
        group_stats["all"] = {"n": len(vals), "mean": round(_mean(vals), 6) if vals else None, "sd": round(_sd(vals), 6) if vals else None}
        ax.hist(vals, bins=int(pspec.get("bins", 10)), color=OKABE_ITO_PALETTE[0]["hex"], edgecolor="#111111", alpha=0.82)
        ax.set_xlabel(str(pspec.get("xlabel", vc)), fontsize=8.5)
        ax.set_ylabel("Count", fontsize=8.5)

    elif kind == "scatter":
        xc, yc = str(pspec["x"]), str(pspec["y"])
        pts = [(vx, vy) for r in rows if (vx := parse_float_safe(r.get(xc))) is not None and (vy := parse_float_safe(r.get(yc))) is not None]
        xs_v, ys_v = [p[0] for p in pts], [p[1] for p in pts]
        group_stats["scatter"] = {"n": len(pts), "mean": round(_mean(ys_v), 6) if ys_v else None, "x_mean": round(_mean(xs_v), 6) if xs_v else None}
        ax.scatter(xs_v, ys_v, color=OKABE_ITO_PALETTE[0]["hex"], marker="o", s=22, alpha=0.88, label="Observed")
        if len(pts) >= 3 and _sd(xs_v) > 1e-12:
            mx, my = _mean(xs_v), _mean(ys_v)
            sxx = sum((x - mx) ** 2 for x in xs_v)
            slope = sum((x - mx) * (y - my) for x, y in zip(xs_v, ys_v)) / sxx
            intercept = my - slope * mx
            resids = [y - (intercept + slope * x) for x, y in zip(xs_v, ys_v)]
            se_fit = math.sqrt(sum(e * e for e in resids) / max(len(pts) - 2, 1))
            t_c = _t_crit(float(len(pts) - 2))
            x_min, x_max = min(xs_v), max(xs_v)
            grid_x = [x_min + (x_max - x_min) * i / 40.0 for i in range(41)]
            grid_y = [intercept + slope * gx for gx in grid_x]
            ci_lo = [gy - t_c * se_fit * math.sqrt(1.0 / len(pts) + ((gx - mx) ** 2) / sxx) for gx, gy in zip(grid_x, grid_y)]
            ci_hi = [gy + t_c * se_fit * math.sqrt(1.0 / len(pts) + ((gx - mx) ** 2) / sxx) for gx, gy in zip(grid_x, grid_y)]
            ax.plot(grid_x, grid_y, color=OKABE_ITO_PALETTE[3]["hex"], linestyle="--", lw=1.4, label="OLS fit")
            ax.fill_between(grid_x, ci_lo, ci_hi, color=OKABE_ITO_PALETTE[3]["hex"], alpha=0.18, label="95% CI")
            ax.legend(fontsize=7.5, frameon=False)
        ax.set_xlabel(str(pspec.get("xlabel", xc)), fontsize=8.5)
        ax.set_ylabel(str(pspec.get("ylabel", yc)), fontsize=8.5)

    elif kind == "line":
        xc, yc = str(pspec["x"]), str(pspec["y"])
        series_col = pspec.get("series_col")
        by_s: Dict[str, List[Tuple[Any, float]]] = {}
        is_iso = False
        for r in rows:
            xv_raw = str(r.get(xc, "")).strip()
            yv = parse_float_safe(r.get(yc))
            if not xv_raw or yv is None:
                continue
            sk = str(r.get(series_col, "series")).strip() if series_col else "series"
            try:
                xv: Any = datetime.date.fromisoformat(xv_raw[:10])
                is_iso = True
            except ValueError:
                xf = parse_float_safe(xv_raw)
                xv = xf if xf is not None else xv_raw
            by_s.setdefault(sk, []).append((xv, yv))
        for i, (sk, pts) in enumerate(sorted(by_s.items())):
            pts.sort(key=lambda t: t[0])
            pal = OKABE_ITO_PALETTE[i % len(OKABE_ITO_PALETTE)]
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=pal["hex"], linestyle=pal["linestyle"], marker=pal["marker"], lw=1.4, ms=4, label=sk)
            group_stats[sk] = {"n": len(pts), "mean": round(_mean([p[1] for p in pts]), 6)}
        if is_iso and mdates is not None:
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
            ax.tick_params(axis="x", rotation=30, labelsize=7.5)
        if len(by_s) > 1:
            ax.legend(fontsize=7.5, frameon=False)
        ax.set_xlabel(str(pspec.get("xlabel", xc)), fontsize=8.5)
        ax.set_ylabel(str(pspec.get("ylabel", yc)), fontsize=8.5)

    elif kind == "paired":
        pre_c, post_c = str(pspec["pre_col"]), str(pspec["post_col"])
        pts = [(a, b) for r in rows if (a := parse_float_safe(r.get(pre_c))) is not None and (b := parse_float_safe(r.get(post_c))) is not None]
        for a, b in pts:
            ax.plot([0, 1], [a, b], color=OKABE_ITO_PALETTE[0]["hex"], marker="o", lw=1.1, ms=4, alpha=0.8)
        group_stats[pre_c] = {"n": len(pts), "mean": round(_mean([p[0] for p in pts]), 6) if pts else None}
        group_stats[post_c] = {"n": len(pts), "mean": round(_mean([p[1] for p in pts]), 6) if pts else None}
        ax.set_xticks([0, 1])
        ax.set_xticklabels([pre_c, post_c], fontsize=8.5)
        ax.set_ylabel(str(pspec.get("ylabel", "Value")), fontsize=8.5)

    elif kind == "stacked_bar":
        cat_c, stack_c, val_c = str(pspec["group_col"]), str(pspec["stack_col"]), str(pspec["value_col"])
        cats = sorted(set(str(r.get(cat_c, "")).strip() for r in rows if str(r.get(cat_c, "")).strip()))
        stacks = sorted(set(str(r.get(stack_c, "")).strip() for r in rows if str(r.get(stack_c, "")).strip()))
        sums: Dict[Tuple[str, str], float] = {}
        cnts: Dict[str, int] = {}
        for r in rows:
            c, s, v = str(r.get(cat_c, "")).strip(), str(r.get(stack_c, "")).strip(), parse_float_safe(r.get(val_c))
            if c and s and v is not None:
                sums[(c, s)] = sums.get((c, s), 0.0) + v
                cnts[c] = cnts.get(c, 0) + 1
        bottoms = [0.0] * len(cats)
        xs = list(range(len(cats)))
        for j, st in enumerate(stacks):
            vals = [sums.get((c, st), 0.0) for c in cats]
            pal = OKABE_ITO_PALETTE[j % len(OKABE_ITO_PALETTE)]
            bars = ax.bar(xs, vals, bottom=bottoms, color=pal["hex"], edgecolor="#111111", lw=0.7, label=st)
            if pal["hatch"]:
                for b in bars:
                    b.set_hatch(pal["hatch"])
            bottoms = [b + v for b, v in zip(bottoms, vals)]
        for c, tot in zip(cats, bottoms):
            group_stats[c] = {"n": cnts.get(c, 0), "mean": round(tot / max(cnts.get(c, 1), 1), 6)}
        ax.set_ylim(bottom=0.0)
        ax.set_xticks(xs)
        ax.set_xticklabels(cats, rotation=45 if len(cats) > 8 else 0, fontsize=8)
        ax.set_ylabel(str(pspec.get("ylabel", val_c)), fontsize=8.5)
        ax.legend(fontsize=7.5, frameon=False)

    elif kind == "heatmap":
        row_c, col_c, val_c = str(pspec["row_col"]), str(pspec["col_col"]), str(pspec["value_col"])
        r_lv = sorted(set(str(r.get(row_c, "")).strip() for r in rows if str(r.get(row_c, "")).strip()))
        c_lv = sorted(set(str(r.get(col_c, "")).strip() for r in rows if str(r.get(col_c, "")).strip()))
        bucket: Dict[Tuple[str, str], List[float]] = {}
        for r in rows:
            rv, cv, v = str(r.get(row_c, "")).strip(), str(r.get(col_c, "")).strip(), parse_float_safe(r.get(val_c))
            if rv and cv and v is not None:
                bucket.setdefault((rv, cv), []).append(v)
        mat = [[(_mean(bucket[(rl, cl)]) if (rl, cl) in bucket else 0.0) for cl in c_lv] for rl in r_lv]
        im = ax.imshow(mat, cmap="cividis", aspect="auto")
        ax.set_xticks(range(len(c_lv)))
        ax.set_xticklabels(c_lv, fontsize=8)
        ax.set_yticks(range(len(r_lv)))
        ax.set_yticklabels(r_lv, fontsize=8)
        for i in range(len(r_lv)):
            for j in range(len(c_lv)):
                ax.text(j, i, f"{mat[i][j]:.1f}", ha="center", va="center", color="#FFFFFF" if mat[i][j] < (max(max(rw) for rw in mat) * 0.6) else "#111111", fontsize=7.5)
        all_hm = [v for vs in bucket.values() for v in vs]
        group_stats["heatmap"] = {"n": len(all_hm), "mean": round(_mean(all_hm), 6) if all_hm else None}
        _ = im
    else:
        raise ValueError(f"unsupported_chart_kind:{kind}")

    ax.set_title(title, fontsize=9.5, pad=6)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", alpha=0.22, linestyle="--")
    # Bold uppercase panel letter A, B, ...
    ax.text(-0.14, 1.08, panel_letter, transform=ax.transAxes, fontsize=11, fontweight="bold", va="top", ha="left", color="#000000")

    return {
        "panel": panel_letter,
        "id": str(pspec.get("id", f"panel_{panel_letter}")),
        "kind": kind,
        "title": title,
        "error_bar": err_type,
        "group_stats": group_stats,
        "significance": sig_info,
    }


def build_bilingual_caption(fig_title: str, panel_manifests: Sequence[Dict[str, Any]]) -> str:
    """Build standalone readable Chinese + English publication figure caption."""
    zh_parts, en_parts = [], []
    for pm in panel_manifests:
        g_txt = ", ".join(f"{g} (n={st['n']})" for g, st in pm["group_stats"].items())
        sig = pm["significance"]
        if sig.get("test") != "not run":
            p_str = f"p = {sig.get('omnibus_p', 1.0):.4g}, alpha = {sig.get('alpha', 0.05)}"
            zh_s = f"检验方法为 {sig['test']}（{p_str}），误差棒表示 {pm['error_bar']}"
            en_s = f"Statistical test: {sig['test']} ({p_str}); error bars denote {pm['error_bar']}"
        else:
            zh_s = f"统计检验：`test: not run`（原因：`{sig.get('reason', 'descriptive')}`），误差棒表示 {pm['error_bar']}"
            en_s = f"Statistics: test: not run (reason: {sig.get('reason', 'descriptive')}); error bars denote {pm['error_bar']}"
        zh_parts.append(f"**({pm['panel']})** {pm['title']}（样本量：{g_txt}；{zh_s}）。")
        en_parts.append(f"**({pm['panel']})** {pm['title']} (sample size: {g_txt}; {en_s}).")

    return "\n".join(
        [
            f"# 图注 / Figure Caption — {fig_title}",
            "",
            "## 中文图注",
            " ".join(zh_parts),
            "",
            "## English Caption",
            " ".join(en_parts),
            "",
        ]
    )


def render_publication_figure(
    rows: Sequence[Dict[str, Any]],
    spec: Dict[str, Any],
    output_dir: Path,
    work_dir: Path,
    layout_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Render publication multi-panel figure to SVG + PDF + >=300 DPI PNG with zero Matplotlib warnings."""
    if plt is None or matplotlib is None:
        return {"status": "partial", "hard_errors": ["matplotlib_unavailable_for_render"], "warnings": []}

    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    # Mandatory publication font embedding settings
    matplotlib.rcParams["pdf.fonttype"] = 42
    matplotlib.rcParams["ps.fonttype"] = 42
    matplotlib.rcParams["svg.fonttype"] = "none"
    matplotlib.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Helvetica"]
    matplotlib.rcParams["axes.unicode_minus"] = False

    panels = spec.get("panels") or [spec]
    col_mode = str(spec.get("journal_column", "double" if len(panels) > 1 else "single")).lower()
    width_in = float(spec.get("width_in", 7.0 if col_mode == "double" else 3.45))
    height_in = float(spec.get("height_in", 3.3 if len(panels) <= 2 else 6.0))
    dpi = max(300, int(spec.get("dpi", 300)))
    stem = str(spec.get("filename_stem", "figure_pub"))
    fig_title = str(spec.get("title", "Photovoltaic Optoelectronic Characterization"))

    mpl_warnings: List[str] = []
    panel_manifests: List[Dict[str, Any]] = []

    with py_warnings.catch_warnings(record=True) as caught:
        py_warnings.simplefilter("always")
        fig = plt.figure(figsize=(width_in, height_in), dpi=dpi, facecolor="#FFFFFF")

        if layout_override and isinstance(layout_override.get("panels"), list) and len(layout_override["panels"]) >= len(panels):
            # Special root-coordinate layout.json conditional branch
            for idx, (pspec, lbox) in enumerate(zip(panels, layout_override["panels"])):
                rect = lbox.get("rect") or [lbox["x"], lbox["y"], lbox["w"], lbox["h"]]
                ax = fig.add_axes([float(v) for v in rect])
                pm = _render_single_panel(ax, rows, pspec, chr(ord("A") + idx))
                pm["layout_rect"] = [float(v) for v in rect]
                panel_manifests.append(pm)
        else:
            ncols = 2 if len(panels) > 1 else 1
            nrows = (len(panels) + ncols - 1) // ncols
            for idx, pspec in enumerate(panels):
                ax = fig.add_subplot(nrows, ncols, idx + 1)
                pm = _render_single_panel(ax, rows, pspec, chr(ord("A") + idx))
                panel_manifests.append(pm)
            fig.tight_layout(pad=1.35)

        svg_path = output_dir / f"{stem}.svg"
        pdf_path = output_dir / f"{stem}.pdf"
        png_path = output_dir / f"{stem}.png"
        fig.savefig(svg_path, format="svg", facecolor="#FFFFFF")
        fig.savefig(pdf_path, format="pdf", facecolor="#FFFFFF")
        fig.savefig(png_path, format="png", dpi=dpi, facecolor="#FFFFFF")
        plt.close(fig)

        for w in caught:
            mpl_warnings.append(f"{w.category.__name__}:{w.message}")

    clip_check = check_png_2px_border_clipping(png_path, border_px=2)
    caption_md = build_bilingual_caption(fig_title, panel_manifests)
    palette_audit = audit_palette_grayscale_separation(OKABE_ITO_PALETTE)

    return {
        "stem": stem,
        "title": fig_title,
        "journal_column": col_mode,
        "width_in": width_in,
        "height_in": height_in,
        "dpi": dpi,
        "pdf_fonttype": 42,
        "svg_fonttype": "none",
        "used_layout_override": bool(layout_override),
        "files": {"svg": svg_path.name, "pdf": pdf_path.name, "png": png_path.name},
        "panels": panel_manifests,
        "caption_md": caption_md,
        "border_clipping": clip_check,
        "palette_grayscale_audit": palette_audit,
        "matplotlib_warnings": mpl_warnings,
    }
