import sys; sys.dont_write_bytecode = True

"""Quality signals keyed by source sheet, clinical record and measurement column."""
import argparse
import json
from collections import defaultdict
from decimal import Decimal
from statistics import median, quantiles


def ledgers(lines):
    tables = {key: [] for key in ("missing", "duplicates", "mismatches", "outliers")}
    samples = defaultdict(list)
    marked = set()
    for item in lines:
        location = {key: item[key] for key in ("sheet", "record", "column")}
        row = item["sheet"], item["record"]
        state = item.get("class")
        if state == "missing" or item["state"] == "text" and not item["clean"].strip():
            tables["missing"].append(dict(location, reason=item["state"]))
        if state == "invalid" or item.get("warning") == "AMBIGUOUS_DATE":
            tables["mismatches"].append(dict(location, reason=item.get("warning", item["state"])))
        if item["disposition"] in ("duplicate", "conflict", "superseded") and row not in marked:
            marked.add(row)
            tables["duplicates"].append(dict(sheet=row[0], record=row[1], reason=item["disposition"],
                                             representative=item["representative"]))
        if state == "observed":
            samples[item["column"]].append((location, Decimal(item["value"]), item.get("warning")))
    for group in samples.values():
        values = [v for _, v, _ in group]
        center = median(values)
        mad = median([abs(v-center) for v in values])
        if len(values) >= 4:
            q1, _, q3 = quantiles(values, n=4, method="inclusive")
            span = (q3-q1)*Decimal("1.5")
        for loc, value, flag in group:
            flags = ["SOFT_RANGE"] if flag == "SOFT_RANGE" else []
            if len(values) >= 4 and not q1-span <= value <= q3+span:
                flags.append("TUKEY")
            if mad and abs(value-center)*Decimal("0.67448975") > Decimal("3.5")*mad:
                flags.append("MODIFIED_Z")
            if flags:
                tables["outliers"].append(dict(loc, value=str(value), reasons=flags))
    return {name+".json": (json.dumps(rows, ensure_ascii=False, indent=2, allow_nan=False)+"\n").encode()
            for name, rows in tables.items()}


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
