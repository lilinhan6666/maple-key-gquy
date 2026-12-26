# Bind and audit a cohort release

## Exact answers

Preserve every requested name and the case identifier. Keep readiness and status under toolbox control.
A list, field map, named descriptors, `fields` or `required_fields` wrapper or object schema can describe the result.
For planned analyses, use a typed descriptor with a selector or bind a custom field in `cohort_bindings`.

```json
{
  "output_contract":{"Pairs":"integer","Change":"number","Summary":"string"},
  "cohort_bindings":{"Pairs":"tests.response.n","Change":"tests.response.estimate","Summary":"report"}
}
```

Add this fragment to the example case in place of its contract. The response analysis must exist.
Other roots include `tests`, `analyses`, `exclusions`, `queries`, `columns`, `plot`, `members_file` and `reproduce`.
Use a nested selector map in a JSON file with `deliver --bindings map.json` or repeat `--bind NAME=selector`.
For descriptive cases use `primary`, `sensitivity`, `flagged`, `excluded`, `omissions`, `units`, `report` or `plot`.
For a label containing a slash, try a JSON Pointer such as `/primary/by_arm/A~1B/median`.
Verify the unit, analysis identifier and population associated with every value.

## Inventory

A planned release includes the analytic table, screening ledgers, query results and column profiles.
Review `trace.json`, `estimates.json`, `members.csv`, `exclusions.json`, `points.csv`, the SVG and the Markdown report.
The complete release also includes `result.json` and an executable `reproduce.py`.
Only `output_contract.allowed_files` narrows the public inventory. Use exact filenames and include `result.json`.
Every entry in `required_files` must be available publicly. Supporting evidence goes to `--stage` under `evidence/`.
Retain that directory with the public files and pass the same stage to the checker.

## Recovery

| Symptom | Next action |
| --- | --- |
| Database has a journal or WAL | Obtain a consistent closed snapshot from its owner and start with scan |
| Query effects denied | Use a read-only SELECT with bound parameters and explicit labels |
| Derived field unavailable | Check units, missing operands and the permitted mathematical domain |
| No eligible analysis | Resolve the population definition in the study plan before repeating the work |
| Binding fails | Verify spelling, types and selectors, then retry delivery |
| Audit detects a changed source or artifact | Preserve the disputed files and regenerate into clean directories |

Keep soft advisories with a valid analysis. An unavailable statistic can remain null only if the contract permits it.
Never use a partial receipt as evidence of completion. After a failed retry, independently verify any previous release.
Keep the raw input and toolbox runtime available when comparing the standalone replay with the published evidence.
