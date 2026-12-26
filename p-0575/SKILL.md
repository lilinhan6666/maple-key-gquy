---
name: cohort-ledger
description: Reconcile bioassay rosters, measurements and SQLite exports, derive endpoints, run prespecified statistical analyses and audit every denominator against raw participant records. Use for cohort reports, paired visits, arm comparisons and evidence-backed plots.
---

# Cohort Ledger
Start with the observation unit, endpoint, units, visit order and analysis population in the study plan.
Use the planned analyses below for inference or the descriptive reconciliation in [USAGE.md](USAGE.md).
Keep original inputs in `/input`, checkpoints in `/app/work` and the audited release in `/app/output`.
Budget 64 calls and 900 seconds. Reserve at least six calls for the five stages and final verification.
Use Python 3.9+ with NumPy and SciPy for inference. The descriptive reconciliation runs on the standard library.

## Example work plan
```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/cohort.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/cohort.py" inspect
```

Review `cohort_digest.md` and `cohort.starter.json`. Save the approved plan as `/app/work/cohort.json` before building and verifying.
Keep `/input/case.json` read-only. Its `case_id` and `output_contract` always take precedence.
Each command selects `--plan FILE` first, then `cohort.json` in work, then `plan.json`. Objects merge recursively and lists replace whole lists.
Use `--input`, `--work` and `--output` as aliases for `--inbox`, `--stage` and `--publish`.

The example uses `serum.csv` with columns `patient,pre,post,dose`.
Use one record per patient with pre-dose and follow-up concentrations measured in the same units.

```json
{
  "trial_table": "serum.csv",
  "subject": "patient",
  "derive": {"change": "post - pre"},
  "analyses": [
    {"analysis_id":"response", "method":"paired_t", "before":"pre", "after":"post"},
    {"analysis_id":"exposure", "method":"spearman", "x":"dose", "y":"change"}
  ]
}
```

## Command Reference Table
| Operation | Decision | Evidence |
| --- | --- | --- |
| `scan` | Check the task, source files and case identifier | `intake_index.json` and partial receipt |
| `join-clean` | Validate keys, exports, quality rules and derived columns | Frozen records, column profiles and query results |
| `analyze` | Compute estimates on eligible subjects for each question | `estimates.json` and `exclusions.json` |
| `plot` | Map each marker to an included subject and analysis | `points.csv` and `comparison.svg` |
| `deliver` | Resolve requested fields and verify the candidate | `comparison.md`, `trace.json`, `reproduce.py` and `result.json` |
| Independent audit | Reopen original sources and compare published evidence | Exit code and diagnostic |

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/cohort.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/cohort.py" scan
python3 -B "$TOOLBOX/cohort.py" join-clean
python3 -B "$TOOLBOX/cohort.py" analyze
python3 -B "$TOOLBOX/cohort.py" plot
python3 -B "$TOOLBOX/cohort.py" deliver
python3 -B "$TOOLBOX/audit_delivery.py" --stage /app/work
```
Review `task.md`, the dictionary, requested fields and any resource constraints before fixing selectors.

## Choose the analysis
- Specify `join` to align a roster and readings. Set `cardinality` to `1:1`, `1:m` or `m:1` and verify the unique side.
- Select closed SQLite tables or name read-only `sql_queries`. Inspect each result before applying `derive`.
- Give each plan a unique `analysis_id`. Choose its `family` and the ordered group levels in advance.
- Use `describe` for a quantitative endpoint and `welch_t`, `student_t` or `mann_whitney` for two groups.
- For multiple arms, choose `anova`, `welch_anova` or `kruskal` and review Holm-adjusted post hoc contrasts.
- Use `paired_t` or `wilcoxon` with a subject key. Report after minus before on complete pairs.
- Use `pearson` or `spearman` for association. Inspect ties and the available Fisher-z interval.
- For `ols`, review HC3 uncertainty, Cook's distance above 4/n, the sensitivity refit and RESET-2.
- For `fisher` or `chi_square`, declare the event. Review sparse cells, the odds ratio and risk difference.
Pair by subject and define `observation_key` for visit-level estimates. Verify the SVG and PNG plots.
Bind `{{metric_key}}` through `report_metrics` in a supplied `report_template.md`.
Track each denominator through `members.csv`, the exclusions ledger and the corresponding plotted points.
Bind custom answers using `cohort_bindings`, `--bind` or `--bindings` as described in the [contract guide](playbooks/contract.md).

## Failure handling

| Observation | Action |
| --- | --- |
| Missing source, WAL or conflicting mirror | Get a closed, consistent export and rescan |
| Repeated join key or ambiguous visit | Resolve the observation unit before matching |
| Changed checkpoint, numerical discrepancy or wrong marker | Rebuild from the original files and audit again |
| Empty population or invalid binding | Correct eligibility or the contract mapping before release |
| Soft warning with a valid estimate | Retain the warning and the completed result |

## Pre-Delivery Audit Gate

1. Confirm the subject key, direction of change, unit, group order and adjustment families against the plan.
2. Check that every analysis uses its own exclusions, member list and plot coordinates.
3. Require an independent audit exit of zero, exact `case_id`, `status` of `completed` and true `all_present`.
4. Inspect the Markdown tables and SVG. Distinguish a sensitivity comparison from the primary finding.
5. Keep all evidence by default. Under an explicit file restriction retain supporting files in `work/evidence`.

## Finalize mapped values
Read `output_contract_check.needs_agent_mapping` in `result.json` after the build.
For missing keys, save the computed values as a JSON object in the work area, then rerun verification.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/cohort.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/cohort.py" --finalize-values /app/work/contract_values.json
python3 -B "$TOOLBOX/audit_delivery.py" --stage /app/work
```
Confirm `contract_valid`, `status` of `completed`, source hashes, artifacts and any advisory warnings.
