# Endpoint Graphics

Clinical endpoints, biomarkers and general scientific tables → editable SVG, vector PDF, print PNG, bilingual caption, ledger and receipt. Run from any directory with Python 3.9+, Matplotlib and Pillow. PyMuPDF can add PDF layout checks. The SVG and PDF writers use Matplotlib directly.

## Start with the data

Use separate input, work and output directories. The commands below use the defaults. On other systems add `--input DIR --work DIR --output DIR` to each command.

```sh
TOOLBOX=/skills/weekly-skill; [ -f "$TOOLBOX/figure.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/figure.py" inspect
# Review intake_digest.md and save an explicit figure_plan.json in /app/work.
python3 -B "$TOOLBOX/figure.py" build --plan /app/work/figure_plan.json
python3 -B "$TOOLBOX/figure.py" verify
```

Example plan for numeric or dated visits with independently replicated measurements

```json
{
  "source": "visits.csv", "kind": "line", "x": "day", "y": "value", "group": "arm",
  "title": "Serum response", "y_label": "Response (mg/L)", "error": "ci95",
  "filter": {"eligible": 1}, "missing_tokens": ["BLQ"], "gap_policy": "break_missing"
}
```

- Sources are CSV/TSV with comma, tab or semicolon delimiters, or checkpointed SQLite with an explicit `table`. Use UTF-8, BOM-marked UTF-16 or GB18030. Do not provide active database journals.
- Choose `bar`, `line`, `scatter`, `strip`, `box`, `violin`, `hist`, `ecdf`, `stacked` or `heatmap`. Histograms and ECDFs take one measurement in `y`. Heatmaps use `x` columns, `group` rows and cell means. Stacks add nonnegative component means.
- Set `orientation: "horizontal"` for bars. Use `show_points` on bars, boxes or violins. Use `fit: "ols"` on scatter. Log scales change the display only. Units may be included in axis labels.
- `x_order` and `group_order` list the desired levels. `filter` accepts equality or operator objects with `eq`, `ne`, `in`, `lt` and `gt`. `y_cols` expands a wide table. Ledger `wide_rows` lists source row, column, series and original x.
- For multiple figures use `{"figures":[{"name":"course",...},{"name":"arms",...}]}`. For panels put 2–4 complete or inherited specs in `panels`. Each panel reports its own valid N. Receipt N sums plotted records across panels and figures, including repeated uses of the same data.
- Use 300–600 dpi, default 320. See [SKILL.md](SKILL.md) for error definitions and the independent-unit checklist.

## Delivery and verification

Input `case.json` may contain `output_contract` and `expectations`. A separate `output_contract.json` takes precedence. Leave `allowed_files` empty for unrestricted output. A nonempty whitelist must include `result.json`. Other evidence stays in `work/evidence` when the whitelist excludes it.

A successful build can leave pending business fields. Check `output_contract_check.needs_agent_mapping` in the receipt or work manifest for closed schemas. Supply only verified fields and preserve the work directory for independent checks.

```sh
python3 -B "$TOOLBOX/figure.py" finalize --finalize-values /app/work/values.json
python3 -B "$TOOLBOX/audit_figure.py" --expectations /app/work/expectations.json
python3 -B /app/output/reproduce.py --toolbox "$TOOLBOX" --work /app/redraw-work --output /app/redraw-output
```

Example assertions are `{"expected_source":"visits.csv","expected_columns":["day","value","arm"],"expected_error":"ci95","min_valid_n":8,"require_gap_breaks":[{"group":"Active","x":3}]}`. For large plans, keep the SHA-256-locked `.plan.json` beside the redraw script. Reapply reviewed business values after redraw.

For custom figures run `inspect` before drawing. Export editable vectors, print PNG, a caption and `result.json`, then run `python3 -B "$TOOLBOX/audit_figure.py" --check-custom`. Review custom geometry and statistics manually. A missing Pillow installation limits standalone PNG checks to structure and resolution. Matplotlib itself normally installs Pillow.

## Offline checks from the package root

```sh
python3 -B -m unittest discover -s tests -v
python3 -B checks_bio/guard_probes.py
python3 -B checks_bio/ablation_bench.py
```
