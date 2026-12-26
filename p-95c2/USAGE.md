# Moving a serum assay deck into an institutional template

## Installation and case layout

Use Python 3.9 or newer with the supplied root modules intact. Install python-pptx for the native object adapter.
The standard-library Open XML adapter can also handle the supported content. LibreOffice with PyMuPDF enables
rendered proofs. Synthetic presentation fixtures require python-pptx and Pillow.

Keep original files in `/input`, working evidence in `/app/work` and published files in `/app/output`.
For local use, put `task.md`, `clinic.pptx`, `assay.pptx` and this `case.json` in `input`.
The sample reserves a quarter-inch footer on a 10 by 7.5 inch canvas.

```json
{
  "case_id": "SERUM-24",
  "template": "clinic.pptx",
  "source_deck": "assay.pptx",
  "keep_out": [[0, 6629400, 9144000, 228600]],
  "filename": "trial.pptx",
  "output_contract": {
    "type": "object",
    "properties": {"File":{"type":"path"},"Pages":{"type":"integer"},"background":{"type":"string"}},
    "required": ["File","Pages","background"]
  },
  "deck_links": {"File":"deck","Pages":"slide_count"}
}
```

Explicit source and template names take precedence. Where names are absent, the adapter gives preference to POTX files
and filenames containing template, master or theme. It treats draft, starting and source names as likely content decks.
Review the selections in `template.starter.json` before proceeding, especially if multiple candidates match.
The required roles must resolve to two distinct files.

## Local workflow

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/transplant.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/transplant.py" inspect --inbox input --stage work --publish output
python3 -B "$TOOLBOX/transplant.py" build --inbox input --stage work --publish output
python3 -B "$TOOLBOX/transplant.py" verify --inbox input --stage work --publish output
```

| Action | Review |
| --- | --- |
| `inspect` | Read the digest and starter proposal. Empty intake writes only work records. |
| `build` | Review the template probe, native slide migration, evidence and rendering warnings. |
| `verify` | Reopen the original and published packages, check the contract and compare the signed measurements. |

The lower-level `probe-template`, `extract-media` and `adapt-slides` commands remain available for diagnosis.
Use `extract-media` to compare the two image inventories by role, original part and SHA-256.

Use `layout` to select a one-based layout within the first master. The default is its first blank layout, or its last layout
when no blank choice exists. Keep permanent artwork on the master or layout. The adapter replaces sample slides.
Supply extra `keep_out` areas as integer left, top, width and height values, with 914400 units per inch.
After changing the input, repeat intake and build from the updated source.

## Fit and scientific fidelity

Compare each assay title, sign, unit, qualifier and repeated observation against the corresponding source slide.
Supported objects include editable text, unmerged tables, native charts and embedded PNG or JPEG images.
Verify the reading order of grouped content. Retain an embedded XLSX for each chart and one plot family per frame.
Category charts, scatter plots and bubble charts retain their labels, titles, missing readings and numeric values.
Negative observations move category or horizontal tick labels to `LOW`. The auditor compares the chart caches
with their worksheet ranges and checks the entire workbook against the source. Supply self-contained source
charts for externally linked data, and approved still images for non-editable diagrams.
Titles wrap within their assigned region, use a middle vertical anchor and fit within 14 to 28 points.
A populated placeholder has its own position and dimensions. Empty placeholders are omitted.
Inspect text contrast on transparent cells as well as the original image proportions.

An unrestricted release with successful rendering includes `visual_review.pdf` and `previews/slide-001.png` onward.
The review entry ties the proofs to the exact deck. LibreOffice has a 90-second timeout by default.
An unavailable or timed-out optional renderer records `xml-only` and a warning.
List the PDF under `required_files` when a rendered proof is mandatory. Use `render_pdf` to select a PDF filename.
Keep the work directory for independent verification when `allowed_files` diverts other files to `work/evidence`.

## Notes, evidence and independent replay

Open contracts include `speaker_notes.md`, `evidence_map.json` and `reproduce.py` beside the presentation,
`transplant.json` and `result.json`. Compare each note body with the slide it accompanies. When no source note
exists, the Markdown export identifies the source-derived presentation cue. Check the evidence map for
source files, locked master and layout parts, slide and chart hashes and the provenance of each note.

Replay the open release with the original inputs and fresh work and output directories. For the default Harbor
locations, run `python3 -B /app/output/reproduce.py --inbox /input --stage /app/work-replay --publish /app/output-replay`.
For a local release, replace the script path with `output/reproduce.py` and supply local roots. Pass
`--finalize-values work/contract_values.json` when the replay needs reviewed custom answers.

## Contract, completion and local checks

Supply a JSON Schema, a map of named field descriptors or `required_fields` with an optional file policy.
Use `deck_links` or `adapt-slides --link Name=selector` to request a computed field. Common selectors include
`deck`, `slide_count`, `layout`, `background`, `index`, `checksum` and `render_mode`.
Inspect `output/result.json` after adaptation. If `output_contract_check.needs_agent_mapping` lists custom fields,
place their reviewed values in a single JSON object in `work/contract_values.json`.
Computed values and integrity metadata remain protected. Apply the object and audit the revised release.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/transplant.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/transplant.py" verify --finalize-values work/contract_values.json --inbox input --stage work --publish output
```

A build with pending custom values may return 0 and a `partial` receipt. Inspect the mapping list after each build.
Verification checks the final fields strictly. Exit 2 calls for correction of the identified input, field or proof.
A release needs `completed`, true `contract_valid` and the expected file inventory.
Read `sources`, `change_record`, `artifacts`, `uncertainty` and `warnings` before distributing the deck.

Run `python3 -B dryrun/run_dryrun.py`, `python3 -B checks_bio/guard_probes.py` and
`python3 -B -m unittest discover -s tests -v` from the package directory for offline synthetic verification.

Set `SOFFICE_TIMEOUT` to the desired conversion limit in seconds. The default is 90.
