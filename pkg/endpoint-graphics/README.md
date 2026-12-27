# Endpoint Graphics

Endpoint Graphics turns a clinical endpoint or laboratory measurement table into an editable SVG, a vector PDF,
a print PNG and a bilingual caption. The SVG is built with the Python standard library. The audit reopens the
input, recalculates statistics, parses plotted geometry and checks the exported page and raster.

Read [SKILL.md](SKILL.md) for the workflow and [USAGE.md](USAGE.md) for a runnable missing-visit example,
the chart specification, contract bindings and an independent redraw. [SUBMISSION.md](SUBMISSION.md)
reports the offline comparison using synthetic data. The software is distributed under the [MIT License](LICENSE.txt).

## Quick start

Use Python 3.9+, PyMuPDF, resvg-py and Pillow for the complete verification suite.
PyMuPDF also provides the PNG fallback. Place the brief, case and source data under `input`.

```sh
python3 -B figure.py inspect --input input --work work --output output
# Read work/figure_digest.md and write work/chart_spec.json using the task and dictionary.
python3 -B figure.py build --input input --work work --output output --spec work/chart_spec.json
python3 -B audit_figure.py --input input --output output
```

Check `output/result.json` for completion and warnings. With a restrictive file list, pass the original
`--work work` to the auditor so that it can also examine retained evidence. Keep the source read-only.
Review the independent observation unit, missing codes, group definitions and print labels.

## Offline checks

```sh
python3 -B -m unittest discover -s tests -v
python3 -B checks_bio/guard_probes.py
python3 -B dryrun/run_dryrun.py
python3 -B checks_bio/ablation_audit.py
```
