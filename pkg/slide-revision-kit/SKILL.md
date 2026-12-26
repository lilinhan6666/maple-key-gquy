---
name: slide-revision-kit
description: Create or revise an editable clinical bioassay PPTX. Use for ordered edits, native three-line tables, linked charts, speaker notes and reproducible slide histories.
---

# Slide Revision Kit

Read the assay brief, confirm units and identify the approved data for each affected treatment arm.
Keep the source evidence in `/input`. Use `/app/work` for drafts and `/app/output` for the release.
Use Python 3.9+ for revision and replay. New native tables or charts need python-pptx. PDF crops need PyMuPDF.

## 1. Inspect the source and plan revisions

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/revise.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/revise.py" inspect
```

Review `revision_digest.md` and `revision.starter.json`. Save the approved plan as `/app/work/revision.json` before building and verifying.
Keep `/input/case.json` read-only. Its `case_id` and `output_contract` always take precedence.
Each command selects `--plan FILE` first, then `revision.json` in work, then `plan.json`. Objects merge recursively and lists replace whole lists.
Use `--input`, `--work` and `--output` as aliases for `--inbox`, `--stage` and `--publish`.
Check the starter’s `source_slides` for slide titles, part names and actual presentation order.
The plan accepts `pptx`, `source` or `input_deck` for `source_deck`. Use input-relative paths.
A single explicit PPTX filename in the contract takes precedence over the plan’s `filename`.

The example revises wording and notes without changing measurements.

```json
{
  "source_deck": "trial.pptx",
  "filename": "revised.pptx",
  "revisions": [[
    {"op":"text", "slide":1, "old":"Serum CRP", "new":"Circulating CRP"},
    {"op":"notes", "slide":2, "old":"", "new":"Explain the paired denominator."}
  ]]
}
```

Check `objects.json` for shape IDs, text and notes when inspection identified one source.
If several decks are present, select one in the plan and repeat inspection to see its objects.
Use one-based slide, row, column, series and point numbers. Page references follow the current order.

For a new presentation, replace `source_deck` with `compose`. Each slide needs a heading.
Add up to five short points and an optional input figure, or choose editable measurements.
Use `table.headers` and `table.rows` for a three-line table. Keep units and denominators explicit.
Use `chart.categories` and named `chart.series` with one value per category. Choose `column`, `bar` or `line`.
A slide can combine a table and chart. See [USAGE.md](USAGE.md) for a paired example.

## 2. Build the revision history

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/revise.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/revise.py" build
```

`build` prepares the base, applies all declared rounds, compares versions and audits the candidate.
Omitting `revisions` requests one cleanup round. Review the resulting history and archived decks.
Use `text` for unique spans, preserving numeric tokens, qualifiers, styling and slide-number fields.
Use `cell` for a table or `chart` for a series point. Use `sync` with `chart_shape` to update both.
Use `notes` with empty `old` to populate a missing note. Match the prior phrase for a correction.
Use `reorder` with a complete permutation and `delete` with a current page number.

Inspect `result.json` even when the command succeeds. A pending custom mapping can return 0 with `partial`.
Read `output_contract_check.needs_agent_mapping`. Derive the answers from the approved study evidence.
Use `deck_links` for computed selectors. Save other reviewed values in `/app/work/contract_values.json`.

## 3. Verify the release

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/revise.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/revise.py" verify
```

Only when mappings are pending, append `--finalize-values /app/work/contract_values.json` to `verify`.
The same option alone rechecks and commits the supplied values. A build accepts it too.
Keep the same directories throughout the run. Review the revised result and the independent audit.

## Command Reference Table

| Main command | Evidence to examine |
| --- | --- |
| `inspect` | Source hashes, original measurements and object IDs |
| `build` | `content_map.json`, `change_log.md`, `evidence_map.json` and numbered versions |
| `verify` | Delivery hashes, contract validity, source locks and embedded workbook values |

For individual rounds, `patch`, `diff` and `pack-repro` remain available. Use `extract-figs` for source illustrations.
Open deliveries include `reproduce.py` and the shell replay kit. Rebuild in fresh folders using the original inputs.

## Pre-Delivery Audit Gate

- Compare each changed table value with the final native chart cache and embedded XLSX cell.
- Check source page positions, operations and slide XML hashes in `evidence_map.json`.
- Review the cover, notes and untouched masters. Confirm fixed text sizing on changed slides.
- Aim for 4.5:1 contrast. Review inherited colors and warnings below 4.5:1. Ratios below 3:1 block release.
- Inspect the PDF and slide PNGs when available. Set `SOFFICE_TIMEOUT` in seconds to override the 90-second default.
- Missing optional rendering produces a warning. A required PDF needs an actual render.
- Confirm `completed`, true `contract_valid`, no outstanding mappings and a successful independent audit.
- Review `sources`, `artifacts`, `uncertainty` and `warnings` before sharing the study deck.
