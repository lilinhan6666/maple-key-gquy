---
name: endpoint-graphics
description: Create and independently audit editable SVG, vector PDF, print PNG and bilingual captions for clinical endpoints, biomarkers and general experimental measurements. Use for group summaries, trends, paired coordinates, distributions, matrices and multi-panel scientific figures.
---

# Endpoint Graphics

Use Python 3.9+ with PyMuPDF. Install resvg-py for the primary PNG renderer and Pillow for tests.
Keep the input, work and publication directories disjoint. Treat the input as read-only.
Run the examples from this skill's root. See [USAGE.md](USAGE.md) for local paths and complete examples.

## Read the task and choose measurements

1. Read `/input/task.md`, `case.json`, data dictionaries and relevant attachment notes.
   If the brief is absent, check the advisory and confirm units, populations and analysis rules.
2. Run `python3 -B figure.py inspect` and read `/app/work/figure_digest.md`.
   Review each table, marker, measured zero, code, numerical range and candidate endpoint.
   When several tables or numeric columns exist, resolve the ambiguity from the task before plotting.
3. Write `/app/work/chart_spec.json`. Keep the case ID, original constraints and output contract in the inbox.
   A complete inline plotting case takes precedence. Use a named ordinary table for a SQLite snapshot.
4. Build once. The command profiles, renders, writes the caption and runs the independent audit.

```sh
python3 -B figure.py build --spec /app/work/chart_spec.json
```

Use `run` for the same pipeline or `--plan` for the same JSON file.
Without an explicit plan the producer checks the stage for `chart_spec.json`.
All commands accept `--inbox`, `--stage`, `--publish` or `--input`, `--work`, `--output`.
The defaults are `/input`, `/app/work` and `/app/output`.
For separate checkpoints use `profile`, `render-chart`, then `write-caption` with the same plan and roots.

## Choose a design

Set `source`, `kind`, `x`, `y`, `title`, `x_label`, `y_label` and `error`. Include units.
CSV, TSV and semicolon files accept leading # notes, UTF-8, BOM-marked UTF-16 and GB18030.
SQLite requires a checkpointed, ordinary `table`. Check that a row represents the intended observation.
Use `filter` or `where` for equality or `{"qc":{"ne":"fail"}}`. Use `y_cols` for wide measurements.
Specify `group_order` or `x_order` with all observed labels exactly once.

| Kind | Interpretation |
| --- | --- |
| `bar` | Mean per category, optional clustered `group`, common zero baseline |
| `line` | Means by numeric level, date or timestamp. Text levels require explicit `x_order` |
| `scatter` | One mark per measured pair. Check coincident observations |
| `strip` | Individual values by category with horizontal separation of ties |
| `box` | Quartiles, median, 1.5 IQR whiskers and outliers. Set `show_points` to overlay values |
| `hist` | Equal-width bins for `y`, optionally choose `bins`. The vertical axis counts observations |
| `heatmap` | Mean by `group` row and `x` column, labeled cells and a gray scale |

For two to four panels, supply `panels` with per-panel overrides. Review A–D at final print size.
Use up to 12 categories and 12 groups, 40 characters per label, 160 per title and 96 per axis.
Add labeled `hlines` or `vlines`. Log scales require positive measurements, thresholds and interval ends.
Keep bars and histograms on linear scales. The default eight-inch raster is 300 dpi. Maximum is 600.

## Account for missingness and uncertainty

The default `missing_policy` is `strict`. To exclude known missing y codes explicitly, use `exclude`.
Review `missing_tokens` against the dictionary. Zero cannot be a missing code.
Read `included_rows`, `excluded`, `measured_zero_count`, `sampled_missing`, `absent` and `gaps` in the summary.
With exclusion, `break_missing` lifts the pen at sampled levels with no valid y.
Use `break_shared_x` for absent levels too. Choose `connect` only if the brief permits bridging.
Use `none`, sample `sd`, `sem`, approximate `ci95` (1.96 SEM) or Student-t `ci95_t` (n − 1 df).
Estimated intervals need at least two observations per cell. Supply `y_err` with `none` for known half-widths.
N counts observations, valid wide cells or supplied estimates. Repeated measurements may share a participant.
Set independent `expectations` from the task, including source, column roles, groups, N, zero and gap rules.

## Check the release

Read `result.json` and its `output_contract_check`. Inspect every warning and verify the denominators.
For unresolved `needs_agent_mapping` fields, save only the reviewed values in a JSON object and run

```sh
python3 -B figure.py --finalize-values /app/work/contract_values.json
python3 -B audit_figure.py --stage /app/work
```

Require exit 0, `contract_valid`, `all_present` and `status` equal to `completed`.
Open contracts include `reproduce.py`. Keep the original stage if file rules divert evidence there.
Inspect the graphic, glyphs, units, caption, error definition and study design before release.
Group mean differences alone do not establish statistical significance.
