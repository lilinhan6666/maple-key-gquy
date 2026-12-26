# Delivery and recovery

## Inspect the requested fields

Use a result field map, a list, a `fields` or `required_fields` wrapper, or an object schema with `properties` and `required`.
A custom field in `cell_links` points to evidence such as `counts.kept`, `counts.superseded` or `states.CRP.observed`.
Use JSON pointers for unusual names. For example, `/states/CRP~1serum/observed` selects a column containing a slash.
A selector may also be an array or an object of selectors. Do not embed a literal result in place of a selector.

The receipt includes `case_id`, `status`, `all_present`, `provenance` and `uncertainty`.
Ask for `warnings` explicitly when an empty list must appear. Nonempty advisories are retained in lineage and the report.
The producer also writes nonempty advisories to open receipts, and to closed outputs when requested.

## Locate the evidence

| Name | Purpose |
| --- | --- |
| `accepted.csv` | Kept records and incomplete keys that could not be merged |
| `conflicts.csv` | Groups that require a decision |
| `coordinates.jsonl` | One raw and normalized record per original data cell |
| `row_audit.csv` | Composite key, disposition and selected source row for each input record |
| `state_audit.csv` | Counts by quantity, class and detailed state before deduplication |
| `report.md` | Human-readable record totals, measurement counts and advisory table |
| `lineage.json` | Original hashes, header repairs, recipe, field bindings and warnings |
| `reproduce.py` | Standalone replay runner with the producer, checker and recorded declarations |
| `result.json` | Contract fields and checked publication state |

File selectors use the filename without its extension, for example `report` or `row_audit`.
A contract such as `{"allowed_files":["accepted.csv","result.json"],"fields":{"counts":"object"}}` limits publication.
The seven remaining files go under the stage's `evidence` directory. Retain it for independent replay.
A restricted file selector beginning with `stage/evidence/` is relative to the chosen work root after removing `stage/`.

## Resolve exceptions

A new case starts partial. Verify its identifier and read the first error before rerunning any stage.
An input change requires a fresh profile. Changes to units require normalization and a new partition.
After a mapping mistake, repeat the final step on intact evidence. Verify all receipts from disk.
Only execute a reproduced script from trusted material after the installed independent checker accepts its contents.
Use a new work and publication pair for a different file restriction or changed case ID.
