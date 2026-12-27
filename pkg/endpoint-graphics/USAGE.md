# From a measurement table to an audited figure

Use Python 3.9+ with PyMuPDF for vector PDF export. resvg-py is the primary PNG renderer.
Without it, PyMuPDF produces the PNG. Install Pillow for the test suite.
Run commands from the skill directory. Use three disjoint roots. Input files remain read-only.

## A missing visit

Place the study question and measurement units in `input/task.md` if available.
Use this minimal `input/case.json`. The empty contract permits a standalone redraw script.

```json
{"case_id": "SERUM-47", "output_contract": {}}
```

Save the following synthetic records as `input/serum.csv`.

```csv
visit,arm,marker,qc
1,A,0,pass
2,A,5,pass
3,A,ND,pass
4,A,7,pass
5,A,6,pass
6,A,99,fail
```

Run `python3 -B figure.py inspect --input input --work work --output output`.
Read the task, case, dictionaries and `work/figure_digest.md`. Confirm which table, endpoint and
population the request describes. A missing brief produces an advisory. The digest uses candidate
missing markers for exploration, including −999. The producer applies the selected policy separately.
Save the chosen plan in `work/chart_spec.json`.

```json
{
  "source": "serum.csv", "x": "visit", "y": "marker", "group": "arm",
  "kind": "line", "error": "none", "title": "Serum marker by visit",
  "x_label": "Visit", "y_label": "Serum marker (mg/L)",
  "filter": {"qc": {"ne": "fail"}}, "missing_policy": "exclude",
  "gap_policy": "break_missing",
  "expectations": {
    "expected_source": "serum.csv", "expected_columns": {"x": "visit", "y": "marker", "group": "arm"},
    "expected_groups": ["A"], "exact_valid_n": 4, "preserve_measured_zero": true,
    "require_gap_breaks": true, "expected_error": "none"
  }
}
```

```sh
python3 -B figure.py build --inbox input --stage work --publish output --spec work/chart_spec.json
python3 -B audit_figure.py --input input --output output
python3 -B output/reproduce.py --input input --work fresh-work --output fresh-output
python3 -B audit_figure.py --input input --output fresh-output
```

Six source rows yield five retained rows and four valid observations. Visit 1 contributes a measured zero.
Visit 3 has a specimen with no valid measurement. The SVG path uses M L M L and displays four markers.
Inspect the task-specific thresholds independently of the computed plot and confirm the units at print size.

## Workflow and evidence

`run` aliases `build`, and `--plan` aliases `--spec`. The original roots `--inbox`, `--stage`, `--publish`
default to `/input`, `/app/work`, `/app/output`. The corresponding aliases are `--input`, `--work`, `--output`.
A complete plotting case in the inbox retains precedence. Otherwise the explicit plan wins over
`<stage>/chart_spec.json`. The case ID, output contract and constraints remain controlled by the inbox.
For checkpoints, replace `build` with each of `profile`, `render-chart` and `write-caption` in order.
A changed input, plan or image invalidates a stale draft. Rebuild after a change.

The default artifacts are `figure.svg`, `figure.pdf`, `figure.png`, `caption.txt`, `plot.json` and `result.json`.
The manifest seals the effective specification with a SHA-256 of canonical sorted JSON and records raw
input hashes. Supply `--spec` for a separate comparison against the original workspace plan.
Without a work directory, the auditor uses the published specification. Keep a trusted copy of the plan
when authenticity matters. Local hashes by themselves cannot authenticate a fully replaced bundle.
A full audit requires the original renderers. Standard-library verification with `python3 -B -S` checks
the source, SVG coordinates, PDF structure, PNG dimensions, density, checksum and pixel variation.
The independent source reader derives counts and mark coordinates. A second layout comparison verifies
the remaining SVG attributes. Both readers use the same bilingual wording template.

Open contracts and explicit requests for `reproduce_py` or `reproduce.py` include a Python script with
the rendering code, specification and input hashes. It runs with empty work and output directories.
Use the same renderer versions and fonts for byte comparisons. For separately finalized review fields,
keep the original `result.json` beside the script. Review generated code before executing an external copy.

## Tables, filters and provenance

- CSV, TSV and semicolon tables take unique headers, optional leading # lines and UTF-8, BOM-marked
  UTF-16 or GB18030. For .sqlite, .sqlite3 and .db files specify the exact ordinary table in `table`.
  Supply a checkpointed snapshot. Both readers open SQLite in immutable query-only mode.
- Choose one `filter` or `where` object. Conditions combine with AND. Use a literal, `{"eq":"pass"}`
  or `{"ne":"fail"}`. Comparisons use the source text. A null target matches a database NULL.
- For a wide table use `"y_cols":["pre","post"]` in place of y and group. Column names become series.
  Counts refer to valid cells. The record identifies each original row and column. Delimited row numbers
  use physical lines including the header and notes. SQLite ordinals start at 1 in snapshot scan order.
- `strict` rejects blanks, nonnumeric and nonfinite measurements. Explicit `exclude` recognizes
  `["","NA","N/A","NAN","NULL","ND","<LOD","-999"]` after trimming and case folding.
  `missing_tokens` replaces the list. Numeric zero is always an observation. Verify censored values with
  the study protocol before treating them as missing. No imputation is performed.
- `raw_rows`, `filtered_rows`, `filtered_out`, `included_rows` and `excluded` document the analysis population.
  A partially observed replicate cell uses its valid observations. `sampled_missing` denotes an entirely
  missing sampled cell. `absent` denotes no row for that group at a level observed in another group.
  `break_missing` is the default under exclusion. `break_shared_x` also breaks at absent levels.
  `connect` bridges missing positions. Visits absent from every group cannot be inferred from the table.

## Designs and statistical options

| Setting | Behavior |
| --- | --- |
| `bar` | One arithmetic mean per x and group. Clustered bars share zero. |
| `line` | At least two valid levels per series. Numeric and date levels ascend. A text axis requires `x_order`. |
| `scatter`, `strip` | One mark per observation. Strip charts separate tied values horizontally. |
| `box` | Inclusive interpolated quartiles, median and outermost values within 1.5 IQR. Set `show_points` to true for overlaid observations. |
| `hist` | One y measurement column, or x alone. Supply 1–200 equal-width `bins`. Default is the square root of N rounded up. |
| `heatmap` | Use x for columns, group for rows and y for cell means. Missing cells stay blank. Wide columns can define the rows. |
| `panels` | Two to four objects inherit common plotting options. Each may override source, data roles and design. N sums panel counts and may reuse the same people. |

Dates accept `2024-4-1`, `2024/04/01` and ISO timestamps with a space or T. Zoned timestamps convert to UTC.
Use `x_order` and `group_order` to list all observed categories or groups. An explicit x order uses equal spacing.
Limits are 12 categories, 12 series, 40 characters per label, 160 for titles and 96 for axis labels.
Set `dpi` to an integer from 300 to 600. At 300 dpi the 1200 × 800 canvas exports as 2400 × 1600 pixels.
Review the PDF and PNG when CJK fonts differ between hosts.

Bars and lines accept `sd` (sample SD), `sem` (SD divided by √n), `ci95` (1.96 SEM) or `ci95_t`
(Student-t 0.975 quantile times SEM with n − 1 degrees of freedom). Each estimated cell needs n ≥ 2.
Use `none` for individual measurements. With `"error":"none","y_err":"reported_sem"`, the supplied
nonnegative half-widths are drawn directly on bars, lines or scatter points. N then counts estimates.
Check independence, repeated measures and whether the supplied error is an SD, SEM or interval half-width.

Set `xscale` to `log` for numeric lines or scatter, or `yscale` to `log` for lines, scatter, strip or box.
All transformed values and interval endpoints must be positive. Bars and histograms retain a linear zero baseline.
Use `"hlines":[{"value":5,"label":"Protocol threshold"}]` and analogous `vlines` for labeled references.
A category reference must match a displayed category. Heatmaps have no threshold axes.

Derive `expectations` from the task. In addition to the example, use `expected_table`, `min_valid_n`
and `require_zero_baseline`. Column arrays check membership. Role dictionaries check the named assignments.
Set `expected_error` to `y_err` for supplied half-widths. Panel-level rules apply only to their own subplot.
Top-level N checks use the total. Other top-level rules apply to each panel.

## Contracts and completion

The result accepts named fields, lists of descriptors, object schemas with `properties` and `required`,
and `required_files` or `allowed_files` policies. Use safe relative paths. For example,

```json
{"figure_png":{"type":"file","path":"plots/fig1.png"},"caption_md":"file","N":"integer","reproduce_py":"file"}
```

Facts include `svg`, `png`, `pdf`, `caption`, `index`, `n`, `point_count`, `dpi`, `kind` and `error`.
Aliases include `figure` (PNG by default), `figure_png`, `figure_svg`, `figure_pdf`, `caption_txt`, `caption_md`,
`plot_json`, `summary_json`, `report_md`, `reproduce_py`, `N` and `sample_size`. For other field names, use
`"figure_links":{"Graphic":"svg","Count":"n"}` or repeat `--link Graphic=svg` at publication.
File restrictions may divert evidence into `work/evidence`. Audit those releases with the original work root.

Check `output_contract_check.needs_agent_mapping` after a partial result. Save the reviewed fields as an object,
such as `{"reviewed_endpoint":"Serum marker"}`, in `work/contract_values.json`. Then run

```sh
python3 -B figure.py --finalize-values work/contract_values.json --input input --work work --output output
python3 -B audit_figure.py --input input --work work --output output
```

Exit 2 signals a validation failure or an unresolved requirement. Release only after exit 0 with
`completed`, `contract_valid`, `all_present` and a review of warnings. Computed facts cannot be overwritten.
