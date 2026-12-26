---
name: assay-cell-trace
description: Clean bioassay CSV or TSV exports with exact unit conversion, censor bounds and cell-level provenance. Use to review repeated measurements, reconcile assay batches or protect source qualifiers during standardization.
---

# Assay Cell Trace
Use this skill for individual observations or aggregate assay summaries with known units.
Read the brief, the study dictionary and any resource constraints before choosing columns.
Keep source measurements under `/input` read-only. Drafts belong in `/app/work` and deliveries in `/app/output`.

## Inspect the source files
```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" inspect
```

Review `assay_digest.md` and `assay.starter.json`. Check `columns_by_sheet` against the dictionary and choose sheets with identical repaired headings.
Save the approved plan as `/app/work/assay.json`. Confirm the measurement units and the full key for each observation.
Keep `/input/case.json` read-only. Its `case_id` and `output_contract` always take precedence.
Each command selects `--plan FILE` first, then `assay.json` in work, then `plan.json`. Objects merge recursively and lists replace whole lists.
Use `--input`, `--work` and `--output` as aliases for `--inbox`, `--stage` and `--publish`.

The plan accepts `table`, `data` or `file` for a single sheet, and `subject`, `subject_id` or `id` for a single identifier.
This example uses `serum.csv` with patient, batch, CRP and visit columns. Include the `kept` link only when the contract requests it.

```json
{
  "sheets": ["serum.csv"],
  "grain": "individual",
  "identity": ["patient"],
  "batches": ["batch"],
  "quantities": {
    "CRP": {"assume": "ng/mL", "target": "mg/L", "lod": "2"}
  },
  "missing_codes": ["NA", "-999"],
  "dedup_policy": "exact",
  "cell_links": {"kept": "counts.kept"}
}
```

## Build from the reviewed plan
```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" build
```
Each build starts from the original tables. After a plan change, repeat the build in the same work and output directories.
It runs `profile`, `sanitize`, `normalize` and `dedup` and checks the candidate against every input cell.
Keep the stage available for the audit when `output_contract.allowed_files` limits the delivery.
The contract accepts JSON Schema, named descriptors and flat filename maps. Match each requested field to the evidence.

Inspect `result.json` after building. **Only if `output_contract_check.needs_agent_mapping` is nonempty**, save a JSON object containing the remaining supported values in `/app/work/contract_values.json` and run this command.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" --finalize-values /app/work/contract_values.json
```

## Verify the release
```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" verify
```

This runs the independent `audit_cells.py` checker. Require `contract_valid`, `all_present` and `status` of `completed`.
An unmapped required field leaves the receipt pending even when the build command succeeds. Resolve missing files or invalid fields before delivery.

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
An unchanged verified release survives a failed binding retry. Consult `result.json` for custom artifact names and hashes.
