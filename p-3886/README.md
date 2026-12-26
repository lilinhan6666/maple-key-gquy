# Assay Cell Trace

Reconcile serum assay exports while retaining measured zeros, censoring directions, detection bounds and the source coordinate of every cell.

The release separates missing, duplicate, mismatched and outlying observations in four JSON ledgers. Decimal unit conversions retain the original quantity, multiplier and shift. Temperature differences use only the multiplier.

Use [SKILL.md](SKILL.md) for the Harbor workflow and [USAGE.md](USAGE.md) for the local case format.
All runtime modules live in the package root. Keep `/input` read-only and use separate stage and publication directories.
Run `clean_grid.py inspect` to create the intake digest and starter plan. Inspect the fields in `result.json` after each build.
For an open contract, an unresolved required field is listed in `output_contract_check.needs_agent_mapping`.
Supply a JSON object of computed answers to `--finalize-values` and verify the updated release with `audit_cells.py`.

## Local verification

```sh
python3 -B checks_bio/guard_probes.py
python3 -B dryrun/run_dryrun.py
python3 -B -m unittest discover -s tests -v
```

The six offline synthetic probes in `checks_bio/guard_probes.py` exercise empty intake, a missing study field, invalid typing, repeat finalization, altered scientific evidence and a revised source. They are local guardrail checks and provide no official score.
