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

The native figure and labels_check contract publishes those two files with the receipt. Other releases also carry a Markdown report, a CSV label audit and a portable replay script. Restricted files stay under the working directory in `evidence/`. The auditor needs both locations and validates the full inventory. For restricted replay, place a working copy of the verified launcher next to a copy of the approved PNG in a separate folder. Leave the publication unchanged.

## Decide how to recover

- If a correction is missing, clarify the wording and restart from inspection. Preserve the original and the approved glossary.
- If the returned image has the wrong shape or damaged features, request a correction using the source. Preserve the current revision separately.
- If an image changes after inspection, regenerate every strip and submit an updated observation worksheet.
- If a spelling, symbol or erasure is ambiguous, record the actual reading, identify the discrepancy in the label report and revise the affected region. A blanket signoff is invalid.
- If the only issue is an accepted difference in resolution, RGB variation or minimum-size typography, review the warning. These advisories do not invalidate a verified completion.
- If a published artifact fails the audit, reproduce the case in empty directories or return to the original attestation. Never edit the receipt to suppress a discrepancy.
