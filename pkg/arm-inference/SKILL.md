---
name: arm-inference
description: Analyze prespecified treatment contrasts, within-subject changes, correlations and regression estimates in bioassay data. Use for traceable study membership, adjusted probabilities, duplicate sensitivity and independent statistical replay.
---

# Arm Inference

Read the protocol, data dictionary and any resource constraints before selecting levels, units or tests.
Keep `/input` read-only. Save drafts in `/app/work` and the audited result in `/app/output`.
Use Python 3.9+ with NumPy and SciPy for the prespecified analyses below.

## Inspect, plan, build and verify

```sh
python3 -B /skills/weekly-skill/infer.py inspect
```

Review `analysis_digest.md` and `analysis.starter.json` in work. Check `available_columns` for exact headings and table names.
Save the reviewed plan as `/app/work/analysis.json`. The source manifest controls `case_id` and `output_contract`.
Use `trial_table` (aliases `table`, `data`, `file`) and `subject` (aliases `subject_id`, `id`).
This example assumes a wide serum table and two requested fields named `pairs` and `association_r`. Adapt the links to the contract.

```json
{
  "trial_table": "serum.csv",
  "subject": "patient",
  "derive": {"change": "after_mg_L - before_mg_L"},
  "analyses": [
    {"analysis_id":"paired", "method":"paired_t", "family":"serum",
     "before":"before_mg_L", "after":"after_mg_L"},
    {"analysis_id":"association", "method":"pearson", "family":"serum",
     "x":"dose_mg", "y":"change"}
  ],
  "field_links": {"pairs":"tests.paired.n", "association_r":"tests.association.estimate"}
}
```

```sh
python3 -B /skills/weekly-skill/infer.py build
```

Read `/app/output/result.json`. If `output_contract_check.needs_agent_mapping` lists fields, save just those reviewed answers in
`/app/work/contract_values.json` as a JSON object and run the following command. Leave computed values unchanged.

```sh
python3 -B /skills/weekly-skill/infer.py --finalize-values /app/work/contract_values.json
```

Verify the published files after every build or mapping.

```sh
python3 -B /skills/weekly-skill/infer.py verify
```

The independent auditor is also available directly.

```sh
python3 -B /skills/weekly-skill/recompute_check.py --stage /app/work
```

For other locations, use `--input`/`--inbox`, `--work`/`--stage`, `--output`/`--publish`.
Each command uses `--plan FILE`, then work's `analysis.json`, then `plan.json`. Objects merge recursively and lists replace whole lists.
Rerun `build` after plan changes. The individual `inspect-cols`, `run-tests` and `make-report` stages remain available for diagnosis.

## Select a study design

Give each item in `analyses` a unique `analysis_id`. Prespecify the comparison and correction family.
Use `trial_table` for a CSV, TSV or closed SQLite snapshot with an ordinary table name.
Use `sql` or named `sql_queries` for read-only SELECT, WITH or allowlisted schema PRAGMA queries.
Review `missing.json`, `duplicates.json`, `outliers.json` and `mismatches.json` before using derived measures.
Use `derive` only for arithmetic on existing columns. Empty or undefined measurements stay missing.
With no planned tests, explicitly choose `mode` of `exploratory` for descriptive summaries.
Use `column_roles` for numeric and categorical fields. Review every undeclared two-to-six-level integer predictor.

| Method | Fields and interpretation |
| --- | --- |
| `describe`, `auto` | Supply the design and review the summary or automatically chosen method |
| `welch_t`, `student_t`, `mann_whitney` | Set `group`, ordered `levels` and `outcome` for two arms |
| `anova`, `welch_anova`, `kruskal` | Give all levels and review Holm-adjusted pairwise comparisons |
| `paired_t`, `wilcoxon` | Name `before` and `after` or specify two ordered visits and their outcome |
| `pearson`, `spearman` | Supply `x` and `y`. Check pairwise n and the Fisher-z interval when available |
| `ols` | Give `outcome` and ordered `predictors`. The first slope is primary. Check HC3 and influence |
| `fisher`, `chi_square` | Set a binary `event` for risks. Omit it for an r by c chi-square table with Cramér’s V |

Compare paired differences only among complete subjects. Visit-specific summaries can have different denominators.
Exact repeated records enter a separate sensitivity fit for eligible unpaired methods. Never pair by row order.
Review the [domain rules](playbooks/domain.md) before interpreting contrasts and [contract guide](playbooks/contract.md) before binding fields.

## Failure handling
| Finding | Action |
| --- | --- |
| Sparse cells, undefined change or unusual readings | Inspect warnings, test used and exclusions |
| Repeated integer predictor levels | Confirm encoding with the study dictionary |
| Missing field, changed source or checkpoint mismatch | Reconcile the source, rebuild and verify the evidence |

## Pre-Delivery Audit Gate
1. Compare `raw_snapshot.csv`, `cleaned.csv` and `row_quality.csv`. Blanks stay missing and zeros remain measured.
2. Check `descriptives.csv`, `posthoc.csv`, `assumptions.json` and `analysis_evidence.json` against the input.
3. Compare counts and plotted members in `figures/overview.svg`, `comparison.svg` and `members.csv`.
4. Confirm the requested filenames, status `completed`, `contract_valid` true and independent verification. Review every warning.
