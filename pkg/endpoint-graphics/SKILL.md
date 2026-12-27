---
name: endpoint-graphics
description: Plot clinical endpoints, biomarkers and general research tables with editable Matplotlib figures, explicit missingness, bilingual captions and independent geometry checks.
---

# Endpoint Graphics

Use this skill for scientific data figures, comparison panels and audit-ready exports.
Keep the evidence read-only. Retain a human decision about study design and claims.

## Scientific Visualization Standards

Read `task.md`, `case.json`, the data dictionary and `intake_digest.md` before choosing columns.
Identify the question, population, endpoint, measurement unit, time origin and intended comparison.
Name the independent observational unit. Resolve technical replicates and repeated subjects before inference.
Inspect all candidate tables. An `AMBIGUOUS` inventory calls for an explicit source and endpoint.
Choose the plot that answers the question. Never pick the first table or first numeric column by position.

- Count measured zero in N, means, intervals and plots. Never add zero as a missing token.
- Exclude documented codes. Defaults are blank, NA, N/A, NAN, NULL, ND, <LOD and -999.
- Distinguish a sampled visit without a value (`sampled_missing`) from a visit with no row (`absent`).
- Break lines at missing visits. A five-visit series with a missing middle value needs four markers and MLML.
- Use `break_shared_x` to break at absent visits too. Review the scientific basis of any explicit `connect`.
- Use line for ordered numbers, dates or a justified `x_order`. Never join unordered group identifiers.
- Use strip, box or violin for distributions. Show observations when sample size or ties matter.
- Start bar, stacked and histogram value axes at zero. Avoid pies, 3D effects and truncated bars.
- Use scatter for paired quantities. Label an OLS fit with slope, intercept and R².
- Use a perceptually uniform scale with cell values for heatmaps. Explain units and transformations.
- Pair Okabe–Ito colors with markers, dashes or hatches. Check distinctions in grayscale.
- Label panels A/B/C/D in reading order. Reserve room for units, long titles, legends and N.

| Error setting | What to report |
| --- | --- |
| `none` | No uncertainty interval. Use for raw points or unsupported estimates. |
| `sd` | Sample standard deviation, denominator n − 1. |
| `sem` or `se` | Sample SD divided by √n for independent observations. |
| `ci95` | Two-sided Student-t interval, mean ± t(0.975, n − 1) × SEM. |
| `ci95_z` | Normal approximation, mean ± 1.96 × SEM. |
| `y_err` | A separate column of nonnegative symmetric errors, one summary per cell. |

Check n ≥ 2 before estimating uncertainty. Disclose any singleton means without error bars.
Use only externally verified letters or brackets in `annotations`. Cite the test and multiplicity policy.
Group mean differences alone do not establish statistical significance.

## Command Workflow

Use the same input, work and output roots throughout. Defaults are /input, /app/work and /app/output.
Start with a read-only inventory and an input hash lock.

```sh
TOOLBOX=/skills/weekly-skill; [ -f "$TOOLBOX/figure.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/figure.py" inspect
```

Read the digest and adapt `/app/work/plan.starter.json` into `/app/work/figure_plan.json`.
Replace each example field with the verified source, units, columns and study design.

```json
{"source":"visits.csv","kind":"line","x":"day","y":"marker","group":"arm","x_label":"Day","y_label":"Marker (mg/L)","title":"Serum marker by visit","error":"none"}
```

```sh
python3 -B "$TOOLBOX/figure.py" build --plan /app/work/figure_plan.json
```

For SQLite set `table`. Use `filter` for a documented subset or `y_cols` for wide measurements.
Use `panels` for 2–4 coordinated plots and `figures` with unique names for separate deliverables.
Inspect the ledger for excluded row numbers, group counts, gaps, plot statistics and warnings.
Compare all published paths and typed fields with the original output contract.
For pending business fields, supply a JSON object containing only verified values.

```sh
python3 -B "$TOOLBOX/figure.py" finalize --finalize-values /app/work/values.json
```

### Custom Matplotlib route

For survival curves, forest plots, volcano plots, dual axes or unusual layouts, keep the intake step.
Write a short script in /app/work. Read the locked inputs and document transformations and row counts.
Use Agg, editable SVG text, PDF font type 42, disabled path simplification and 300–600 dpi PNG.
Keep heatmap artists and colorbars vector. Supply caption.md and result.json under /app/output.
Use `finalize --check-custom --finalize-values /app/work/values.json` for missing business fields.
Independently verify custom statistics and plotted coordinates, then run the format and contract audit.

```sh
python3 -B "$TOOLBOX/audit_figure.py" --check-custom --input /input --output /app/output
```

## 6-Step Pre-Delivery Audit Gate

1. Recompute raw rows, exclusions, valid N, group n, zeros, gaps and estimates from the chosen table.
2. Inspect editable SVG, vector PDF and 300+ dpi PNG at print size. Check clipping, collisions and grayscale.
3. Read both caption languages. Check title, units, denominators, missing codes, error definitions and claims.
4. Redraw in empty work and output directories with reproduce.py or the custom script. Compare the evidence.
5. Check required files, result types, allowed paths and outstanding mappings. Resolve every required field.
6. Require exit code 0 from `python3 -B "$TOOLBOX/audit_figure.py"` or the custom command above.

Use `--expectations /app/work/expectations.json` for independent standard-mode task assertions.
If a check fails, fix its cause and rerun the affected steps. Keep input hashes and computed fields intact.
