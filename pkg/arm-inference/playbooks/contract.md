# Verify and reproduce the release

## Map fields before publication

Give each requested field a matching evidence name or declare a selector under `field_links`.
The expanded path supports `tests.<analysis_id>` or `results.<analysis_id>` for one result.
For example, `tests.paired.n` selects a complete-pair count and `tests.association.ci95` selects its interval.
Use `/analyses/0/members` for the first analysis's participant keys. Array positions are zero-based.
An object or array of selectors can populate a nested result. Preserve an unavailable quantity as null when the schema permits it.
For a single expanded analysis, top-level names such as `n` or `estimate` can bind directly.

For legacy results, choose per-tag selectors such as `tests.crp.groups.1.n` and `tests.crp.p_holm`.
Both interfaces expose `report`, `protocol` and `results_file` as evidence names.
Verify the case identifier without changing its type. Reserved readiness and provenance fields come from the tool.

## Check the inventory

Both paths generate `columns.json`, `missing.json`, `duplicates.json`, `outliers.json`, `mismatches.json`,
`design.json`, `findings.json`, `interpretation.md`, `result.json` and `reproduce.py`.
Expanded cases additionally generate `queries.json`, `analytic.csv`, `members.csv`, `exclusions.json`,
`points.csv` and `comparison.svg`. Membership and graphic rows are specific to each analysis.

An unrestricted contract publishes all applicable files. To restrict delivery, list basenames in `allowed_files`,
including `result.json`. Use `required_files` to identify mandatory artifacts. A required file must also be allowed.
Other evidence stays under the original work root in `evidence/` and remains subject to verification.
Use the same `--stage` on the external check. Keep a separate work and publication directory for each policy.

## Recover from discrepancies

Inspect warnings for undefined derivations, insufficient variance and unavailable estimates.
If a source or study definition changes, repeat inspection before fitting. Never edit a result manually to match an expectation.
When the issue is a missing selector, correct the binding and run the report step again on verified evidence.
Run a trusted, verified copy of the published replay program with the original inbox and fresh empty destination paths.
Check the new report and result against the source study before sharing.
