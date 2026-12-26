# Revising a clinical biomarker presentation

## Environment and inputs

Keep the root Python modules together. Use Python 3.9 or newer for the native Open XML workflow.
Install python-pptx to author new editable data views and PyMuPDF for PDF crops.
LibreOffice and PyMuPDF together enable PDF and PNG proofs. The Office conversion timeout defaults to 90 seconds.
The synthetic tests also use python-pptx, openpyxl and Pillow to construct sample presentations.

Use separate directories for original data, working files and publication. Defaults are `/input`, `/app/work` and `/app/output`.
For a local study, put `trial.pptx`, `task.md` and `case.json` in `input`. Resolve the slide order, object IDs and
current values from the original deck before applying this example. All page, row, column, series and point numbers start at one.

```json
{
  "case_id":"CRP-07",
  "source_deck":"trial.pptx",
  "filename":"final.pptx",
  "revisions":[[
    {"op":"text","slide":1,"shape":2,"old":"Serum CRP","new":"Circulating CRP"},
    {"op":"sync","slide":2,"shape":4,"row":2,"column":2,"old":"2.5","new":1.75,"chart_shape":5,"series":1,"point":1},
    {"op":"notes","slide":2,"old":"","new":"Discuss the paired denominator."}
  ]],
  "output_contract":{"File":"string","K":"integer"},
  "deck_links":{"File":"deck","K":"revision_count"}
}
```

## Inspect, build and verify

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/revise.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/revise.py" inspect --inbox input --stage work --publish output
python3 -B "$TOOLBOX/revise.py" build --inbox input --stage work --publish output
python3 -B "$TOOLBOX/revise.py" verify --inbox input --stage work --publish output
```

| Command | When to use it |
| --- | --- |
| `inspect` | Read the inventory, identify native objects, capture v0 and review existing speaker notes |
| `build` | Prepare the base, apply ordered changes, compare snapshots and package the audited candidate |
| `verify` | Check the release against original evidence, optionally adding reviewed answers with `--finalize-values` |
| `extract-figs` | Export embedded images or pass `--pdf report.pdf --page 1 --region 0 0 216 144 --dpi 300` for a crop in PDF points |
| `patch` | Apply the next declared round or, with no preset rounds, provide an operation array via `--edits edits.json` |
| `diff` | Compare two versions and review changed package parts, slide XML and page mapping |
| `pack-repro` | Verify the final workbook, create the release and archive every version and its replay instructions |
| `rebuild` | Reconstruct from the original inputs and the saved `--rounds` file, sibling links and page mapping |

Inspection leaves missing notes absent. A `notes` operation can create a body with `"old":""`.
For existing notes specify the matching original phrase. Use `cell` for a table edit and `chart` for a chart point.
Use `sync` for a common value in a native table and a chart. After multiple updates to the same chart, check each final
cache value against its worksheet cell. Inspect fixed sizing on modified text and preserve existing slide-number fields.

A three-slide case may use this round to move an appendix, edit the new second page and remove the original middle page.

```json
[
  {"op":"reorder","order":[3,1,2]},
  {"op":"text","slide":2,"old":"Serum CRP","new":"Circulating CRP"},
  {"op":"delete","slide":3}
]
```

The expected positions of the original pages become `[2,null,1]`. The three main commands cover a complete case.
Use the lower-level commands above for explicit control over each round.

## Compose editable study results

Use `compose` in place of `source_deck` for a new deck. This synthetic case places a native three-line table and
a column chart side by side on the second slide. Omitting `revisions` runs one cleanup round automatically.

```json
{
  "case_id": "CRP-024",
  "compose": [
    {"heading": "Fasting samples at week 4"},
    {
      "heading": "Serum CRP fell in the active arm",
      "points": ["Change from baseline by randomized arm"],
      "table": {
        "headers": ["Arm", "Change (mg/L)"],
        "rows": [["Control", 0.3], ["Active", -1.4]]
      },
      "chart": {
        "type": "column",
        "categories": ["Control", "Active"],
        "series": [{"name": "CRP change (mg/L)", "values": [0.3, -1.4]}]
      }
    }
  ],
  "output_contract": {"deck": "string", "slide_count": "integer"}
}
```

Supply rectangular rows and unique category and series names. Every series needs a finite numeric value for each category.
Choose `column`, `bar` or `line`. Signed axes place labels low to keep them clear of zero.
The auditor compares the category labels, series names and numeric cache to the original plan and the embedded worksheet.
It checks all three table rules and rejects extra cell lines. Use strings for precision-sensitive display text such as `"2.50"`.
A slide may use up to five short points and a PNG or JPEG figure. Keep bitmap figures on separate pages from editable data views.

Compare slide XML hashes, source positions, changes and contrast findings in `evidence_map.json`.
Resolved editable text requires a contrast ratio of at least 4.5:1. Inspect inherited colors that cannot be resolved.
Verify clinical meaning, axis units and legibility on the final slide previews.

## Map the contract and inspect the result

Use JSON Schema `properties` and `required`, named descriptors, or `required_fields` with the file policy.
Automatic selectors include `deck`, `slide_count`, `revision_count`, `checksum`, `index`, `history`, `reproduce` and `render_mode`.
Use `deck_links` or `pack-repro --link Name=selector` for a renamed value. A requested PDF in `required_files` needs a real render.
Otherwise, optional renderer unavailability appears in `warnings` and `content_map.json`. With rendering, review the PDF and slide PNGs.

Inspect `output_contract_check` in `output/result.json`. For example, if the study requires `analysis_population`, save
`{"analysis_population":"Participants with both scheduled CRP measurements"}` in `work/contract_values.json` after checking the protocol.
Use the following step for custom values. Computed fields, original identifiers and integrity metadata remain protected.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/revise.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/revise.py" verify --finalize-values work/contract_values.json --inbox input --stage work --publish output
```

A build with a pending custom field can exit 0 and record `partial`. Inspect the receipt before verifying.
Invalid edits, evidence mismatches and unresolved required files still need correction. Exit 2 reports a failed check.
For a pending mapping keep the same work directory and validate the new result. A release needs `completed` and true `contract_valid`.
Explicit `allowed_files` can divert the remaining evidence to `work/evidence`. Keep that directory for the auditor.

## Replay and offline verification

From the package directory run `python3 -B dryrun/run_dryrun.py`, `python3 -B checks_bio/guard_probes.py` and
`python3 -B -m unittest discover -s tests -v`. The demo and six synthetic probes work in temporary directories.
For an unrestricted release, supply the original study inputs and fresh work and publication directories.

```sh
python3 -B /app/output/reproduce.py --inbox /input --stage /app/work-replay --publish /app/output-replay
```

Append `--finalize-values /app/work/contract_values.json` when the replay requires reviewed study answers.
The existing shell launcher remains available as `sh output/reproduce.sh input replay-work replay-output`.
Check every reconstructed version against the saved slide mapping and the scientific evidence.

Set `SOFFICE_TIMEOUT` to the desired conversion limit in seconds. The default is 90.
