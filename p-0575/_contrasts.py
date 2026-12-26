import sys; sys.dont_write_bytecode = True

import argparse
import csv
import html
import io
import re
import statistics
from collections import defaultdict
from fractions import Fraction
from xml.sax.saxutils import escape


MEMBER_FIELDS = ("participant", "arm_label", "reading")
POINT_FIELDS = ("scope", "arm_label", "primary_count", "primary_mean", "primary_median",
                "sensitivity_count", "sensitivity_mean", "sensitivity_median")


def table_text(headings, records):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=headings, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue()


def _json_number(ratio):
    # Keep integer endpoints exact and convert other rational estimates only once.
    return ratio.numerator if ratio.denominator == 1 else float(ratio)


def _describe(measures):
    return {"count": len(measures),
            "mean": _json_number(sum(measures) / len(measures)),
            "median": _json_number(statistics.median(measures))}


def compare(members):
    grouped = defaultdict(list)
    for person in members:
        grouped[person["arm_label"]].append((person["participant"], Fraction(person["reading"])))
    if not grouped:
        raise ValueError("No eligible readings. Review exclusions.json and the source definitions.")

    flagged = set()
    for entries in grouped.values():
        if len(entries) < 4:
            continue
        lo, _, hi = statistics.quantiles([v for pid, v in entries], n=4, method="inclusive")
        span = (hi - lo) * Fraction(3, 2)
        flagged.update(pid for pid, v in entries if v < lo - span or v > hi + span)

    def cohort(omit):
        pooled, arms = [], {}
        for arm in sorted(grouped):
            series = [v for pid, v in grouped[arm] if pid not in omit]
            pooled.extend(series)
            arms[arm] = _describe(series)
        return dict(_describe(pooled), by_arm=arms)

    return {"primary": cohort(set()), "sensitivity": cohort(flagged), "flagged": sorted(flagged)}


def series_pairs(estimates):
    full, trimmed = estimates["primary"], estimates["sensitivity"]
    for arm in [None] + sorted(full["by_arm"]):
        row = {"scope": "pooled" if arm is None else "arm", "arm_label": arm or ""}
        for key, view in (("primary", full), ("sensitivity", trimmed)):
            values = view if arm is None else view["by_arm"][arm]
            for measure in ("count", "mean", "median"):
                row[key + "_" + measure] = values[measure]
        yield row


def _md(s):
    return re.sub(r"([\\|*_`~\[\]])", r"\\\1", html.escape(s, quote=False))


def narrative(estimates, plan, omissions):
    lines = [
        "# " + _md(plan["value"]) + " by " + _md(plan["arm"]),
        "",
        "Readings are in " + _md(plan["unit"]) + ".",
        "",
        "The primary view includes all eligible participants. The sensitivity view removes "
        "only the readings flagged within each arm.",
        "",
        "| Population | Primary n | Mean | Median | Sensitivity n | Mean | Median |",
        "|:--|--:|--:|--:|--:|--:|--:|",
    ]
    for row in series_pairs(estimates):
        label = "Pooled" if row["scope"] == "pooled" else "Arm " + _md(row["arm_label"])
        lines.append("| " + " | ".join([label] + [str(row[k]) for k in POINT_FIELDS[2:]]) + " |")
    lines.extend([
        "",
        f"The [exclusion ledger](exclusions.json) accounts for {len(omissions)} excluded IDs.",
        "",
        f"The sensitivity analysis omits {len(estimates['flagged'])} flagged readings. "
        "See [the estimates](estimates.json).",
        "",
        "For arms with at least four observations, the fences extend one and a half "
        "interquartile ranges beyond the linearly interpolated quartiles. Values on "
        "a fence stay in both views. Smaller arms keep every eligible observation.",
        "",
        "Pooled estimates weight each participant equally. These descriptive summaries "
        "do not establish a treatment effect.",
        "",
        "![Paired arm means](comparison.svg)",
    ])
    return "\n".join(lines) + "\n"


def _caption(row):
    return "Pooled" if row["scope"] == "pooled" else "Arm " + row["arm_label"]


def _readout(row, view):
    return f'{row[view + "_mean"]}  (n={row[view + "_count"]})'


def _position(number, minimum, maximum, start):
    if minimum == maximum:
        return str(start + 200)
    return str(start + round(400 * (Fraction(str(number)) - minimum) / (maximum - minimum)))


def dotplot(estimates, plan):
    rows = list(series_pairs(estimates))
    title = f'Mean {plan["value"]} ({plan["unit"]})'
    left = max(190, 64 + max(len(_caption(r)) for r in rows) * 17)
    column = max(224, 44 + 14 * max(len(_readout(r, k)) for r in rows
                                    for k in ("primary", "sensitivity")))
    width = max(left + 456 + 2 * column, len(title) * 24 + 64)
    height = 144 + len(rows) * 56
    means = [r[k] for r in rows for k in ("primary_mean", "sensitivity_mean")]
    low, high = min([0] + means), max([0] + means)
    left_bound, right_bound = Fraction(str(low)), Fraction(str(high))
    ink, blue, orange = "#192d40", "#00669c", "#ae4900"
    xml = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" font-family="sans-serif">',
           f'<rect width="{width}" height="{height}" fill="#ffffff"/>']

    def label(x, y, text, size=15, color=ink, align="start"):
        xml.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
                   f'text-anchor="{align}">{escape(text)}</text>')

    def line(x1, x2, y1, y2, color, weight):
        xml.append(f'<line x1="{x1}" x2="{x2}" y1="{y1}" y2="{y2}" '
                   f'stroke="{color}" stroke-width="{weight}"/>')

    label(28, 36, title, 23)
    label(28, 80, "Population")
    label(left + 456, 80, "Primary · circle", 16, blue)
    label(left + 456 + column, 80, "Sensitivity · square", 16, orange)
    # Endpoints are printed below the plot. The zero line also covers constant data.
    zero = _position(0, left_bound, right_bound, left)
    line(zero, zero, 96, height - 44, "#a5b3c0", 1)
    for index, row in enumerate(rows):
        y = 122 + 56 * index
        line(left, left + 400, y, y, "#e3ebf0", 2)
        label(28, y + 5, _caption(row))
        p = _position(row["primary_mean"], left_bound, right_bound, left)
        s = _position(row["sensitivity_mean"], left_bound, right_bound, left)
        line(p, s, y - 7, y + 7, "#8196a8", 2)
        xml.append(f'<circle cx="{p}" cy="{y - 7}" r="6" fill="{blue}"/>')
        xml.append(f'<rect x="{int(s) - 5}" y="{y + 2}" width="10" height="10" fill="{orange}"/>')
        label(left + 456, y + 5, _readout(row, "primary"), 15, blue)
        label(left + 456 + column, y + 5, _readout(row, "sensitivity"), 15, orange)
    if low == high:
        label(left + 200, height - 19, "0", 13, ink, "middle")
    else:
        label(left, height - 19, str(low), 13)
        label(left + 400, height - 19, str(high), 13, ink, "end")
    xml.append("</svg>")
    return "\n".join(xml) + "\n"


if __name__ == "__main__":
    argparse.ArgumentParser(description="Summary and plotting helpers for cohort.py.").print_help()
