---
name: theme-transplant
description: Move a clinical bioassay presentation into an existing PowerPoint template. Use for editable slide migration, protected branding, layout changes and independent checks of scientific content.
---

# Theme Transplant

Use the approved clinical deck as the source of findings and a second presentation as the design reference.
Keep the original files in `/input`, working evidence in `/app/work` and the release in `/app/output`.
Allow 64 calls and 900 seconds for inspection, planning, migration, verification and contract mapping.
Use version 3.9 or newer of `python3`. A standard-library OOXML adapter handles supported slides when python-pptx is unavailable.

## 1. Inspect the two presentations

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/transplant.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/transplant.py" inspect
```

Review `template_digest.md` and `template.starter.json`. Save the approved plan as `/app/work/template.json` before building and verifying.
Keep `/input/case.json` read-only. Its `case_id` and `output_contract` always take precedence.
Each command selects `--plan FILE` first, then `template.json` in work, then `plan.json`. Objects merge recursively and lists replace whole lists.
Use `--input`, `--work` and `--output` as aliases for `--inbox`, `--stage` and `--publish`.
Check the starter’s `source_slides` for slide titles, part names and actual presentation order.
The plan accepts `pptx`, `source` or `input_deck` for `source_deck`. Use input-relative paths.
A single explicit PPTX filename in the contract takes precedence over the plan’s `filename`.

The example protects the template footer during migration.

```json
{
  "template": "clinic.pptx",
  "source_deck": "assay.pptx",
  "filename": "adapted.pptx",
  "keep_out": [[0, 6629400, 9144000, 228600]]
}
```

Explicit assignments take precedence. Discovery favors POTX files and template, master or theme names.
Confirm the roles against the brief, especially when several decks contain the same assay.
Use `layout` for a one-based layout on the first master. The default is its first blank layout or its last layout.

## 2. Build the editable deck

Express `keep_out` rectangles as left, top, width and height in English Metric Units, 914400 per inch.
Keep permanent branding on the master or layout. The migration replaces sample slides with source slides.
Prefer a solid RGB or resolvable theme background for headers, footers and logo clearance.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/transplant.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/transplant.py" build
```

The build probes the template, migrates the source, then checks the candidate and its evidence.
Inspect `profile.json` for the background, reserved zones and clear rectangle marked `safe`.
Confirm that each populated placeholder has its own geometry and unused title boxes are gone.
Check wrapped, vertically centered titles between 14 and 28 points and inspect the smallest body text.
Aim for 4.5:1 contrast, including transparent table cells. Review warnings below 4.5:1.
Ratios below 3:1 or picture distortion above 2 percent block release.
Check the cover and inherited artwork for the case identifier. Compare all locked master, layout and theme hashes.
Check category, scatter and bubble charts against the embedded Excel values, including blanks and signs.
For negative observations, category or horizontal tick labels use `LOW` to clear the zero line.
Compare `speaker_notes.md` with source notes. A labeled presentation cue is derived from the slide when notes are absent.
Use `evidence_map.json` to trace the input, locked parts, slide and chart hashes and note provenance.
Inspect `visual_review.pdf` and `previews/slide-001.png` onward when LibreOffice and PyMuPDF are available.
LibreOffice defaults to 90 seconds. Set `SOFFICE_TIMEOUT` to override it. Optional rendering can yield `xml-only` with a warning.
A PDF listed in `required_files` needs rendered proof.

## 3. Verify and finalize

Review `result.json` after building, even when the command succeeds.
A missing custom mapping can leave `partial` with exit 0. Read `output_contract_check.needs_agent_mapping`.
Use `deck_links` for computed fields. Put remaining reviewed answers into a JSON object in the work directory.
Only when mappings are pending, append `--finalize-values /app/work/contract_values.json` to `verify`.
The same option alone rechecks and commits the supplied values. A build accepts it too.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/transplant.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/transplant.py" verify
```

## Command Reference Table

| Step | Review | Follow-up |
| --- | --- | --- |
| `inspect` | Check input roles and constraints | Confirm the starter against the brief |
| `build` | Inspect the editable PPTX, `transplant.json` and any previews | Adjust the approved layout for dense content |
| `verify` | Reopen source, template and release | Supply missing values or required proof and repeat verification |

Retain `reproduce.py` with the open release. See [USAGE.md](USAGE.md) for replay into fresh directories.
Confirm `completed`, true `contract_valid`, an empty mapping list and an independent audit exit of zero.
Review `sources`, `artifacts`, `change_record`, `uncertainty` and `warnings`.
