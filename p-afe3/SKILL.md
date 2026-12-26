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

Place `task.md` and `case.json` beside the source and template. This synthetic case protects a footer.

```json
{
  "case_id": "SERUM-24",
  "template": "clinic.pptx",
  "source_deck": "assay.pptx",
  "filename": "adapted.pptx",
  "keep_out": [[0, 6629400, 9144000, 228600]],
  "output_contract": {
    "deck": {"type":"path", "required":true},
    "slide_count": "integer",
    "background": "string"
  }
}
```

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/transplant.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/transplant.py" inspect
```

Read `template_digest.md` and `template.starter.json` before accepting automatically selected names.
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
Require at least 4.5 to 1 text contrast, including transparent table cells, and picture distortion within 2 percent.
Check the cover and inherited artwork for the case identifier. Compare all locked master, layout and theme hashes.
Check category, scatter and bubble charts against the embedded Excel values, including blanks and signs.
For negative observations, category or horizontal tick labels use `LOW` to clear the zero line.
Compare `speaker_notes.md` with source notes. A labeled presentation cue is derived from the slide when notes are absent.
Use `evidence_map.json` to trace the input, locked parts, slide and chart hashes and note provenance.
Inspect `visual_review.pdf` and `previews/slide-001.png` onward when LibreOffice and PyMuPDF are available.
LibreOffice has a 30-second limit. Optional rendering can yield `xml-only` with a warning.
A PDF listed in `required_files` needs rendered proof.

## 3. Verify and finalize

Review `result.json` after building, even when the command succeeds.
A missing custom mapping can leave `partial` with exit 0. Read `output_contract_check.needs_agent_mapping`.
Use `deck_links` for computed fields. Put remaining reviewed answers into a JSON object in the work directory.
When values are pending, append `--finalize-values /app/work/contract_values.json` to the verification command.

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
