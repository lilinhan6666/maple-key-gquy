---
name: endpoint-graphics
description: Create and independently audit editable SVG, vector PDF, print PNG and bilingual captions for clinical endpoints, biomarkers and experimental measurements. Use for group summaries, trends, individual observations, distributions, matrices and multi-panel figures.
---

# Endpoint Graphics

## Inspect the input

Read `/input/task.md`, `case.json`, data dictionaries and attachment notes. Confirm units and populations.
Keep `/input` read-only and separate from `/app/work` and `/app/output`. Use Python 3.9+ and PyMuPDF.
Harbor mounts the toolbox read-only. For local use, start in the skill directory.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/figure.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/figure.py" inspect
```

Review `/app/work/figure_digest.md` and `figure.starter.json`. Resolve `AMBIGUOUS` from the brief.
Verify the source, columns, observation unit, missing codes and measured zeros before using the starter.
A complete plotting case in the inbox takes precedence. Its ID, contract and constraints stay authoritative.

## Write /app/work/chart_spec.json

Adapt this example to the actual columns and units. Remove `group` for a single series.

```json
{
  "source": "serum.csv",
  "kind": "line",
  "x": "visit",
  "y": "marker",
  "group": "arm",
  "error": "none",
  "title": "Serum marker by visit",
  "x_label": "Visit",
  "y_label": "Serum marker (mg/L)",
  "missing_policy": "exclude",
  "gap_policy": "break_missing"
}
```

Use `bar` for means, `line` for trends, `scatter` for pairs and `strip` for individual observations.
Use `box` for quartiles, `hist` for counts and `heatmap` for cell means. Supply 2–4 objects in `panels`.
Choose a CSV, TSV or semicolon table, or specify an ordinary `table` in a checkpointed SQLite file.
Use `filter` for selection and `y_cols` for wide measurements. Text trends need an explicit `x_order`.
Missing values default to `strict`. Choose `exclude` only for documented `missing_tokens`. Keep measured zeros.
`break_missing` breaks lines at sampled levels with no valid y. `break_shared_x` also breaks at absent levels.
Each `sd`, `sem`, `ci95` or `ci95_t` estimate needs at least two observations per group and x.
Use `none` for individual values or with `y_err` for supplied half-widths. Check repeated measures.
`expectations` is optional. Include only hard requirements explicitly stated in `task.md`.

## Build and review

```sh
python3 -B "$TOOLBOX/figure.py" build --spec /app/work/chart_spec.json
```

One build runs `profile` → `render-chart` → `write-caption` → independent audit. No extra commands are needed.
Review `/app/output/result.json`, warnings, sample counts, exclusions, gaps, caption, units and printed glyphs.
Only if `output_contract_check.needs_agent_mapping` lists fields, save their reviewed values as a JSON object
and run the following commands with the same input, work and publication directories.

```sh
python3 -B "$TOOLBOX/figure.py" --finalize-values /app/work/contract_values.json
python3 -B "$TOOLBOX/audit_figure.py" --stage /app/work
```

Require exit 0, `status` set to `completed`, and both `contract_valid` and `all_present` true.
Keep the work directory when a file policy diverts evidence. Retain the toolbox for `reproduce.py`.
See [USAGE.md](USAGE.md) for local paths, error definitions, contract bindings and redraw instructions.
