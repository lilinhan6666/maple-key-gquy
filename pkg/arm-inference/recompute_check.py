import sys; sys.dont_write_bytecode = True

import argparse
import csv
import hashlib
import html
import itertools
import json
import math
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


def insist(condition, reason):
    if not condition:
        raise ValueError(reason)


def same(observed, expected, field):
    if type(expected) is float:
        expected = Decimal(repr(expected))
    insist(type(observed) is type(expected), f"Wrong type for {field}")
    if isinstance(expected, dict):
        insist(set(observed) == set(expected), f"Key mismatch in {field}")
        for key in expected:
            same(observed[key], expected[key], f"{field}.{key}")
    elif isinstance(expected, list):
        insist(len(observed) == len(expected), f"Length mismatch in {field}")
        for i, value in enumerate(expected):
            same(observed[i], value, f"{field}[{i}]")
    else:
        insist(observed == expected, f"Disagreement at {field}")


def number(x):
    insist(type(x) in (int, Decimal, float) and math.isfinite(float(x)), "Expected a finite statistic")
    return float(x)


def close(observed, expected, name):
    insist(math.isclose(number(observed), expected, rel_tol=2e-7, abs_tol=2e-11), f"Invalid {name}")


def prob(x):
    result = number(x)
    insist(0 <= result <= 1, "Probability outside the unit interval")
    return result


def no_duplicates(pairs):
    obj = dict(pairs)
    insist(len(obj) == len(pairs), "Duplicate JSON field")
    return obj


def illegal(token):
    raise ValueError(f"Nonfinite JSON constant {token}")


def read_json(path):
    return json.loads(path.read_bytes(), parse_float=Decimal,
                      parse_constant=illegal, object_pairs_hook=no_duplicates)


def file_hash(path):
    insist(path.is_file() and not path.is_symlink(), f"Missing regular file {path.name}")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(65536), b""):
            h.update(data)
    return h.hexdigest()


def scan_files(root):
    files = {}
    folders = [root]
    while folders:
        for path in folders.pop().iterdir():
            insist(not path.is_symlink() and not getattr(path.lstat(), "st_file_attributes", 0) & 1024,
                    "Input links are unsupported")
            if path.is_dir():
                folders.append(path)
            else:
                files[path.relative_to(root).as_posix()] = file_hash(path)
    return files


def original_records(inbox, design):
    selector = design["trial_table"]
    path_name, sep, relation = selector.partition("::")
    insist(path_name in design["input_sha256"] and not re.search(r"[\\:\x00-\x1f]", path_name),
            "Invalid table path")
    table = inbox / path_name
    if sep:
        insist(not any(Path(str(table) + s).exists() for s in ("-wal", "-shm", "-journal")),
                "Database has pending SQLite sidecars")
        uri = table.resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            from _study import guard
            guard(db, table)
            legal = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            insist(relation in legal and not relation.lower().startswith("sqlite_"), "Unknown relation")
            cursor = db.execute('SELECT * FROM "' + relation.replace('"', '""') + '"')
            names, lines = [col[0] for col in cursor.description], cursor.fetchall()
    else:
        insist(table.suffix.lower() in (".csv", ".tsv"), "Expected CSV, TSV or SQLite table")
        with table.open("rb") as raw:
            codec = "utf-16" if raw.read(2) in {b"\xfe\xff", b"\xff\xfe"} else "utf-8-sig"
        with table.open(encoding=codec, newline="") as handle:
            reader = csv.reader(handle, delimiter="\t" if table.suffix.lower() == ".tsv" else ",", strict=True)
            names, lines = next(reader, []), list(reader)
    insist(names and lines and all(k.strip() for k in names) and len(names) == len(set(names)),
            "Invalid source header or empty table")
    records = {}
    for index, cells in enumerate(lines, 1):
        insist(len(cells) == len(names) and not any(isinstance(x, bytes) for x in cells), "Bad source row")
        records[index] = {k: "" if v is None else str(v).strip() for k, v in zip(names, cells)}
    return records


def scalar(text):
    if not re.fullmatch(r"[+-]?(?:[0-9]+[.]?[0-9]*|[.][0-9]+)(?:[Ee][+-]?[0-9]+)?", text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def check_screen(profile, rows):
    same(profile["record_count"], len(rows), "record count")
    insist(set(profile) == {"headings", "record_count"} and profile["headings"].keys() == rows[1].keys(),
            "Raw headings mismatch")
    for name, column in profile["headings"].items():
        text = {i: row[name] for i, row in rows.items() if row[name]}
        values = {i: Fraction(str(scalar(x))) for i, x in text.items() if scalar(x) is not None}
        codes = sorted(set(text.values()))
        kind = "text" if text else "empty"
        ticks = []
        if values:
            kind = "mixed" if len(values) < len(text) else "quantitative"
            hint = any(token in name.lower() for token in ("arm", "group", "treat", "strat", "code", "cohort", "sex"))
            if (kind == "quantitative" and 2 <= len(codes) <= 12 and (hint or len(codes)*2 <= len(text))
                    and all(Decimal(s) == Decimal(s).to_integral_value() for s in codes)):
                kind = "coded_group"
            if len(values) >= 4:
                ordered = sorted(values.values())
                q = []
                for part in (1, 3):
                    k, rem = divmod((len(ordered)-1)*part, 4)
                    q.append((ordered[k]*(4-rem) + ordered[k+1]*rem)/4)
                width = (q[1]-q[0])*3/2
                ticks = [i for i, v in values.items() if not q[0]-width <= v <= q[1]+width]
        same(column, {"role": kind, "codes": codes if kind == "coded_group" else [],
                      "distinct": len(codes), "blank": sorted(rows.keys()-text.keys()),
                      "nonnumeric": sorted(text.keys()-values.keys()), "tails": ticks}, name)


def check_ledgers(rows, profile, delivery):
    """Derive all row addresses again, using the independently verified column screen."""
    first_seen, repeated = {}, []
    for position, record in rows.items():
        values = tuple(sorted(record.items()))
        original = first_seen.setdefault(values, position)
        if original != position:
            repeated.append({"record": position, "first_record": original})
    same(read_json(delivery / "duplicates.json"), repeated, "duplicate records")
    for name in ("missing", "mismatches", "outliers"):
        entries = []
        for col in rows[1]:
            field = profile["headings"][col]
            for pos, row in rows.items():
                cell = row[col]
                flagged = ((name == "missing" and cell == "")
                           or (name == "mismatches" and field["role"] == "mixed" and cell != ""
                               and scalar(cell) is None)
                           or (name == "outliers" and pos in field["tails"]))
                if flagged:
                    entries.append({"record": pos, "column": col, "value": cell})
        same(read_json(delivery / (name + ".json")), entries, name)


def f_tail(statistic, numerator, denominator):
    # Evaluate the regularized incomplete beta by a continued fraction.
    insist(statistic >= 0 and min(numerator, denominator) > 0, "Undefined distribution")
    x = denominator / (denominator + numerator * statistic)
    if x == 1 or x == 0:
        return x
    a, b = denominator/2, numerator/2
    flip = x > (a+1)/(a+b+2)
    if flip:
        x, a, b = 1-x, b, a
    front = math.exp(a*math.log(x) + b*math.log1p(-x) + math.lgamma(a+b)
                     - math.lgamma(a) - math.lgamma(b)) / a
    c = 1.0
    d = 1/(1 - (a+b)*x/(a+1))
    product = d
    for m in range(1, 10001):
        shift = a+2*m
        for coefficient in (m*(b-m)*x/((shift-1)*shift),
                            -(a+m)*(a+b+m)*x/(shift*(shift+1))):
            d = 1/((1+coefficient*d) or 1e-290)
            c = (1+coefficient/c) or 1e-290
            change = c*d
            product *= change
        if abs(change-1) < 2e-14:
            return 1-front*product if flip else front*product
    raise ValueError("F distribution replay did not converge")


def omnibus(groups):
    n = sum(map(len, groups))
    center = math.fsum(map(math.fsum, groups))/n
    means = [math.fsum(v)/len(v) for v in groups]
    between = math.fsum(len(v)*(m-center)**2 for v, m in zip(groups, means))
    within = math.fsum((x-m)**2 for v, m in zip(groups, means) for x in v)
    if not within or len(groups) == n:
        return None
    return (between/(len(groups)-1))/(within/(n-len(groups)))


def ranked(groups, method):
    sizes = list(map(len, groups))
    n = sum(sizes)
    counts = Counter(itertools.chain.from_iterable(groups))
    rank, assigned = 1, {}
    for value, count in sorted(counts.items()):
        assigned[value] = rank + (count-1)/2
        rank += count
    totals = [sum(assigned[x] for x in g) for g in groups]
    ties = sum(t**3-t for t in counts.values())
    if method == "mwu":
        a, b = sizes
        u = totals[0]-a*(a+1)/2
        variance = a*b/12*(n+1-ties/(n*(n-1)))
        if not variance:
            return "U", u, [], 1.0
        z = max(0, abs(u-a*b/2)-0.5)/math.sqrt(variance)
        return "U", u, [], math.erfc(z/math.sqrt(2))
    h = 12*sum(r*r/m for r, m in zip(totals, sizes))/(n*(n+1))-3*(n+1)
    h = max(0, h / (1 - ties/(n**3-n)))
    df = len(groups)-1
    # Integer chi-square degrees of freedom allow a half-step gamma recurrence.
    x = h/2
    p = math.exp(-x) if df % 2 == 0 else math.erfc(math.sqrt(x))
    for j in range(2 if df % 2 == 0 else 1, df, 2):
        if x:
            p += math.exp((j/2)*math.log(x)-x-math.lgamma(1+j/2))
    return "H", h, [df], p


def continuous_stat(groups, method):
    k, n = len(groups), sum(map(len, groups))
    if method in ("kruskal", "mwu"):
        return ranked(groups, method)
    if method == "anova":
        f = omnibus(groups)
        insist(f is not None, "ANOVA has no residual variation")
        return "F", f, [k-1, n-k], f_tail(f, k-1, n-k)
    means = [math.fsum(g)/len(g) for g in groups]
    var = [statistics.variance(g)/len(g) for g in groups]
    if k == 2:
        t = (means[0]-means[1])/math.sqrt(sum(var))
        df = sum(var)**2 / sum(v**2/(len(g)-1) for v, g in zip(var, groups))
        return "t", t, [df], f_tail(t*t, 1, df)
    inverse = [1/v for v in var]
    proportions = [v/sum(inverse) for v in inverse]
    center = math.fsum(m*w for m, w in zip(means, proportions))
    penalty = sum((1-p)**2/(len(g)-1) for p, g in zip(proportions, groups))/(k*k-1)
    f = sum((m-center)**2/v for m, v in zip(means, var))/((k-1)*(1+2*(k-2)*penalty))
    df = 1/(3*penalty)
    return "F", f, [k-1, df], f_tail(f, k-1, df)


def stat_gate(result, name, stat, dfs, p):
    same(result["statistic_name"], name, "statistic name")
    if stat is None:
        same(result["statistic"], None, name)
    else:
        close(result["statistic"], stat, name)
    insist(len(result["df"]) == len(dfs), "Wrong number of degrees of freedom")
    for given, expected in zip(result["df"], dfs):
        close(given, expected, "degrees of freedom")
    close(prob(result["p_raw"]), p, "primary probability")


def check_arms(spec, result, batches):
    groups = list(batches.values())
    insist(all(groups), "Empty declared arm")
    expected = {key: {"n": len(g), "average": math.fsum(g)/len(g),
                      "sd": statistics.stdev(g) if len(g) > 1 else None} for key, g in batches.items()}
    same(result["groups"], expected, "arm statistics")
    method = spec["method"]
    count = len(groups)
    constant = [len(v) > 1 and min(v) == max(v) for v in groups]
    no_test = ((method == "welch" and (all(constant) or (count > 2 and any(constant))))
               or (method == "anova" and sum(map(len, groups)) > count
                   and all(min(v) == max(v) for v in groups))
               or (method == "kruskal" and len(set(itertools.chain.from_iterable(groups))) == 1))
    if no_test:
        label = "H" if method == "kruskal" else "t" if method == "welch" and count == 2 else "F"
        same(result["statistic_name"], label, "unavailable statistic")
        same(result["df"], [], "undefined degrees of freedom")
        insist(all(result[key] is None for key in ("statistic", "p_raw", "p_holm"))
               and any("Zero variance prevents" in note for note in result["notes"]),
               "A zero-variance test must be disclosed as unavailable")
    else:
        stat_gate(result, *continuous_stat(groups, method))
    insist(result["shapiro"].keys() == batches.keys(), "Incorrect Shapiro groups")
    for arm, values in batches.items():
        diag = result["shapiro"][arm]
        if "Standard-library calculation. NumPy and SciPy were unavailable." in result["notes"]:
            insist(diag is None and "Shapiro-Wilk unavailable without SciPy. No normality assumption was inferred."
                   in result["notes"], "A portable run cannot claim a Shapiro-Wilk calculation")
        elif 3 <= len(values) <= 5000 and min(values) != max(values):
            insist(diag is not None and set(diag) == {"p", "w"}, "Missing normality diagnostic")
            prob(diag["p"])
            prob(diag["w"])
        else:
            insist(diag is None and result["notes"], "Invalid normality diagnostic")
    centers = [statistics.median(g) for g in groups]
    deviations = [[abs(x-m) for x in v] for v, m in zip(groups, centers)]
    f = omnibus(deviations) if min(map(len, groups)) >= 2 else None
    if f is None:
        insist(result["levene"] is None and result["notes"], "Levene should be unavailable")
    else:
        close(result["levene"]["f"], f, "Levene F")
        close(prob(result["levene"]["p"]), f_tail(f, len(groups)-1, sum(map(len, groups))-len(groups)),
              "Levene probability")
    normal = list(result["shapiro"].values())
    if any(constant):
        advice = "Zero variance in at least one arm."
    elif any(d is not None and number(d["p"]) < 0.05 for d in normal):
        advice = "Normality screen flagged an arm."
    elif result["levene"] is not None and number(result["levene"]["p"]) < 0.05:
        advice = "Spread differs across arms."
    elif result["levene"] is None or None in normal:
        advice = "Assumptions remain unresolved."
    else:
        advice = "The screens did not flag normality or spread."
    insist(any(n.startswith(advice) and n.endswith("The prespecified method was retained.")
               for n in result["notes"]), "Diagnostic recommendation does not match the evidence")
    pairs = list(itertools.combinations(batches, 2))
    insist(len(pairs) == len(result["hedges"]), "Missing pairwise effects")
    for (arm, other), effect in zip(pairs, result["hedges"]):
        insist((effect["first"], effect["second"]) == (arm, other), "Reversed Hedges contrast")
        a, b = expected[arm], expected[other]
        m, n = a["n"], b["n"]
        if min(m, n) < 2 or not (a["sd"] or b["sd"]):
            insist(effect["g"] is None and effect["ci95"] is None and result["notes"], "Undefined g")
            continue
        df = m+n-2
        pooled = math.sqrt(((m-1)*a["sd"]**2+(n-1)*b["sd"]**2)/df)
        j = math.exp(math.lgamma(df/2)-math.lgamma((df-1)/2))/math.sqrt(df/2)
        g = (a["average"]-b["average"])*j/pooled
        hw = 1.959963984540054*math.sqrt(j*j*(1/m+1/n)+g*g/(2*df))
        close(effect["g"], g, "Hedges g")
        insist(len(effect["ci95"]) == 2, "Missing Hedges interval")
        for x, y in zip(effect["ci95"], [g-hw, g+hw]):
            close(x, y, "Hedges interval")


def check_fisher(spec, result, batches):
    labels = set(itertools.chain.from_iterable(batches.values()))
    insist(spec["event"] in labels and len(labels) == 2, "Expected a binary response")
    cells = [[group.count(spec["event"]), len(group)-group.count(spec["event"])]
             for group in batches.values()]
    same(result["cells"], cells, "2 by 2 counts")
    (a, b), (c, d) = cells
    same(result["risk_difference"], a/(a+b)-c/(c+d), "risk difference")
    z = 1.959963984540054
    bounds = []
    for yes, no in cells:
        n = yes+no
        risk = yes/n
        margin = z*math.sqrt(risk*(1-risk)/n + z*z/(4*n*n))
        bounds.append([(risk+z*z/(2*n)+s*margin)/(1+z*z/n) for s in (-1, 1)])
    difference = a/(a+b)-c/(c+d)
    insist(len(result["risk_ci95"]) == 2, "Missing risk difference interval")
    for j, sign in enumerate((-1, 1)):
        width = math.hypot(bounds[0][j]-a/(a+b), bounds[1][1-j]-c/(c+d))
        close(result["risk_ci95"][j], difference+sign*width, "Newcombe risk interval")
    ratio = a*d/(b*c) if b*c else None
    same(result["odds_ratio"], ratio, "odds ratio")
    # Condition on the observed margins. Sum all tables at most as likely as the observed one.
    events, others, top = a+c, b+d, a+b
    observed = math.comb(events, a)*math.comb(others, b)
    total = 0
    start = max(0, top-others)
    weight = math.comb(events, start)*math.comb(others, top-start)
    for x in range(start, min(top, events)+1):
        if weight <= observed:
            total += weight
        weight = weight*(events-x)*(top-x)//((x+1)*(others-top+x+1))
    stat_gate(result, "OR", ratio, [], total/math.comb(events+others, top))


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def rational(text):
    value = Decimal(text)
    if not value:
        return Fraction(0)
    insist(abs(value.as_tuple().exponent) <= 10000, "Extreme decimal in model")
    return Fraction(value)


def project(rows, ids, terms, outcome):
    # Modified Gram-Schmidt over rational columns. Each vector also carries its
    # coordinates in the input basis. No normal equations or numerical library.
    columns = [[Fraction(1)] * len(ids)]
    columns.extend([rational(rows[i][key]) for i in ids] for key in terms)
    y = [rational(rows[i][outcome]) for i in ids]
    p = len(columns)
    insist(len(ids) > p, "Regression needs residual degrees of freedom")
    basis = []
    for j, original in enumerate(columns):
        v = original[:]
        coords = [Fraction(i == j) for i in range(p)]
        for prev, transform, norm in basis:
            amount = dot(v, prev)/norm
            v = [x-amount*z for x, z in zip(v, prev)]
            coords = [x-amount*z for x, z in zip(coords, transform)]
        size = dot(v, v)
        insist(size > 0, "Singular regression")
        basis.append((v, coords, size))
    factors = [dot(v, y)/norm for v, _, norm in basis]
    beta = [sum(coef*t[k] for coef, (_, t, size) in zip(factors, basis)) for k in range(p)]
    estimates = dict(zip(["(intercept)"] + terms, map(float, beta)))
    return estimates, basis, y, [dot(beta, x) for x in zip(*columns)]


def check_model(spec, result, records, ids):
    terms, outcome = spec["covariates"], spec["response"]
    estimates, basis, y, fitted = project(records, ids, terms, outcome)
    same(result["coefficients"], estimates, "regression coefficients")
    n, p = len(y), len(basis)
    df = n-p
    errors = [yi-fi for yi, fi in zip(y, fitted)]
    ss = dot(errors, errors)
    insist(ss > 0, "No residual variation")
    h = [sum(v[i]**2/size for v, _, size in basis) for i in range(n)]
    insist(all(t < 1 for t in h), "Unit leverage")
    adjusted = [e/(1-t) for e, t in zip(errors, h)]
    cooks = [v*v*t*df/(ss*p) for v, t in zip(adjusted, h)]
    insist(len(result["cook_d"]) == n, "Incomplete influence diagnostics")
    for reported, actual in zip(result["cook_d"], cooks):
        close(reported, float(actual), "Cook distance")
    # The producer thresholds its reported floating-point distances.
    flagged = [i for i, reported in zip(ids, result["cook_d"]) if number(reported) > 4/n]
    same(result["influential"], flagged, "influential rows")
    if flagged:
        kept = [i for i in ids if i not in set(flagged)]
        if result["refit"] is not None:
            new = project(records, kept, terms, outcome)[0]
            same(result["refit"], {"used": kept, "coefficients": new}, "influence refit")
        else:
            insist(any("refit unavailable" in line.lower() for line in result["notes"]),
                    "Unexplained missing refit")
    else:
        insist(result["refit"] is None, "Unnecessary refit")
    for block in ("hc3_se", "term_p", "ci95"):
        insist(result[block].keys() == estimates.keys(), "Missing coefficient diagnostics")
    for k, (term, beta) in enumerate(estimates.items()):
        multipliers = [sum(t[k]*v[i]/size for v, t, size in basis) for i in range(n)]
        se = math.sqrt(float(sum((w*e)**2 for w, e in zip(multipliers, adjusted))))
        close(result["hc3_se"][term], se, "HC3 standard error")
        test = beta/se
        predicted_p = f_tail(test**2, 1, df)
        close(prob(result["term_p"][term]), predicted_p, "coefficient p")
        if term == terms[0]:
            stat_gate(result, "t", test, [df], predicted_p)
        lower, upper = map(number, result["ci95"][term])
        insist(lower <= beta <= upper, "Reversed coefficient interval")
        close((upper+lower)/2, beta, "coefficient interval center")
        critical = (upper-lower)/(2*se)
        close(f_tail(critical**2, 1, df), 0.05, "coefficient interval coverage")
    added = [z*z for z in fitted]
    for v, _, norm in basis:
        component = dot(added, v)/norm
        added = [z-component*e for z, e in zip(added, v)]
    extra = dot(added, added)
    reset = result["reset2"]
    if reset is None:
        insist(any("RESET" in note for note in result["notes"]), "Missing RESET explanation")
    else:
        insist(extra > 0 and df > 1, "Redundant RESET regressor")
        gain = dot(errors, added)**2/extra
        f = float((df-1)*gain/(ss-gain))
        same(reset["df"], [1, df-1], "RESET degrees of freedom")
        close(reset["f"], f, "RESET F")
        close(prob(reset["p"]), f_tail(f, 1, df-1), "RESET p")


def recalculate(protocol, rows, results):
    insist(type(protocol) is list and protocol, "Missing prespecified tests")
    tags = [s["tag"] for s in protocol]
    insist(len(set(tags)) == len(tags) and list(results) == tags, "Order or identity of tests changed")
    families = defaultdict(list)
    base = {"tag", "method", "family", "used", "omitted", "statistic", "statistic_name",
            "p_raw", "p_holm", "df", "notes"}
    for spec in protocol:
        method = spec["method"]
        result = results[spec["tag"]]
        insist(method in {"ols", "fisher", "mwu", "kruskal", "anova", "welch"}, "Undeclared test type")
        for attr in ("tag", "method", "family"):
            same(result[attr], spec[attr], attr)
        insist(isinstance(result["notes"], list) and all(isinstance(s, str) for s in result["notes"]),
                "Invalid model notes")
        response = spec["response"]
        families[spec["family"]].append(result)
        members = []
        if method == "ols":
            keys = spec["covariates"] + [response]
            insist(len(keys) > 1 and len(keys) == len(set(keys)) and "(intercept)" not in keys,
                    "Invalid regression terms")
            members = [i for i, row in rows.items() if all(scalar(row[key]) is not None for key in keys)]
            extra = {"coefficients", "hc3_se", "ci95", "term_p", "cook_d", "influential", "refit", "reset2"}
            check_model(spec, result, rows, members)
        else:
            groups = {k: [] for k in spec["levels"]}
            insist(2 <= len(groups) == len(spec["levels"]) and spec["arm"] != response, "Invalid arms")
            if method in ("mwu", "fisher"):
                insist(len(groups) == 2, "Expected a pair of arms")
            for i, row in rows.items():
                level, text = row[spec["arm"]], row[response]
                value = text if method == "fisher" else scalar(text)
                if level in groups and text and value is not None:
                    members.append(i)
                    groups[level].append(value)
            if method == "fisher":
                extra = {"cells", "risk_difference", "odds_ratio", "risk_ci95"}
                check_fisher(spec, result, groups)
            else:
                extra = {"groups", "shapiro", "levene", "hedges"}
                check_arms(spec, result, groups)
        insist(set(result) == base | extra, "Unexpected finding fields")
        same(result["used"], members, "membership")
        same(result["omitted"], sorted(rows.keys()-set(members)), "omitted rows")
    for family in families.values():
        ordered = sorted((r for r in family if r["p_raw"] is not None), key=lambda r: r["p_raw"])
        previous = 0.0
        for i, entry in enumerate(ordered):
            previous = min(1.0, max(previous, (len(family)-i)*prob(entry["p_raw"])))
            same(entry["p_holm"], previous, "Holm probability")


def requested(contract):
    from _bundle import schema
    contract = schema(contract)
    if isinstance(contract, dict) and set(contract) in ({"fields"}, {"required_fields"}):
        contents = next(iter(contract.values()))
        if isinstance(contents, (list, dict)):
            contract = contents
    if isinstance(contract, list):
        found = {k["name"] if isinstance(k, dict) else k: k if isinstance(k, dict) else {} for k in contract}
        insist(len(found) == len(contract), "Duplicate fields")
        return found
    insist(isinstance(contract, dict), "Invalid field declarations")
    if isinstance(contract.get("properties"), dict) or isinstance(contract.get("required"), list):
        insist(contract.get("type", "object") == "object", "Invalid schema root")
        return dict(dict.fromkeys(contract.get("required", []), {}), **contract.get("properties", {}))
    return contract


def check_type(schema, data):
    accepted = {"integer": [int], "number": [int, Decimal], "object": [dict], "array": [list],
                "string": [str], "boolean": [bool], "null": [type(None)]}
    if isinstance(schema, str):
        schema = {"type": schema} if schema in accepted else {}
    insist(isinstance(schema, dict), "Invalid contract descriptor")
    if "type" in schema:
        options = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        accepted.update(path=(str,), file=(str,))
        insist(all(t in accepted for t in options) and any(type(data) in accepted[t] for t in options),
                "Contract type conflict")
    if "items" in schema:
        insist(type(data) is list, "Expected an array")
        for value in data:
            check_type(schema["items"], value)
    if set(schema) & {"required", "properties", "additionalProperties"}:
        children = schema.get("properties", {})
        insist(isinstance(data, dict) and set(schema.get("required", [])) <= set(data), "Missing nested field")
        if schema.get("additionalProperties") is False:
            insist(set(data) <= set(children), "Undeclared child field")
        for name in set(data) & set(children):
            check_type(children[name], data[name])


def lookup(route, evidence):
    insist(route, "Missing selector")
    if isinstance(route, dict):
        return {k: lookup(v, evidence) for k, v in route.items()}
    if isinstance(route, list):
        return [lookup(part, evidence) for part in route]
    insist(isinstance(route, str), "Unexpected literal in mapping")
    node = evidence
    pointer = route[0] == "/"
    if pointer:
        insist(not re.search(r"~(?!0|1)", route), "Malformed pointer")
    for segment in (route.split("/")[1:] if pointer else route.split(".")):
        if pointer:
            segment = segment.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            insist(re.fullmatch(r"(?:0|[1-9][0-9]*)", segment), "Invalid evidence index")
            node = node[int(segment)]
        else:
            insist(isinstance(node, dict) and segment in node, "Unknown linked field")
            node = node[segment]
    return node


def check_result(case, design, profile, findings, result, publish, files, records):
    fields, links = requested(case["output_contract"]), design["field_links"]
    present = fields.keys() <= result.keys() and all(
        (publish / name).is_file() and (publish / name).stat().st_size for name in [*files, "design.json"])
    insist(present, "Required evidence or result fields are missing")
    fixed = {"case_id": case["case_id"], "status": "completed", "all_present": present,
             "provenance": "design.json",
             "uncertainty": "See findings.json for intervals, diagnostic limitations and Holm adjustment."}
    from _clinical import predictor_advisories
    warnings = predictor_advisories(records.values(), design["hypotheses"], case.get("column_roles"))
    if warnings or "warnings" in fields:
        fixed["warnings"] = warnings
    insist(set(fields)-set(fixed) == set(links), "Result mapping does not cover the contract")
    for name, path in case.get("field_links", {}).items():
        same(links[name], path, f"case selector {name}")
    data = {"tests": findings, "columns": profile, "report": "interpretation.md",
            "protocol": "design.json", "results_file": "findings.json"}
    expected = {name: lookup(path, data) for name, path in links.items()}
    same(result, {**fixed, **expected}, "result.json")
    for key, rule in fields.items():
        check_type(rule, result[key])


def literal(item):
    if isinstance(item, Decimal):
        return str(float(item))
    return "unavailable" if item is None else str(item)


def escaped(label):
    return "".join("\\"+c if c in "|\\*_~[]" else c for c in html.escape(label, quote=False)).replace(
        chr(96), "&#96;")


def report_gate(content, questions, findings, units):
    # Compare visible result lines against the recomputed evidence for each block.
    blocks = content.split("\n## ")
    insist(len(blocks) == len(questions)+2, "Report section count")
    same(blocks[0].strip().split("\n\n"), [
        "# Prespecified comparisons",
        "Each family uses Holm adjustment across its declared primary tests. "
        "Diagnostics, term-level p values and confidence intervals are unadjusted.",
        "Record numbers start at the first data row. Each test uses its own eligible records. "
        "The column screen flags tails without removing them."], "report introduction")
    same(blocks[-1].strip(), "Scope\n\nCheck independence, sampling and measurement units against the protocol. "
         "These statistical comparisons alone cannot establish treatment benefit or causation.", "report scope")
    for spec, block in zip(questions, blocks[1:]):
        result = findings[spec["tag"]]
        title = f"{escaped(spec['tag'])} — {escaped(spec['response'])} ({spec['method']})"
        insist(block.split("\n", 1)[0] == title, "Report identity mismatch")
        df = [float(x) if type(x) is Decimal else x for x in result["df"]]
        summary = (f"{escaped(result['statistic_name'])} = {literal(result['statistic'])}, "
                   f"df = {df or 'not applicable'}, raw p = {literal(result['p_raw'])}, "
                   f"Holm p = {literal(result['p_holm'])}.")
        flow = (f"Included {len(result['used'])} records. Omitted {len(result['omitted'])}. "
                f"Family = {escaped(spec['family'])}.")
        prefix = [title, flow, summary]
        if spec["method"] != "fisher":
            measures = [spec["response"], *spec.get("covariates", [])]
            labels = [f"{escaped(m)} ({escaped(units.get(m, 'unit unspecified'))})" for m in measures]
            prefix.append("Measurements — " + ", ".join(labels) + ".")
        prefix.append("No adjusted decision is available. The family size still includes this comparison."
                      if result["p_holm"] is None else
                      "The adjusted p value falls below the 0.05 reference threshold."
                      if number(result["p_holm"]) < 0.05 else
                      "The adjusted p value does not fall below 0.05. Equivalence remains untested.")
        suffix = []
        wanted = []
        if spec["method"] == "ols":
            term = spec["covariates"][0]
            prefix.extend([f"The primary coefficient is {escaped(term)}.",
                           "| Term | Coefficient | HC3 SE | 95% CI | Term p | Refit |",
                           "| --- | ---: | ---: | ---: | ---: | ---: |"])
            refit, reset = result["refit"], result["reset2"] or {}
            for key in ["(intercept)"] + spec["covariates"]:
                lo, hi = map(literal, result["ci95"][key])
                wanted.append([escaped(key), literal(result["coefficients"][key]), literal(result["hc3_se"][key]),
                               f"[{lo}, {hi}]", literal(result["term_p"][key]),
                               literal(refit["coefficients"][key] if refit else None)])
            suffix.extend([
                f"Maximum Cook’s D = {literal(max(result['cook_d']))}. Records above 4/n = {result['influential']}.",
                f"Ramsey RESET with squared fitted values gives F = {literal(reset.get('f'))}, "
                f"p = {literal(reset.get('p'))}.",
                "The refit omits influential records for sensitivity only. HC3 addresses unequal residual variance."])
            if refit:
                suffix.append(f"The {escaped(term)} slope changes from {literal(result['coefficients'][term])} "
                              f"to {literal(refit['coefficients'][term])} after removing the flagged records. "
                              "Review their measurements before drawing conclusions.")
            if reset:
                suffix.append("RESET suggests possible model misspecification. Check the functional form and "
                              "omitted variables before relying on a constant slope." if number(reset["p"]) < 0.05
                              else "RESET found limited evidence against the fitted form. This does not establish linearity.")
        elif spec["method"] == "fisher":
            first, second = map(escaped, spec["levels"])
            prefix.extend([f"Event = {escaped(spec['event'])}. The comparison uses {first} relative to {second}.",
                           "| Arm | Event | Other |", "| --- | ---: | ---: |"])
            for arm, pair in zip(spec["levels"], result["cells"]):
                wanted.append([escaped(arm), *map(str, pair)])
            suffix.append(f"Risk difference = {literal(result['risk_difference'])}. "
                          f"Odds ratio = {literal(result['odds_ratio'])}.")
            lower, upper = map(literal, result["risk_ci95"])
            suffix.append(f"Newcombe 95% CI for the risk difference = [{lower}, {upper}].")
        else:
            prefix.extend(["| Arm | n | Mean | SD | Shapiro W | Shapiro p |",
                           "| --- | ---: | ---: | ---: | ---: | ---: |"])
            for arm in spec["levels"]:
                g, diag = result["groups"][arm], result["shapiro"][arm] or {}
                wanted.append([escaped(arm), str(g["n"]), literal(g["average"]), literal(g["sd"]),
                               literal(diag.get("w")), literal(diag.get("p"))])
            spread = result["levene"] or {}
            suffix.append(f"Median-centered Levene F = {literal(spread.get('f'))}, p = {literal(spread.get('p'))}.")
            for item in result["hedges"]:
                interval = item["ci95"]
                ci = "unavailable" if interval is None else "[" + ", ".join(map(literal, interval)) + "]"
                suffix.append(f"- {escaped(item['first'])} minus {escaped(item['second'])}, "
                              f"Hedges’ g = {literal(item['g'])}, approximate 95% CI {ci}.")
            if spec["method"] in ("kruskal", "mwu"):
                suffix.append("The rank test compares distributions. The standardized differences describe means.")
            elif len(spec["levels"]) > 2:
                suffix.append("The omnibus test assesses equality of the arm means. "
                              "It cannot by itself identify which pairs differ.")
            else:
                a, b = spec["levels"]
                x, y = (result["groups"][k]["average"] for k in (a, b))
                relation = "below" if x < y else "above" if x > y else "equal to"
                suffix.append(f"The observed mean for {escaped(a)} is {relation} the mean for {escaped(b)}.")
        suffix.extend("Caution — " + escaped(note) for note in result["notes"])
        table = ["| " + " | ".join(row) + " |" for row in wanted]
        same([line for line in block.split("\n") if line], prefix + table + suffix, "report section")


def verify(inbox, publish, stage=Path("/app/work")):
    from _bundle import view, inventory
    from _study import active, audit_plan, read
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, read))
    if active(case):
        return audit_plan(inbox, publish, stage, True)
    needed = ["columns.json", "findings.json", "result.json", "interpretation.md", "missing.json", "duplicates.json", "outliers.json", "mismatches.json", "design.json", "reproduce.py"]
    from _clinical import REVIEW_FILES
    needed.extend(sorted(REVIEW_FILES))
    if publish.parent == stage and inventory(publish) == set(needed):
        return replay_delivery(inbox, publish)
    with view(case, publish, stage, needed) as combined:
        return replay_delivery(inbox, combined)


def replay_delivery(inbox, publish):
    insist(inbox != publish and inbox not in publish.parents and publish not in inbox.parents,
            "Use distinct input and output trees")
    before = scan_files(inbox)
    insist({"case.json", "task.md"} <= set(before), "Missing case or task")
    from _m3 import load_case, native as project_case
    case = project_case(load_case(inbox, read_json))
    file_hash(publish / "design.json")
    design = read_json(publish / "design.json")
    insist(set(design) == {"trial_table", "case_id", "input_sha256", "field_links", "hypotheses",
                           "file_sha256", "measurement_units"},
            "Unexpected design record")
    same(design["input_sha256"], before, "input hashes")
    for name in ("case_id", "trial_table", "hypotheses"):
        if name in case:
            same(design[name], case[name], name)
    files = ["columns.json", "findings.json", "result.json", "interpretation.md",
             "missing.json", "duplicates.json", "outliers.json", "mismatches.json"]
    saved = {name: file_hash(publish / name) for name in files}
    profile, findings, result = [read_json(publish / name) for name in files[:3]]
    records = original_records(inbox, design)
    check_screen(profile, records)
    check_ledgers(records, profile, publish)
    recalculate(design["hypotheses"], records, findings)
    check_result(case, design, profile, findings, result, publish, files, records)
    units = design["measurement_units"]
    insist(isinstance(units, dict) and set(units) <= profile["headings"].keys(), "Invalid unit fields")
    for key, value in case.get("measurement_units", {}).items():
        same(units[key], value, key)
    insist(all(type(u) is str and u.strip() and min(map(ord, u)) >= 32 for u in units.values()), "Invalid unit")
    report_gate((publish / files[3]).read_text(encoding="utf-8"), design["hypotheses"], findings, units)
    same(design["file_sha256"], saved, "artifact hashes")
    from _study import legacy_replay, read
    from _bundle import verify_files
    verify_files(publish, {"reproduce.py": legacy_replay(load_case(inbox, read), read(publish/"design.json"), True)})
    from _clinical import legacy_review
    screening = {name.partition(".")[0]: read(publish/name) for name in files[4:]}
    verify_files(publish, legacy_review(list(records.values()), read(publish/"columns.json"), read(publish/"design.json"),
                                       read(publish/"findings.json"), screening))
    same(scan_files(inbox), before, "inputs after recomputation")


def main():
    cli = argparse.ArgumentParser(description="Independently replay statistical results from the original table.")
    cli.add_argument("--inbox", type=Path, default=Path("/input"))
    cli.add_argument("--publish", type=Path, default=Path("/app/output"))
    cli.add_argument("--stage", type=Path, default=Path("/app/work"))
    args = cli.parse_args()
    try:
        verify(args.inbox.resolve(), args.publish.resolve(), args.stage.resolve())
    except (KeyError, OSError, ArithmeticError, AttributeError, ValueError, TypeError, IndexError,
            RuntimeError, csv.Error, sqlite3.Error) as problem:
        print(f"Verification failed: {problem}", file=sys.stderr)
        return 2
    print("Verified source hashes, records, core estimates, test families, report and result.")
    return 0


if __name__ == "__main__":
    from _m3 import entry
    sys.exit(entry(main, checking=True))
