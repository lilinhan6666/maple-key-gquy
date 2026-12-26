# Install and run Cohort Ledger

Keep the complete directory together. The command files and their local helpers live in the package root.
Use Python 3.9 or newer. Install compatible NumPy and SciPy wheels in the same environment for planned inference.
The original single-endpoint descriptive workflow needs only the standard library.
Use `python3 -B -m pip install --no-index --find-links /wheels numpy scipy` with a local wheel directory if needed.
Run from the package directory or substitute its absolute path for the toolbox root.

## Inputs and directories

Use three distinct directories. Keep `task.md`, `case.json`, the data dictionary and original tables under `/input`.
The stage defaults to `/app/work`. Each action records a snapshot under `checkpoints/`.
The release defaults to `/app/output`. Append `--inbox input --stage work --publish output` to every command to change roots.
Use fresh directories for a different case. Keep temporary exports outside the input inventory.

For this synthetic CSV, use a source manifest such as `{"case_id":"SERUM-07","output_contract":{"pairs":"tests.response.n","rho":"tests.exposure.estimate","report":"string","warnings":"array"}}`.
After `inspect`, save the JSON in [SKILL.md](SKILL.md) to `/app/work/cohort.json`. Keep the source manifest read-only.
The planned effect uses six complete pairs. Subject P04 lacks a follow-up and has no defined change.

```csv
patient,pre,post,dose
P01,10,8,0.25
P02,9,6,0.50
P03,12,9,0.75
P04,8,,1.00
P05,10,6,1.25
P06,14,8,1.50
P07,11,6,1.75
```

## Subcommand reference

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/cohort.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/cohort.py" inspect
# Save the reviewed example to /app/work/cohort.json.
python3 -B "$TOOLBOX/cohort.py" scan
python3 -B "$TOOLBOX/cohort.py" join-clean
python3 -B "$TOOLBOX/cohort.py" analyze
python3 -B "$TOOLBOX/cohort.py" plot
python3 -B "$TOOLBOX/cohort.py" deliver
python3 -B "$TOOLBOX/audit_delivery.py" --stage /app/work
```

| Action | Inputs and options | Review |
| --- | --- | --- |
| `scan` | Original inputs, task and case | File identities and partial receipt |
| `join-clean` | `trial_table`, selected query or `join` | Join cardinality, missingness, SQL rows and derived endpoints |
| `analyze` | `analyses` with unique identifiers | Members, exclusions, effect direction and intervals |
| `plot` | Completed estimates | Compare the exact member sets and axes for each panel |
| `deliver` | `output_contract` and optional `--bind` or `--bindings` | Field names, evidence inventory, readiness and warnings |
| `audit_delivery.py` | Original inputs and final release | Reconstruct eligibility and statistics from disk |

A successful action exits 0. Invalid arguments, missing evidence, inconsistent data or a failed audit exit 2.
A partial receipt during preparation is expected. Require `status` of `completed` and `all_present` equal to true before use.
Check [domain rules](playbooks/domain.md) for method choices and [publication rules](playbooks/contract.md) for retries.

## Select, join and derive

Choose a CSV, TSV or SQLite table such as `assay.sqlite::serum`. Use UTF-8 or BOM-marked UTF-16 for tables.
For selected records, replace `trial_table` with the following fields in the case and keep the planned analyses.
Only a closed rollback-journal database is accepted. Bind values with `params` and order rows deterministically.

```json
{
  "database":"study.sqlite",
  "sql_queries":[
    {"name":"eligible","sql":"SELECT patient, pre, post, dose FROM serum WHERE eligible = ? ORDER BY patient","params":[1]},
    {"name":"balance","sql":"SELECT arm, COUNT(*) AS n FROM serum GROUP BY arm ORDER BY arm"}
  ],
  "query":"eligible"
}
```

Alternatively specify `"subject":"patient"` and the following `join`. Each input can be a named query.
The reading export must include the endpoint and the QC column used here. Remove `mirror` if no copy exists.

```json
{
  "join":{
    "key":"patient","roster":"arms.csv","readings":"values.csv",
    "mirror":["matched.csv"],"qc":"reviewed","accept":"PASS","floor":0,"value":"post"
  }
}
```

Use `assay_key` for a different reading key, `roster_copy` for roster mirrors and `ceiling` for an inclusive maximum.
Mirrors must agree including multiplicity. Blank join keys, duplicate keys on a unique side and conflicting shared values invalidate the match.
A `derive` map creates numeric columns in declaration order. Use `col('Dose (mg)')` for a non-identifier name.
Supported operations include arithmetic, bounded literal powers, `abs`, `sqrt`, `log`, `log10` and `exp`.
Review unavailable derived values alongside the inclusion rules for each endpoint.

## Original descriptive workflow

A case without an analysis plan or expanded selection options can use the original two-view summary.
For example use `{"case_id":"CRP-4","output_contract":{"Eligible":"integer","Chart":"string"}}` and the commands below.
The roster contains `pid,treatment` and the assay table contains `pid,crp,reviewed`.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/cohort.py" ] || TOOLBOX=.
set -e
python3 -B "$TOOLBOX/cohort.py" scan
python3 -B "$TOOLBOX/cohort.py" join-clean --roster arms.csv --readings assay.sqlite::serum --key pid --arm treatment --value crp --unit mg/L --qc reviewed --accept PASS --floor 0
python3 -B "$TOOLBOX/cohort.py" analyze
python3 -B "$TOOLBOX/cohort.py" plot
python3 -B "$TOOLBOX/cohort.py" deliver --bind Eligible=primary.count --bind Chart=plot
python3 -B "$TOOLBOX/audit_delivery.py"
```

Repeat `--roster-copy` or `--mirror` for additional copies. Use `--assay-key` if the reading key differs.
The primary view keeps eligible subjects. The sensitivity view excludes values strictly outside the 1.5 IQR fences
within arms of at least four. Primary and sensitivity arm summaries include counts, means and medians.

## Local verification

Run `python3 -B dryrun/run_dryrun.py` and `python3 -B -m unittest discover -s tests -v` in the package directory.
The smoke case builds temporary synthetic rows, audits the release and checks the complete replay byte for byte.
To replay a finished study, run `python3 -B output/reproduce.py --inbox input --stage replay-work --publish replay-output`.
Pass the original input and two new empty directories. Use the archived evidence location for a restricted release.

## Repeated visits and narrative metrics

Set `join.cardinality` to `1:m` for a unique roster and multiple visits, or `m:1` for multiple observations matched to one reference row. The default is `1:1`. A many-to-many relation is invalid. Use `observation_key` on visit-level analyses while retaining `subject` for paired changes. A template such as `Pairs {{pairs}}` in `report_template.md` can use the result field directly. To bind another metric, set `"report_metrics":{"change":"tests.response.estimate"}` and insert `{{change}}`. Check `comparison.svg` and `comparison.png` against the per-analysis point table.

## Harbor result contract

Run `python3 -B cohort.py inspect --inbox input --stage work --publish output` from the package root.
The digest and starter plan live under the work area. Preserve the original input unchanged.
The contract accepts object schemas with `required` and `properties`, named descriptors with `type`, `required` and `value`, or a `required_fields` list with file rules. File names are relative to publication. An empty `allowed_files` leaves the evidence bundle open.
After the production steps, inspect `output_contract_check.needs_agent_mapping`. For example, save `{"reviewed_endpoint":"Serum CRP"}` in `work/contract_values.json` when a string field of that name is requested.

```sh
python3 -B cohort.py --finalize-values work/contract_values.json --inbox input --stage work --publish output
python3 -B audit_delivery.py --inbox input --stage work --publish output
```

Use the same three roots for every command. Repeated mappings replace reviewed values atomically. The tool protects computed findings, source hashes and status fields. An exit of 0 indicates successful execution. An exit of 2 calls for review of the diagnostic and result. Verify `contract_valid` and `completed`, then inspect `warnings` before using the release.
