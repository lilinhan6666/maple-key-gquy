# Cleaning a serum assay export

## Install and layout

Copy the complete directory as a unit. Python 3.9 or newer and its standard library are sufficient.
No installation command, external service, database or spreadsheet application is required.
Keep the producer, support modules, checker and replay launcher together in the package root.
The two playbooks cover [measurement decisions](playbooks/domain.md) and [delivery contracts](playbooks/contract.md).
The `tests/` and `dryrun/` directories create synthetic evidence only in temporary working directories.

From the package directory, run an offline end-to-end check and the full test suite.

```sh
python3 -B dryrun/run_dryrun.py
python3 -B -m unittest discover -s tests -v
```

The smoke test uses the JSON example in [SKILL.md](SKILL.md), the public CLI and the independent audit process.
It runs the published replay file in a second workspace and compares all delivery bytes.

## Prepare one case

Use three separate, non-nested directories. The defaults are `/input`, `/app/work` and `/app/output`.
Put the case and task description beside the source tables. Use only input-relative file names in `sheets`.
All selected sheets must share the repaired header order. Save UTF-8 or BOM-marked UTF-16 CSV or TSV.
For the synthetic example use `{"case_id":"SERUM-42","output_contract":{"kept":"integer","warnings":"array"}}` in `input/case.json` with `input/task.md` and this `input/serum.csv`.
Run `inspect`, then save the guide's JSON example to `work/assay.json`. Keep all mounted inputs read-only.

```csv
patient,batch,CRP,visit
001,A,0,03/04/2025
002,A,<LOD,baseline
003,B,500 ng/mL,baseline
003,B,0.5 mg/L,baseline
```

For local execution, run the following from the package directory.

```sh
set -e
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/clean_grid.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/clean_grid.py" inspect --input input --work work --output output
# Save the reviewed example to work/assay.json.
for op in profile sanitize normalize dedup
do
  python3 -B "$TOOLBOX/clean_grid.py" "$op" --inbox input --stage work --publish output
done
python3 -B "$TOOLBOX/audit_cells.py" --inbox input --stage work --publish output
python3 -B output/reproduce.py --inbox input --stage second-work --publish second-output
```

The example retains three accepted rows, marks one duplicate, preserves the zero and reports an ambiguous visit date.
The censored threshold is 0.002 mg/L. The central measurement stays empty.

## Atomic command reference

| Command | Optional declarations when omitted from the case | What to inspect |
| --- | --- | --- |
| `profile` | Repeat `--sheet serum.csv` and choose `--grain individual` or `--grain aggregate` | `overview.json`, `source_rows.json` |
| `sanitize` | No measurement settings | `scrubbed_rows.json` for original coordinates and the repair sequence |
| `normalize` | `--units units.json` supplies the `quantities` object | `measured_rows.json` for target values and flags |
| `dedup` | Repeat `--key patient`, `--batch batch`, select `--dedup-policy exact` and use `--link kept=counts.kept` | Candidate audit, report, row and cell evidence |
| `audit_cells.py` | Use the same original input and published directory. Supply `--stage` when files are diverted | Independent reconstruction and a nonzero return on disagreement |
| Published `reproduce.py` | Provide original input, new stage and new publication directories | Rebuilt files from the recorded configuration and embedded sources |

Each step verifies the prior stage and source fingerprints. A revised input requires another profile.
Case declarations take priority. Conflicting command-line overrides fail. Use `--links path.json` for nested selector objects.
The installed replay launcher can alternatively take `--lineage path.json` and use the installed tools to repeat a recipe.

## Measurements and identity

Each quantity needs `assume` and `target`. Optional `lod`, `loq` and `uloq` are numeric limits or strings with compatible units.
The alternative `limits` object takes those same lowercase keys. Supply exact decimal strings for very precise inputs.
An example measurement declaration is `{"assume":"ng/mL","target":"mg/L","lod":"2","uloq":"4 mg/L","soft_range":[0,4]}`.
Soft range endpoints are in target units. Use the same unit for both sides of a spread.
Only the selected columns become numbers. Non-quantity cells stay text, including patient IDs and ambiguous dates.

Declare `missing_codes` as a list or as a mapping from measurement names to lists. A per-quantity list overrides the global list.
By default numeric zero aliases are protected. To permit a documented zero sentinel, include it in the list and set
`allow_zero_missing` to true globally or in the measurement rule. Flagged values remain available through the original coordinates.

Specify each key component in `identity` and every batch or lot field in `batches`.
Choose `dedup_policy` from `exact`, `hold`, `most_complete` and `authority`.
For `authority` use `"authority":{"column":"review_status","priority":["approved","draft"]}`.
Set `column` to `sheet` to prefer source filenames instead. Unlisted values rank last. Disagreeing best ties remain on hold.

## Results and exit codes

A successful producer or auditor exits 0. A blocked operation exits 2 and writes a diagnostic to standard error.
An identifiable new case receives an early partial receipt. The independent audit reads files without modifying them.
Soft advisories and held groups allow a complete verified release. A failed retry with identical evidence retains the last verified receipt.
Use `output_contract.allowed_files` only when required, including `result.json` in the list. Other evidence moves to `work/evidence/`.
See the contract playbook for every filename, receipt selector and retry condition.

## Harbor result contract

Run `python3 -B clean_grid.py inspect --inbox input --stage work --publish output` from the package root.
The digest and starter plan live under the work area. Preserve the original input unchanged.
The contract accepts object schemas with `required` and `properties`, named descriptors with `type`, `required` and `value`, or a `required_fields` list with file rules. File names are relative to publication. An empty `allowed_files` leaves the evidence bundle open.
After the production steps, inspect `output_contract_check.needs_agent_mapping`. For example, save `{"reviewed_endpoint":"Serum CRP"}` in `work/contract_values.json` when a string field of that name is requested.

```sh
python3 -B clean_grid.py --finalize-values work/contract_values.json --inbox input --stage work --publish output
python3 -B audit_cells.py --inbox input --stage work --publish output
```

Use the same three roots for every command. Repeated mappings replace reviewed values atomically. The tool protects computed findings, source hashes and status fields. An exit of 0 indicates successful execution. An exit of 2 calls for review of the diagnostic and result. Verify `contract_valid` and `completed`, then inspect `warnings` before using the release.
