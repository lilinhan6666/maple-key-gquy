---
name: assay-cell-trace
description: Clean bioassay CSV or TSV exports with exact unit conversion, censor bounds and cell-level provenance. Use to review repeated measurements, reconcile assay batches or protect source qualifiers during standardization.
---

# Assay Cell Trace
Use this skill for individual observations or aggregate assay summaries with known units.
Read the brief, the study dictionary and any resource constraints before choosing columns.
Keep source measurements under `/input` read-only. Drafts belong in `/app/work` and deliveries in `/app/output`.
Reserve time for independent replay within the 64-call and 900-second budget.
The standard workflow uses four producer calls and one independent audit. Python 3.9+ is sufficient.

## Minimal case
Place this `case.json` beside `task.md` and a `serum.csv` with patient, batch, CRP and visit columns.
The example assigns a detection limit of 2 ng/mL and retains every measured zero.

```json
{
  "case_id": "SERUM-42",
  "sheets": ["serum.csv"],
  "grain": "individual",
  "identity": ["patient"],
  "batches": ["batch"],
  "quantities": {
    "CRP": {"assume": "ng/mL", "target": "mg/L", "lod": "2"}
  },
  "missing_codes": ["NA", "-999"],
  "dedup_policy": "exact",
  "output_contract": {"kept": "integer", "warnings": "array"},
  "cell_links": {"kept": "counts.kept"}
}
```

## Command Reference Table

| Step | Decision | Evidence |
| --- | --- | --- |
| `profile` | Confirm grain, sheets, column order and identifier roles | `overview.json` |
| `sanitize` | Reconcile raw text with each logged repair | `scrubbed_rows.json` |
| `normalize` | Check units, spread scaling and censor directions | `measured_rows.json` |
| `dedup` | Apply the selected policy and audit candidate files | Report, tables, ledgers and receipt |
| Independent audit | Replay source coordinates and dispositions from disk | Exit code and verified totals |

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" inspect
python3 -B "$TOOLBOX/clean_grid.py" profile
python3 -B "$TOOLBOX/clean_grid.py" sanitize
python3 -B "$TOOLBOX/clean_grid.py" normalize
python3 -B "$TOOLBOX/clean_grid.py" dedup
python3 -B "$TOOLBOX/audit_cells.py" --stage /app/work
```
Use `--inbox`, `--stage` and `--publish` with separate roots for local runs. See [USAGE.md](USAGE.md).
Keep the stage available to the auditor when `output_contract.allowed_files` limits the delivery.

## Scientific decisions

- Accept UTF-8 or BOM-marked UTF-16 sheets. Quoted multiline cells count as one logical record.
- Review logged BOM, mojibake, zero-width and fullwidth repairs. Keep identifiers as text with leading zeros.
- Each measurement has an observed, missing, not_detected, censored or invalid class plus its detailed state.
- Protect a numeric zero even if `missing_codes` includes zero. Set `allow_zero_missing` only on explicit authority.
- Set `lod`, `loq` or `uloq` in the measurement rule when supplied. Explicit units override `assume`.
- Read `CRP_bound` and `CRP__direction` together. Without a known threshold the bound remains blank.
- Retain closed intervals as two endpoints. Never replace an interval or censored value with its midpoint.
- Check unit case and powers. A power reading may use `1.20×10⁻³ mW` and surface density may use `cm⁻²`.
- Temperature offsets affect central readings, endpoints and limits. Apply only the scale factor to ± spreads.
- Leave ambiguous date text verbatim. Examine `AMBIGUOUS_DATE` and `SOFT_RANGE` warnings before downstream use.
- Choose `aggregate` for group summaries. Avoid treating supplied summary rows as independent participant data.
Use `exact` to collapse equivalent rows and hold contradictory groups. Use `hold` to review every repeated key.
Use `most_complete` for the most informative record, retaining all tied disagreements for review.
Use `authority` only with a declared source ranking. Missing key components always prevent merging.
Verify the choices against [domain checks](playbooks/domain.md) and [delivery rules](playbooks/contract.md).

## Failure decisions

| Observation | Action | Outcome |
| --- | --- | --- |
| Ambiguous date or soft range flag | Preserve the reading and review the warning | Complete after audit |
| Incompatible cell suffix or invalid numeric token | Retain source text and its state without imputation | Complete after audit |
| Missing sheet, mismatched headers or impossible unit rule | Correct the declaration and repeat the affected stage | Exit 2 |
| Changed prerequisite or altered ledger | Restore the source and regenerate affected stages | Exit 2 |
| Unknown binding or contradictory file rule | Resolve the contract before publishing | Exit 2 |

## Pre-Delivery Audit Gate

1. Read `report.md` and reconcile source records with kept, conflict, duplicate and superseded counts.
2. Compare `row_audit.csv` with `accepted.csv` and `conflicts.csv` for each lot and participant.
3. Inspect `state_audit.csv` and `coordinates.jsonl` for zeros, censored observations and retained qualifiers.
4. Review `missing.json`, `duplicates.json`, `mismatches.json` and `outliers.json`. Confirm each requested field, the exact case ID, `all_present`, provenance and uncertainty in `result.json`.
5. Require the independent audit to exit zero. Review warnings even when the release is complete.
6. Keep `lineage.json` and the standalone `reproduce.py` with the evidence for a fresh run from unchanged inputs.
The initial result stays partial until verification. An unchanged verified release survives a failed binding retry.

## Finalize mapped values
Read `output_contract_check.needs_agent_mapping` in `result.json` after the build.
For missing keys, save the computed values as a JSON object in the work area, then rerun verification.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" --finalize-values /app/work/contract_values.json
python3 -B "$TOOLBOX/audit_cells.py" --stage /app/work
```
Confirm `contract_valid`, `status` of `completed`, source hashes, artifacts and any advisory warnings.
