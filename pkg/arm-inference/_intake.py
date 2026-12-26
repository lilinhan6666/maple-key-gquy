import sys; sys.dont_write_bytecode = True

import argparse
import csv
import hashlib
import math
import re
import sqlite3
import stat
import statistics
from contextlib import closing
from decimal import Decimal
from fractions import Fraction


def fingerprint(root):
    found = {}
    todo = [root]
    while todo:
        entry = todo.pop()
        meta = entry.lstat()
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 1024:
            raise ValueError("Input links are unsupported")
        if entry.is_dir():
            todo.extend(entry.iterdir())
            continue
        if not stat.S_ISREG(meta.st_mode):
            raise ValueError("Expected ordinary input files")
        digest = hashlib.sha256()
        with entry.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        found[entry.relative_to(root).as_posix()] = digest.hexdigest()
    return dict(sorted(found.items()))


def _database(path, name):
    if any(path.with_name(path.name + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        raise ValueError("Use a closed SQLite snapshot without active sidecar files")
    url = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(url, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        from _study import guard
        guard(db, path)
        if name.lower().startswith("sqlite_") or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone():
            raise ValueError("Unknown SQLite table")
        cur = db.execute('SELECT * FROM "' + name.replace('"', '""') + '"')
        return [column[0] for column in cur.description], cur.fetchall()


def encoding(path):
    with path.open("rb") as stream:
        return "utf-16" if stream.read(2) in (b"\xfe\xff", b"\xff\xfe") else "utf-8-sig"


def canonical_fields(options):
    """Resolve each plan layer before merging, so an alias can override a default."""
    normalized = options.copy()
    for field, aliases in (("trial_table", ("table", "data", "file", "source")),
                           ("subject", ("subject_key", "subject_id", "id"))):
        for key in aliases:
            if isinstance(options.get(key), str) and options[key].strip():
                normalized.setdefault(field, options[key])
    for key in ("trial_table", "database"):
        if isinstance(normalized.get(key), str):
            normalized[key] = normalized[key].removeprefix("/input/")
    return normalized


def suggest_tables(local, starter, warnings):
    """Read headers only. Never choose a test or guess which of several tables is primary."""
    columns = {}
    for filename, path in local.items():
        suffix = path.suffix.lower()
        try:
            if suffix in (".csv", ".tsv"):
                with path.open(encoding=encoding(path), newline="") as stream:
                    header = next(csv.reader(stream, delimiter="\t" if suffix == ".tsv" else ",", strict=True), [])
                if not header or any(not c.strip() for c in header) or len(set(header)) != len(header):
                    raise ValueError("Review missing or repeated headings")
                columns[filename] = header
            elif suffix in (".sqlite", ".sqlite3", ".db"):
                if any(filename + s in local for s in ("-journal", "-wal", "-shm")):
                    raise ValueError("SQLite sidecar present")
                from _study import guard
                with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
                    db.execute("PRAGMA query_only=ON")
                    db.execute("PRAGMA trusted_schema=OFF")
                    guard(db, path)
                    for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
                        if table.lower().startswith("sqlite_"):
                            continue
                        query = 'SELECT * FROM "' + table.replace('"', '""') + '" LIMIT 0'
                        columns[filename+"::"+table] = [c[0] for c in db.execute(query).description]
        except (ValueError, OSError, csv.Error, sqlite3.Error) as error:
            warnings.append(filename + ": " + str(error))
    starter["available_columns"] = columns
    if not any(k in starter for k in ("trial_table", "sql", "sql_queries", "join", "roster")):
        if len(columns) == 1:
            starter["trial_table"] = next(iter(columns))
        elif columns:
            warnings.append("Select a trial_table, named query or join using available_columns.")
    table = starter.get("trial_table")
    header = columns.get(table, []) if isinstance(table, str) else []
    candidates = [c for c in header if re.fullmatch(
        r"(subject|participant|patient|donor|person)([ _-]?id)?|pid|id", c, re.I)]
    if len(candidates) == 1:
        starter.setdefault("subject", candidates[0])
    return columns


def read_table(root, selector, seals):
    filename, separator, table = selector.partition("::")
    if filename not in seals or re.search(r"[:\\\x00-\x1f]", filename):
        raise ValueError("Use the exact relative file name from the input directory")
    path = root / filename
    if separator:
        columns, rows = _database(path, table)
    elif path.suffix.lower() in (".csv", ".tsv"):
        with path.open("r", encoding=encoding(path), newline="") as stream:
            reader = csv.reader(stream, delimiter="\t" if path.suffix.lower() == ".tsv" else ",", strict=True)
            columns, rows = next(reader, []), list(reader)
    else:
        raise ValueError("Specify a CSV, TSV or a SQLite file followed by :: and its table name")
    if not columns or len(columns) != len(set(columns)) or any(
        not name.strip() or any(ord(c) < 32 for c in name) for name in columns
    ):
        raise ValueError("Use distinct, nonempty column names")
    records = []
    for i, row in enumerate(rows, 1):
        if len(row) != len(columns) or any(isinstance(v, bytes) for v in row):
            raise ValueError(f"Invalid cell count or binary content in record {i}")
        records.append(dict(zip(columns, ("" if v is None else str(v).strip() for v in row))))
    if not records:
        raise ValueError("The selected table has no data records")
    return records


def _numeric(raw):
    return bool(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", raw)
                and math.isfinite(float(raw)))


def _inspect(values, name):
    present = [(i, value) for i, value in enumerate(values, 1) if value]
    numeric = [(i, value) for i, value in present if _numeric(value)]
    distinct = len({v for _, v in present})
    role = "empty" if not present else "text"
    tails = []
    codes = []
    if numeric:
        numbers = [(i, Fraction(str(float(value)))) for i, value in numeric]
        if len(numbers) >= 4:
            low, _, high = statistics.quantiles([n for _, n in numbers], method="inclusive")
            distance = (high - low) * Fraction(3, 2)
            tails = [i for i, n in numbers if n < low - distance or n > high + distance]
        role = "quantitative" if len(numeric) == len(present) else "mixed"
        hints = re.search(r"arm|group|treat|strat|code|cohort|sex", name, re.I)
        integers = all(Decimal(s) == Decimal(s).to_integral_value() for _, s in numeric)
        if (len(numeric) == len(present) and integers and 2 <= distinct <= 12
                and (hints or distinct <= len(numeric) // 2)):
            role = "coded_group"
            codes = sorted({s for _, s in numeric})
    return {"role": role, "distinct": distinct, "codes": codes,
            "blank": [i for i, v in enumerate(values, 1) if not v],
            "nonnumeric": [i for i, v in present if not _numeric(v)], "tails": tails}


def characterize(records):
    return {"record_count": len(records),
            "headings": {col: _inspect([r[col] for r in records], col) for col in records[0]}}


def ledgers(records, profile):
    """Keep independently reviewable source coordinates before any test-specific filtering."""
    flags = {name: [] for name in ("missing", "duplicates", "outliers", "mismatches")}
    seen = {}
    for index, row in enumerate(records, 1):
        key = tuple(row.values())
        if key in seen:
            flags["duplicates"].append({"record": index, "first_record": seen[key]})
        else:
            seen[key] = index
    for column, field in profile["headings"].items():
        for label, indices in (("missing", field["blank"]), ("outliers", field["tails"]),
                               ("mismatches", field["nonnumeric"] if field["role"] == "mixed" else [])):
            flags[label].extend({"record": pos, "column": column, "value": records[pos-1][column]}
                                for pos in indices)
    return {name + ".json": entries for name, entries in flags.items()}


def validate_questions(questions, headings):
    if not isinstance(questions, list) or not questions:
        raise ValueError("Declare a nonempty list of hypotheses before testing")
    seen = set()
    for item in questions:
        if not isinstance(item, dict):
            raise ValueError("Each hypothesis must be an object")
        shared = {"tag", "method", "family", "response"}
        mode = item.get("method")
        if mode not in ("anova", "welch", "kruskal", "mwu", "fisher", "ols"):
            raise ValueError(f"Unknown test {mode!r}")
        keys = shared | ({"covariates"} if mode == "ols" else {"arm", "levels"})
        if mode == "fisher":
            keys.add("event")
        if not keys <= item.keys():
            raise ValueError(f"Expected these fields for {mode}: {sorted(keys)}")
        for k in keys - {"levels", "covariates"}:
            value = item[k]
            if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
                raise ValueError(f"Invalid {k} in hypothesis")
        if item["tag"] in seen:
            raise ValueError("Repeated hypothesis tag")
        seen.add(item["tag"])
        terms = item["covariates" if mode == "ols" else "levels"]
        if (not isinstance(terms, list) or not terms
                or not all(isinstance(x, str) and x.strip() and all(ord(c) >= 32 for c in x) for x in terms)
                or len(terms) != len(set(terms))):
            raise ValueError("Supply distinct nonempty string labels or predictors")
        if mode == "ols":
            if "(intercept)" in terms:
                raise ValueError("The intercept is supplied automatically")
            columns = terms + [item["response"]]
        else:
            if len(terms) < 2 or (mode in ("mwu", "fisher") and len(terms) != 2):
                raise ValueError("Incorrect arm count for the declared test")
            columns = [item["arm"], item["response"]]
        if len(columns) != len(set(columns)) or not set(columns) <= set(headings):
            raise ValueError("Check column names and distinct response, group and predictor roles")


if __name__ == "__main__":
    argparse.ArgumentParser(description="Table readers used by infer.py inspect-cols.").print_help()
