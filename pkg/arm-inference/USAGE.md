# Run Arm Inference

## Installation and layout

Use Python 3.9+. Keep the complete package, with all Python modules in its root.
Install NumPy and SciPy in the environment that will run and verify the `analyses` protocol.
Use an approved local distribution when network access is unavailable. No connection is needed at runtime.
The original six-method `hypotheses` interface can run without site packages. It marks the optional Shapiro–Wilk diagnostic unavailable.
The expanded interface can produce descriptive summaries without the numerical libraries and discloses the interval limitation.

The defaults are read-only `/input`, `/app/work` for drafts and `/app/output` for completed files.
For a local run from this directory, use three disjoint paths called `input`, `work` and `output`.
Use `task.md` and `case.json` in `input` with this synthetic `serum.csv`.
For the example use `{"case_id":"SERUM-12","output_contract":{"pairs":"integer","association_r":"number","report":"string"}}` in the source manifest.
After intake, save the approved [analysis plan](SKILL.md) to `work/analysis.json`. Keep mounted inputs read-only.

```csv
patient,before_mg_L,after_mg_L,dose_mg
001,4.0,3.9,5
002,5.2,4.6,10
003,7.1,6.3,15
004,3.8,3.9,5
005,5.5,4.4,20
006,6.7,5.2,25
007,5.1,,10
```

The example has seven baseline values, six complete pairs and six complete dose-change records.
The missing follow-up contributes no zero. A paired difference is the follow-up minus the baseline for one subject.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/infer.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/infer.py" inspect --inbox input --stage work --publish output
# Save the reviewed example to work/analysis.json.
python3 -B "$TOOLBOX/infer.py" build --inbox input --stage work --publish output
python3 -B "$TOOLBOX/recompute_check.py" --inbox input --stage work --publish output
python3 -B output/reproduce.py --inbox input --stage repeat-work --publish repeat-output
```

Use separate reproduction directories for a clean comparison. Use the same original data and compatible numeric library versions.
The generated replay accepts `--plan FILE` for a revised study and `--finalize-values FILE` for reviewed fields.
Run `python3 -B dryrun/run_dryrun.py` for the isolated smoke test and `python3 -B -m unittest discover -s tests -v` for discovery.

## Command reference

| Command | Inputs and switches | Checks |
| --- | --- | --- |
| `inspect` | Read the input manifest and attachment headers | Suggest source fields in `analysis.starter.json` |
| `build` | Read the approved work plan and optionally `--finalize-values FILE` | Run the three stages below and audit the result |
| `verify` | Use the selected plan and original input | Run the independent checker |
| `inspect-cols` | Set `trial_table` in the case or pass `--table` | Freeze files and profile raw columns before deriving computed endpoints |
| `run-tests` | Supply `analyses` in the case for expanded studies | Fit each protocol item, record omissions and correct within declared families |
| `make-report` | Set `field_links`, use `--links file.json` or repeat `--link Name=selector` | Build result fields, tables and the standalone reproduction script, then verify the candidate |
| `recompute_check.py` | Use the original inbox and delivery, plus `--stage` for restricted files | Reopen source data and compare numerical evidence, membership and report contents |

Read the receipt even after a successful build. A missing manual mapping leaves a pending receipt until finalized.
The legacy `make-report` command signals that state with exit 2.
Treat every nonzero verifier exit as a failed check. New cases start with a partial receipt.
Warnings can coexist with a verified complete result. Read each warning and the appropriate denominator.

## Expanded protocol

Use one `analyses` list with a unique `analysis_id` for every endpoint. For long-form pairs use a subject identifier,
`"method":"wilcoxon"`, `"visit":"visit"`, `"levels":["baseline","week4"]` and `"outcome":"crp"`.
Duplicate visits are excluded. For wide records, provide `before` and `after` column names.
For a dose association specify `"method":"spearman"`, `"x":"dose"` and `"y":"change"`.
Name a common `family` to apply Holm adjustment together. Separate scientifically distinct families deliberately.
The [domain playbook](playbooks/domain.md) gives field requirements for other supported methods.

Choose `"mode":"exploratory"` and omit `analyses` for automatic numeric summaries.
Inspect proposed `coded_group` columns and eligible records. No automatic causal or treatment claim is justified.
For an expression such as `"derive":{"change":"after - before","log_crp":"log(col('CRP mg/L'))"}`, use finite arithmetic and previously defined columns.
Supported calls include `log`, `log10`, `sqrt`, `abs` and `exp`. Undefined values remain missing with a warning.

For a database set `"trial_table":"trial.sqlite::subjects"`. Supply a closed, checkpointed snapshot without journal sidecars.
The following alternative selects one named read-only query. Include these fields in the expanded case and retain the rest of its protocol.

```json
{
  "database": "trial.sqlite",
  "sql_queries": [
    {"name":"eligible", "sql":"SELECT patient, before_mg_L, after_mg_L, dose_mg FROM subjects WHERE eligible = ? ORDER BY patient", "params":[1]}
  ],
  "query": "eligible"
}
```

A single `sql` string uses the named database and is recorded as the main query.
Use deterministic order and unique output column names. Writes, schema changes and unapproved SQL functions are denied.

## Method choice and evidence

Declare `column_roles` by heading, for example `{"arm_code":"categorical","dose_mg":"quantitative"}`.
A two-to-six-level integer predictor without a declared role raises an advisory. No automatic one-hot encoding occurs.
`auto` chooses from the specified design before testing. Paired data use a paired t test. An association uses Pearson.
A numeric comparison uses Welch's t or Welch ANOVA according to the number of levels. Set `ordinal` to true for rank tests.
Predictors and an outcome select OLS. A categorical outcome selects chi-square. The report records the method used.
For a general contingency table, specify `chi_square` with `group` and `outcome` and omit `event`.
Review the observed table, expected counts and Cramér’s V. Sparse two-by-two tests use Fisher's exact probability.
For a two-arm binary risk difference and odds ratio, specify the event explicitly.

The reader allows `PRAGMA table_info(name)`, `table_xinfo`, `index_list`, `index_info`, `index_xinfo` and `foreign_key_list`.
Metadata queries can accompany a selected read-only clinical query. Database settings cannot be changed.

| Output | Verification |
| --- | --- |
| `raw_snapshot.csv` and `cleaned.csv` | Compare selected source records before derivation and the primary records after duplicate review |
| `row_quality.csv` | Review missing cells, duplicate links, mismatches and outlier flags |
| `descriptives.csv` and `posthoc.csv` | Compare per-analysis group summaries and adjusted post hoc comparisons |
| `assumptions.json` | Check normality and spread diagnostics where estimable, expected counts and regression influence |
| `analysis_evidence.json` | Compare the selected methods, their members, exclusions and source hashes |
| `figures/overview.svg` | Verify the included count for every analysis |

Tukey fences use 1.5 times the interquartile range. Absolute modified Z scores above 3.5 are flagged if the median
absolute deviation is nonzero. Neither screen deletes observations. The raw snapshot reflects the selected table or
joined query result before derivation. The cleaned table preserves missing measurements as blank cells.

## Existing hypotheses interface

For a case using the original `hypotheses` array without the expanded options, use the same three commands.
A question such as `{"tag":"crp","family":"serum","method":"welch","response":"crp","arm":"arm_code","levels":["1","2"]}`
uses the original per-tag output and group diagnostics. Other legacy methods include `anova`, `kruskal`, `mwu`, `ols` and `fisher`.
Use `covariates` for legacy regression and `event` for a binary response.
When that case supplies no hypotheses, pass an external array with `run-tests --protocol questions.json` or repeat `--test`.
These switches are specific to the original interface. Place expanded analyses in the case itself.
Legacy `measurement_units` and `make-report --unit crp=mg/L` attach supplied units to the interpretation.

## Binding and delivery

A contract can use a field map, named descriptors, a list, a `fields` or `required_fields` wrapper, or an object schema.
In the expanded interface a top-level selector such as `"pairs":"tests.paired.n"` is also accepted.
Use one source per binding. Use an explicit selector map for complex results and legacy cases.
The [contract playbook](playbooks/contract.md) describes selectors, output files and restricted publication.

For open contracts, inspect `output_contract_check.needs_agent_mapping` on every run. For remaining fields use
`python3 -B infer.py --finalize-values work/contract_values.json --inbox input --stage work --publish output`.
Supply only values justified by the evidence. Verify the final report and receipt on disk.

## Harbor result contract

Run `python3 -B infer.py inspect --inbox input --stage work --publish output` from the package root.
The digest and starter plan live under the work area. Preserve the original input unchanged.
The contract accepts object schemas with `required` and `properties`, named descriptors with `type`, `required` and `value`, or a `required_fields` list with file rules. File names are relative to publication. An empty `allowed_files` leaves the evidence bundle open.
After the production steps, inspect `output_contract_check.needs_agent_mapping`. For example, save `{"reviewed_endpoint":"Serum CRP"}` in `work/contract_values.json` when a string field of that name is requested.

```sh
python3 -B infer.py --finalize-values work/contract_values.json --inbox input --stage work --publish output
python3 -B recompute_check.py --inbox input --stage work --publish output
```

Use the same three roots for every command. Repeated mappings replace reviewed values atomically. The tool protects computed findings, source hashes and status fields. An exit of 0 indicates successful execution. An exit of 2 calls for review of the diagnostic and result. Verify `contract_valid` and `completed`, then inspect `warnings` before using the release.
