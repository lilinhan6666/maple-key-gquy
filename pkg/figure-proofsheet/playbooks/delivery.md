# Contract and fallback guide

## Bind evidence

Supply the exact string or integer `case_id`. A case can declare `output_contract` as a field list, a typed field map or an object schema. Each requested key must resolve. For a closed schema include `case_id` and `status`. Reserve space for evidence and uncertainty when passing the receipt to external validators.

| Selector | Meaning |
| --- | --- |
| `figure`, `sha256` | Published PNG basename and its byte digest |
| `reviewed`, `erased` | Counts of checked occurrences and removals within the declared review scope |
| `changed_pixels` | Pixel count on the comparison grid, including tolerated variation |
| `language`, `edit_mode` | Selected language order and comparison policy |
| `warnings` | Resolution, background or minimum-font observations |
| `verified_count`, `total_labels`, `all_verified` | Passed and requested checks and whether they all passed within the declared scope |
| `text_only`, `visual_verified` | Whether visual evidence was unavailable and whether all requested readings were verified |

Use `proof_links` to map contract names to selectors, including nested lists or objects. Bind a field only once. A list of output basenames in `allowed_files` limits the publication. `required_files` must be a subset of the deliverable names and permitted by the allowlist. For an image-only restriction with its receipt, an example is

```json
{
  "allowed_files": ["corrected.png", "result.json"],
  "required_files": ["corrected.png", "result.json"],
  "figure": "string",
  "warnings": "array"
}
```

The native figure and labels_check contract publishes those two files with the receipt. Only an explicit request adds a Markdown report, CSV audit or replay script. Restricted files stay under the working directory in `evidence/`. The auditor needs both locations and validates the full inventory. For restricted replay, place a working copy of the verified launcher next to a copy of the approved PNG in a separate folder. Leave the publication unchanged.

## Sign the final image

Check the final file digest and the exact strips against the filled copy of `readback_template.json`. A hash from the native return becomes stale when compositing changes the bytes. The short dictionary and list forms may omit hashes. Keep `override_protected` scoped to one authorized replacement and confirm each repeated `keep` occurrence.

- `completed` requires full visual and label verification with an empty `blocking_defects` array for raster images. Editable SVG uses precise XML reserialization and independent comparison.
- `needs_review` preserves the full delivery and flags missing, stale or mismatched readings, text-only checks or defects. Read each `code`, `key` and `detail`. Inspect `OUTSIDE_EDIT_DRIFT`, `RETAINED_LABEL_MUTATED`, `RESIDUAL_ERASE_INK` and `ERASE_CUT_LINE` using the [verification guide](verification.md). Check both margins for wide panels with the proportional grid.
- Both valid states have `contract_valid: true` and `all_present: true`, and both publication and independent audit exit 0. The audit confirms the integrity of evidence, including any unresolved findings.
- `partial` indicates pending work or a failed contract. Resolve `output_contract_check.needs_agent_mapping` with `--finalize-values` and audit again. The native verification decision survives the update. Invalid evidence, a missing file or a hard pixel failure requires correction before publication.

## Decide how to recover

- If a correction is missing, clarify the wording and restart from inspection. Preserve the original and the approved glossary.
- If the returned image has the wrong shape or damaged features, request a correction using the source. Preserve the current revision separately.
- If an image changes after inspection, regenerate every strip and submit an updated observation worksheet.
- If a spelling, symbol or erasure is ambiguous, record the actual reading, identify the discrepancy in the label report and revise the affected region. A blanket signoff is invalid.
- If the only issue is an accepted difference in resolution, RGB variation or minimum-size typography, review the warning. These advisories do not invalidate a verified completion.
- If a published artifact fails the audit, reproduce the case in empty directories or return to the original attestation. Never edit the receipt to suppress a discrepancy.
