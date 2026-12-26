import sys; sys.dont_write_bytecode = True
"""Read cohort tables and reconcile patient identifiers for the cohort toolbox."""

import argparse
import csv
import hashlib
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path


_MEASUREMENT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_DB_SUFFIXES = {".db", ".db3", ".sqlite", ".sqlite3"}
_AUXILIARY = ("-shm", "-wal", "-journal")


def encoding(path):
    with path.open("rb") as stream:
        return "utf-16" if stream.read(2) in (b"\xfe\xff", b"\xff\xfe") else "utf-8-sig"


def _plain_path(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Input links and reparse points are unsupported")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError("Input must contain only regular files and directories")


def _inside(inbox, relative):
    parts = relative.split("/")
    if (any(part in ("", ".", "..") for part in parts) or "\\" in relative
            or ":" in relative or any(ord(ch) < 32 for ch in relative)):
        raise ValueError("Select a relative file using forward slashes")
    path = inbox
    _plain_path(path)
    for part in parts:
        path = path / part
        _plain_path(path)
    if not path.is_file() or inbox.resolve() not in path.resolve().parents:
        raise ValueError("The selected file must be inside the input directory")
    return path


def capture(inbox: Path) -> dict:
    """Hash every file, including instructions and any non-tabular material."""
    result = {}
    pending = [inbox]
    while pending:
        item = pending.pop()
        _plain_path(item)
        if item.is_dir():
            pending.extend(sorted(item.iterdir(), reverse=True))
            continue
        for suffix in _AUXILIARY:
            if item.name.lower().endswith(suffix) and item.name[:-len(suffix)]:
                if item.with_name(item.name[:-len(suffix)]).is_file():
                    raise ValueError("Supply a closed SQLite snapshot without sidecars")
        digest = hashlib.sha256()
        with item.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        result[item.relative_to(inbox).as_posix()] = digest.hexdigest()
    return result


def _is_database(path):
    if path.suffix.lower() in _DB_SUFFIXES:
        return True
    with path.open("rb") as stream:
        return stream.read(16) == b"SQLite format 3\x00"


@contextmanager
def _database(path):
    # Immutable mode avoids creation of shared memory files even on a WAL-mode
    # snapshot. Never use it to bypass a live journal with pending changes.
    if any(path.with_name(path.name + tail).exists() for tail in _AUXILIARY):
        raise ValueError("SQLite input is not a standalone snapshot")
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        from _study import guard
        guard(db, path)
        tables = [row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND lower(substr(name,1,7)) <> 'sqlite_' ORDER BY name"
        )]
        yield db, tables


def _quoted(table):
    return '"' + table.replace('"', '""') + '"'


def _check_names(headings):
    if not headings or not all(name.strip() for name in headings):
        raise ValueError("A table needs a nonempty name for every column")
    if len(set(headings)) != len(headings):
        raise ValueError("Duplicate column name")
    return headings


def _uniform(reader, width):
    for record, row in enumerate(reader, 2):
        if len(row) != width:
            raise ValueError(f"Unexpected number of cells in CSV record {record}")
        yield row


@contextmanager
def _sheet(inbox, selector):
    name, delimiter, table = selector.partition("::")
    path = _inside(inbox, name)
    if delimiter:
        if not table or not _is_database(path):
            raise ValueError("Expected a database file followed by :: and its table")
        with _database(path) as (db, available):
            if table not in available:
                raise ValueError("The selected SQLite table was not found")
            cursor = db.execute("SELECT * FROM " + _quoted(table))
            yield _check_names([item[0] for item in cursor.description]), cursor
    elif path.suffix.lower() == ".csv":
        with path.open("r", encoding=encoding(path), newline="") as stream:
            reader = csv.reader(stream, strict=True)
            names = _check_names(next(reader, []))
            yield names, _uniform(reader, len(names))
    else:
        raise ValueError("Select a CSV or use database::table")


def explore(inbox: Path, digests: dict) -> dict:
    """Index source dimensions without copying participant data into the index."""
    index = {}
    for name in sorted(digests):
        path = _inside(inbox, name)
        if path.suffix.lower() == ".csv":
            with _sheet(inbox, name) as (fields, rows):
                index[name] = {"headings": fields, "records": sum(1 for _ in rows)}
        elif _is_database(path):
            with _database(path) as (db, available):
                for table in available:
                    target = _quoted(table)
                    schema = db.execute("SELECT * FROM " + target + " LIMIT 0")
                    fields = _check_names([col[0] for col in schema.description])
                    length = db.execute("SELECT COUNT(*) FROM " + target).fetchone()[0]
                    index[name + "::" + table] = {"headings": fields, "records": length}
    return index


def _as_measurement(text):
    if len(text) > 100 or not _MEASUREMENT.fullmatch(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if number.is_finite() and abs(number.as_tuple().exponent) <= 100:
        return number
    return None


def _cell(value):
    if isinstance(value, bytes):
        raise ValueError("The selected column contains a binary value")
    return "" if value is None else str(value).strip()


def _keyed(inbox, selector, fields, is_roster):
    keyed = {}
    with _sheet(inbox, selector) as (headings, rows):
        locations = [headings.index(field) for field in fields]
        for row in rows:
            code, *payload = (_cell(row[pos]) for pos in locations)
            if not code or code in keyed:
                raise ValueError(f"Missing or repeated participant identifier in {selector}")
            for label in (code, payload[0]) if is_roster else (code,):
                if any(ord(ch) < 32 for ch in label):
                    raise ValueError("Control character in participant identifier or arm")
            keyed[code] = payload
    return keyed


def _verified(inbox, source, copies, fields, is_roster):
    original = _keyed(inbox, source, fields, is_roster)
    for other in copies:
        check = _keyed(inbox, other, fields, is_roster)
        if check.keys() != original.keys():
            raise ValueError(f"Mirror identifier mismatch in {other}")
        for code, entry in original.items():
            candidate = check[code]
            if entry == candidate:
                continue
            if not is_roster and entry[1:] == candidate[1:]:
                number = _as_measurement(entry[0])
                if number is not None and number == _as_measurement(candidate[0]):
                    continue
            raise ValueError(f"Mirror value mismatch in {other}")
    return original


def reconcile(inbox: Path, plan: dict) -> tuple:
    """Return one disposition per identifier across both declared populations."""
    roster = _verified(inbox, plan["roster"], plan["roster_copy"],
                       [plan["key"], plan["arm"]], True)
    fields = [plan["assay_key"], plan["value"]]
    if plan["qc"] is not None:
        fields.append(plan["qc"])
    readings = _verified(inbox, plan["readings"], plan["mirror"], fields, False)
    bounds = []
    for side in ("floor", "ceiling"):
        limit = plan[side]
        bound = None if limit is None else _as_measurement(limit)
        if limit is not None and bound is None:
            raise ValueError(f"Invalid {side} for the measurement")
        bounds.append(bound)
    low, high = bounds
    if low is not None and high is not None and low > high:
        raise ValueError("Measurement floor exceeds ceiling")

    kept, omitted = [], []
    for code in sorted(roster.keys() | readings.keys()):
        if code not in roster:
            reason = "no_roster"
        elif code not in readings:
            reason = "no_reading"
        elif not roster[code][0]:
            reason = "empty_arm"
        elif plan["qc"] is not None and readings[code][1] != plan["accept"]:
            reason = "qc_rejected"
        else:
            text = readings[code][0]
            number = _as_measurement(text)
            if number is None:
                reason = "invalid_reading"
            elif low is not None and number < low:
                reason = "below_floor"
            elif high is not None and number > high:
                reason = "above_ceiling"
            else:
                kept.append({"participant": code, "arm_label": roster[code][0], "reading": text})
                continue
        omitted.append({"participant": code, "why": reason})
    return kept, omitted


if __name__ == "__main__":
    argparse.ArgumentParser(description="Input helpers for cohort.py scan and join-clean.").print_help()
