# Figure Proofsheet usage

## Install and check the environment

Use Python 3.9 or newer with Pillow. The offline suite uses the scalable default face in Pillow 10.1+ and a temporary font collection built with fontTools. PyYAML is optional when the environment resource file uses JSON syntax or is absent. Install dependencies in the active environment before entering an offline run. An offline wheel directory can replace the package index.

```sh
python3 -B -m pip install Pillow PyYAML
python3 -B dryrun/run_dryrun.py
python3 -B -m unittest discover -s tests -v
```

Run these commands from the package root. The dry run creates a synthetic serum panel, an enlarged model return and a known test transcription in temporary storage. It invokes the real review and audit commands, checks the receipt and removes its temporary directory. No image service is contacted.

## Files and paths

| Location | Contents |
| --- | --- |
| Package root | The atomic producer, independent audit entry point and focused helpers for wording, pixels, input and publication |
| `playbooks/` | [Review rules](playbooks/verification.md) and [contract handling](playbooks/delivery.md) |
| `tests/` | Synthetic clinical fixtures and regression tests |
| `/input` | Read-only `task.md`, `case.json`, original image and optional specifications |
| `/app/work` | Source inspection, plan, editor request, returned image, proofs, observations and restricted evidence |
| `/app/output` | Requested PNG and verified delivery files |

For a local rehearsal use three new sibling directories named `input`, `work` and `output`. Supply `--inbox input --stage work --publish output` after the chosen producer subcommand or audit entry point. The aliases `--input`, `--work` and `--output` select the same roots. Keep the stage for any subsequent audit. Never reuse an output directory for a different case.

## Describe an approved edit

Run `inspect` before writing `work/figure.json`. Use `work/plan.json` as a fallback or pass `--plan FILE` to use another approved plan. The input case keeps its original identity and contract. Use the editable fields in this two-label example. Select coordinates on the source after applying its orientation. This example assumes an image at least 480 by 260 pixels.

```json
{
  "case_id": "IC50-22",
  "language": "en",
  "artwork": "panel.png",
  "filename": "reviewed.png",
  "edit_mode": "full_frame",
  "labels": [
    {"key":"title","action":"replace","box":[12,8,432,55],"original":"Serum markr","replacement":"Serum marker"},
    {"key":"axis","action":"keep","box":[180,224,337,256],"original":"Dose (nM)"}
  ],
  "output_contract": {"File":"string","Count":"integer","warnings":"array"},
  "proof_links": {"File":"figure","Count":"reviewed"}
}
```

Give each occurrence its own key. Register every flowchart node, including repeated wording. Give protected occurrences an explicit `keep` row. `retain` and `delete` normalize to `keep` and `erase`. A single authorized `replace` with an explicit pixel `box` may set `override_protected: true`. Keep the global protection list intact. A missing or unlocated box, another action or a changed qualifier fails planning. Mark absent terms with `not_in_figure: true` so they stay out of the edit prompt. Keep edit boxes tight and disjoint. A `replace` entry needs explicitly approved wording or a complete entry in `terms.json`. For example, `{"Serum markr":{"en":"Serum marker"}}` locks a correction. Use `en-zh` or `zh-en` for ordered bilingual lines. A language directive in the brief must agree with the case. An English-only case can have a Chinese brief.

`font_rules.json` accepts `family`, `size_px`, `min_px` and `line_limit`. Defaults are sans-serif, 16, 12 and 2. `capability_scope.json` accepts permitted `languages`, `actions` and `max_area_fraction`. A `figure_proof` object inside `environment/resources.yaml` can additionally limit `fonts` and `max_pixels`. Keep these files private. The digest shows sanitized versions of both `/app/environment/resources.yaml` and the input resource table. Credentials, URLs, sensitive headers and their aliases are redacted. Only the approved lettering and artwork belong in the editor request.

`EDIT` and `VISION` are separate capabilities. When no resource table is supplied or no active reader is declared, `finalize` without a worksheet runs the permitted pixel checks and attempts local OCR. A supplied worksheet always takes precedence. Explicit `allow_text_only: false` requires a reading. With an available reader, an explicit text-only release needs both `allow_text_only: true` and `--text-only`. A malformed table cannot authorize automatic disclosure. An edit still requires an actual candidate image.

## Commands

Use the container root if present. The examples below fall back to the current package directory.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" inspect --inbox input --stage work --publish output
python3 -B "$TOOLBOX/proof.py" plan-ledger --inbox input --stage work --publish output
python3 -B "$TOOLBOX/proof.py" prompt-compile --inbox input --stage work --publish output
```

| Subcommand | Operation and optional flags |
| --- | --- |
| `inspect` | Write `figure_digest.md` and `figure.starter.json`, even with no boxes. Freeze available source hashes in `inspection.json` for a complete case. |
| `audit-only` | Write four paired tiles, a heatmap, a fresh blank `readback_template.json` and image metrics while preserving the release. |
| `finalize` | Supply `--review work/observations.json` for visual proof. Omit the option for automatic text-only delivery when the resource policy allows it. |
| `plan-ledger` | Resolve permissions, formula fragments, font choices and line breaks. Review `ledger.json` and `advisories.json`. |
| `prompt-compile` | Build `instructions.txt` and `edit_request.json`. Set `--edit-mode full_frame` or `--edit-mode local_patch` when absent from the case. Conflicts stop the run. |
| `touch-up --clean work/clean.png` | Place approved lines on an existing clean plate. Select specific locations with `--key` and optionally pass `--font` with the approved font path. |
| `repair-fringe` | Restore specific stray pixels on a same-sized image with `--pixels reviewed.json`. Supply the revision's `image_sha256` and a `pixels` list of 1 to 256 integer `[x,y]` pairs outside all label boxes. The original remains untouched. |
| `diff-strip` | Supply `--revision work/native.jpg` for a nondefault return. Use `work/candidate.png`, falling back to `work/revised.png`. Generate the 3× contact strips and blank worksheet. |
| `diff-strip --review` | Submit the completed worksheet. Optional `--link Field=selector` and `--links bindings.json` bind custom result keys. |
| Independent audit | Read the same source, stage and published files. The auditor verifies the actual observations, recorded discrepancies, strip pixels and contract. |

Give only the approved source and compiled instructions to the authorized editor. Place the full-canvas PNG in `work/candidate.png` or the legacy `work/revised.png`. JPEG returns in full-frame mode must use their actual extension. When using a repaired copy, pass `--revision work/repaired.png` on both passes.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" diff-strip --inbox input --stage work --publish output
```

Open the middle panel of each `work/strips/*.png` and transcribe it before consulting the ledger. Both `audit-only` and `diff-strip` create `work/readback_template.json` with the final image digest, zoom 3, keys, actions and strip digests. Save a copy as `work/readback.json`. An unfilled `observed_text: null` or `erased: null` remains unconfirmed. Absent terms carry only the presence flag and identifiers. The original `work/observations.json` format and command below still work.

A short dictionary such as `{"title":"Serum marker","old":{"erased":true}}` or an ordered list also works. Omitted digests bind to the current delivery. A digest at either the document or item level must match the final file. A pre-composite digest becomes stale if the output bytes change. Represent a real two-line reading with a JSON `\n`. For a deletion, record `erased` as true only after confirming removal. Do not copy the plan as a substitute for reading the image.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" diff-strip --review work/observations.json --inbox input --stage work --publish output
python3 -B "$TOOLBOX/audit_labels.py" --inbox input --stage work --publish output
```

## Selecting the delivered bitmap

Keep the original and the editor return separate. The primary `full_frame` route keeps the entire edit and resizes to the source grid if necessary. Only explicitly enabled and permitted `local_composite: true` can trigger registration, tone matching and feathering. Localized changes above 12 affecting at most 45% of the canvas are eligible. Whole-figure translations bypass this procedure. A `local_patch` must preserve every outside byte, including alpha.

Normal images use a 64×64 correlation grid. At a long-to-short ratio of 1.8 or more, the long side has 96 cells and the short side has at least 16, scaled proportionally. Wide panels get left and right margin triptychs in `audit_strips/`, listed under `margin_strips` in `tile_review.json`. Context strips add 12 px around a located crop. The exact `strips/` remain unchanged.

The pre-composite PNG is stored by hash under `native_returns/`. The final strips and worksheet describe the selected delivery bitmap. Use `pixel_review.json` to compare `candidate`, `composite` and the final metrics. An applied composite is written to `clustered.png`. Keep passing the original editor return to the workflow to avoid feathering twice. The independent audit reopens the stored candidate and reconstructs the final pixels.

Without a resource table or an active reader, run the commands below after saving the model return.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" finalize --inbox input --stage work --publish output
python3 -B "$TOOLBOX/audit_labels.py" --inbox input --stage work --publish output
```

A text-only release always reports `visual_verified: false` and `status: "needs_review"`. If available, Tesseract reads the enlarged edited panel of each strip. The report preserves measured text, including disagreements. Without a reading, a text entry has `actual_text: null`, `actual_text_source: "unobserved"` and `verified: false`. Only a located, pixel-checked deletion without conflicting OCR or residual ink can count as a successful automatic erasure. Declared absences remain separate. A reviewer may flag an unlocated term as absent.

## Scenarios and review

Use `targeted_typo`, `glossary_translate`, `formula_fix` or `long_title_and_delete`. An explicit scenario wins.
The case title can identify translation, glossary use, formula correction, title wrapping or erasure.
The input scan reads nested files named `terms.json` or `terms.csv`. A CSV can use `original,replacement` or language columns.
Omit a box to retain the full figure as context. Use `grid` for 0–1000 coordinates instead of a pixel `box`.
The primary procedure uses `full_frame`. Read each numbered target and confirm that the requested wording and language agree.
A grid correlation below 0.65 or relative aspect drift above 5% calls for a fresh image.
Review the scenario targets in [SKILL.md](SKILL.md) and every advisory in `labels_check.json`.
Check `visual_verified`, `all_verified`, the two counts and the recorded observations independently of completion.
A disputed reading remains visible in `labels` and `checks` and yields `needs_review`. Inspect `defects` and `blocking_defects` for `OUTSIDE_EDIT_DRIFT`, `RETAINED_LABEL_MUTATED`, `RESIDUAL_ERASE_INK` and `ERASE_CUT_LINE`. See [pixel thresholds](playbooks/verification.md).

## Localized rescue

Use these commands after the initial `diff-strip` when one or two glyphs remain unclear.
Use the same approved edited base and round for both commands. Round 3 allows one more targeted repair.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" crop-context --round 2 --key title --revision /app/work/revised.png
```

Inspect `crops-2/title.png` and its instructions. Save the authorized square return as `crops-2/title.edited.png`.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" compose-crops --round 2 --revision /app/work/revised.png
python3 -B "$TOOLBOX/proof.py" audit-only --round 2 --revision /app/work/composite-2.png
```

Feathering stays inside the approved region. For a small artifact on an already edited PNG use `touch-up --repairs work/repairs.json`.
The repair file contains `image_sha256` and an array named `repairs`. Each item names a `key` and a pixel `box` within the label.
Supply either `rgb` with three bytes or `clone_from` with donor coordinates. The result is `touched.png`.
For typesetting, use `touch-up --clean work/clean.png` on an edited plate with the old lettering removed. The renderer applies `font_rules.json` family, optional input-relative `font_file`, optional `font_index`, `color`, `align`, size limits and approved lines within each box. An explicit `color`, `color_hex` or `rgb` takes precedence. Otherwise the foreground channel medians in each source box determine the ink. An empty foreground uses RGB (24, 41, 56). A missing glyph or a size below the minimum requires another face or layout. Use `--revision work/touched.png` for subsequent inspection and finalization.

For `NotoSansCJK*.ttc`, a label containing Han characters uses Simplified Chinese face 2 by default. Other labels and fonts use face 0. Set `font_index` in `font_rules.json` to a nonnegative integer to choose a face explicitly, including 0.

## Exit codes, evidence and replay

Both `completed` and `needs_review` publish the full agreed inventory with `contract_valid: true` and `all_present: true`. Publication and independent verification each exit 0 for either consistent receipt. Raster completion requires `all_verified: true`, `visual_verified: true` and an empty `blocking_defects`. Editable SVG uses exact XML serialization checks. Read `warnings` and `uncertainty` before accepting a release. Missing contract values, invalid evidence, broken exact pixel locks, correlation below 0.65 or aspect drift above 5% stop delivery with exit 2. A partial contract can be completed with `--finalize-values` without changing the original verification decision.

With the native `figure` and `labels_check` contract the release contains only the PNG, `labels_check.json` and `result.json`. The optional `report.md`, `audit.csv` and `reproduce.py` are generated only when requested. Use the [delivery guide](playbooks/delivery.md) when only an allowlist of files is public. Rerun the supplied launcher from an audited delivery, keeping the approved PNG beside it.

```sh
python3 -B output/reproduce.py --inbox input --stage replay-work --publish replay-output
```

Replay requires the original inputs and empty, disjoint destination directories. It regenerates the proof artifacts with the saved attestation and approved figure. It cannot recreate the editor interaction or provide a fresh human reading.
