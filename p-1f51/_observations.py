import sys; sys.dont_write_bytecode = True

"""Normalize human observations without inferring them from approved wording."""
import argparse
from pathlib import Path

from _proof_inputs import unpack


def _first(row, *names):
    return next((row[name] for name in names if row.get(name) is not None), None)


def normalize(document, labels):
    root = document if isinstance(document, dict) else {}
    rows = _first(root, "entries", "checks", "labels", "rows") if root else document
    if isinstance(rows, dict):
        rows = [dict(value, key=key) if isinstance(value, dict) else {"key": key, "observed_text": value}
                for key, value in rows.items()]
    issues, indexed, invalid = [], {}, set()
    keys = [label["key"] for label in labels]
    if not isinstance(rows, list):
        rows = []
        issues.append("No readable observation list was supplied.")
    for index, row in enumerate(rows):
        if isinstance(row, str):
            row = {"observed_text": row}
        if not isinstance(row, dict):
            issues.append("Ignored a malformed observation.")
            continue
        key = _first(row, "key", "id", "label_id")
        if key is None:
            source = _first(row, "original", "source", "label")
            matches = [item["key"] for item in labels if source in (item["key"], item.get("original"))]
            key = (matches[0] if len(matches) == 1 else None) if source is not None else (
                keys[index] if index < len(keys) else None)
        if key not in keys:
            issues.append("Unmatched observation. Check label identifiers.")
            continue
        if key in indexed:
            invalid.add(key)
            issues.append(key + ": conflicting or repeated observations.")
        indexed[key] = row
    data = {"image_sha256": _first(root, "image_sha256", "figure_sha256", "candidate_sha256", "sha256"),
            "zoom": root.get("zoom"), "entries": []}
    if root.get("text_only") or root.get("visual_verified") is False:
        issues.append("The supplied record does not certify visual inspection.")
    for label in labels:
        key = label["key"]
        row = indexed.get(key, {}) if key not in invalid else {}
        detail = row.get("review")
        if isinstance(detail, dict):
            row = {**row, **detail}
        item = {"key": key, "strip_sha256": _first(row, "strip_sha256", "strip_hash")}
        if row.get("image_sha256") is not None:
            item["image_sha256"] = row["image_sha256"]
        if label.get("not_in_figure") or (row.get("not_in_figure") is True and label.get("unlocated")):
            if label.get("not_in_figure") and key not in indexed and indexed:
                item["not_in_figure"] = True
                item["_declared_absence"] = True
            else:
                item["not_in_figure"] = row.get("not_in_figure") is True
        elif label["action"] == "erase":
            item["erased"] = _first(row, "erased", "deleted", "removed", "clean") is True
        else:
            value = _first(row, "observed_text", "actual_text", "observed", "actual", "readback", "text", "lines")
            if isinstance(value, list) and all(type(line) is str for line in value):
                value = "\n".join(value)
            item["observed_text"] = value if type(value) is str else None
        if row.get("actual_text_source") in {"approved_plan", "tesseract_3x", "declared_absence",
                                             "deletion_plan_and_pixel_check", "unobserved"}:
            issues.append(key + ": automated or planned text is not a visual reading.")
        data["entries"].append(item)
    if issues:
        data["notices"] = list(dict.fromkeys(issues))
    return data


def text_review(stage, labels, language, blank):
    from _lettering import screen_readings
    warnings = []
    try:
        readings = screen_readings(stage, labels, language, warnings=warnings)
    except (ImportError, OSError, ValueError):
        readings = {}
        warnings.append("Local OCR was unavailable. Review the comparison strips.")
    return dict(blank, text_only=True, ocr=readings, notices=warnings)


def collect(opts, case, work, labels, blank):
    path = opts.review
    text_only = getattr(opts, "text_only", False)
    if path is None and not text_only:
        path = next((work/name for name in ("readback.json", "labels_check.json") if (work/name).is_file()), None)
    if path is not None:
        if not path.is_absolute() and not path.is_file():
            path = work/path
        try:
            return normalize(unpack(path), labels)
        except (ValueError, OSError, TypeError, RecursionError):
            return normalize(None, labels)
    if case.get("allow_text_only") and (text_only or case.get("_auto_text_only")):
        return text_review(work, labels, case["language"], blank)
    return normalize(None, labels)


if __name__ == "__main__":
    argparse.ArgumentParser(description="Read optional figure transcriptions.").parse_args()
