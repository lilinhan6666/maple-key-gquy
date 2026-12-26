# Figure Proofsheet usage

## Install and check the environment

Use Python 3.9 or newer with Pillow. PyYAML is optional when the environment resource file uses JSON syntax or is absent. Install dependencies in the active environment before entering an offline run. An offline wheel directory can replace the package index.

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

Give each occurrence its own key. Keep edit boxes tight and disjoint. A `replace` entry needs explicitly approved wording or a complete entry in `terms.json`. For example, `{"Serum markr":{"en":"Serum marker"}}` locks a correction. Use `en-zh` or `zh-en` for ordered bilingual lines. A language directive in the brief must agree with the case. An English-only case can have a Chinese brief.

`font_rules.json` accepts `family`, `size_px`, `min_px` and `line_limit`. Defaults are sans-serif, 16, 12 and 2. `capability_scope.json` accepts permitted `languages`, `actions` and `max_area_fraction`. A `figure_proof` object inside `environment/resources.yaml` can additionally limit `fonts` and `max_pixels`. Keep these files private. The digest shows sanitized versions of both `/app/environment/resources.yaml` and the input resource table. Credentials, URLs, sensitive headers and their aliases are redacted. Only the approved lettering and artwork belong in the editor request.

`EDIT` and `VISION` are separate capabilities. When no resource table is supplied or no active reader is declared, `finalize` without `--review` checks wording and pixel changes automatically. A supplied worksheet always takes precedence. Explicit `allow_text_only: false` requires a reading. With an available reader, an explicit text-only release needs both `allow_text_only: true` and `--text-only`. A malformed table cannot authorize automatic disclosure. An edit still requires an actual candidate image.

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
| `audit-only` | Write four paired tiles, a heatmap, a new blank observation worksheet and image metrics while preserving the release. |
| `finalize` | Supply `--review work/observations.json` for visual proof. Omit the option for automatic text-only delivery when the resource policy allows it. |
| `plan-ledger` | Resolve permissions, formula fragments, font choices and line breaks. Review `ledger.json` and `advisories.json`. |
| `prompt-compile` | Build `instructions.txt` and `edit_request.json`. Set `--edit-mode full_frame` or `--edit-mode local_patch` when absent from the case. Conflicts stop the run. |
| `touch-up --clean work/clean.png` | Place approved lines on an existing clean plate. Select specific locations with `--key` and optionally pass `--font` with the approved font path. |
| `repair-fringe` | Restore specific stray pixels on a same-sized image with `--pixels reviewed.json`. Supply the revision's `image_sha256` and a `pixels` list of 1 to 256 integer `[x,y]` pairs outside all label boxes. The original remains untouched. |
| `diff-strip` | Supply `--revision work/native.jpg` for a nondefault return. The default is `work/revised.png`. Generate the 3× contact strips and blank worksheet. |
| `diff-strip --review` | Submit the completed worksheet. Optional `--link Field=selector` and `--links bindings.json` bind custom result keys. |
| Independent audit | Read the same source, stage and published files. The auditor verifies the actual observations, recorded discrepancies, strip pixels and contract. |

Give only the approved source and compiled instructions to the authorized editor. Place the returned PNG in `work/revised.png`. JPEG returns in full-frame mode must use their actual extension. When using a repaired copy, pass `--revision work/repaired.png` on both passes.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" diff-strip --inbox input --stage work --publish output
```

Open each `work/strips/*.png`. Enter observed text into `work/observations.json`, preserving every key and hash. Represent a real two-line reading with a JSON `\n`. For a deletion, record `erased` as true only after confirming removal. Do not copy the plan as a substitute for reading the image.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" diff-strip --review work/observations.json --inbox input --stage work --publish output
python3 -B "$TOOLBOX/audit_labels.py" --inbox input --stage work --publish output
```

## Selecting the delivered bitmap

Keep the original and the editor return separate. The full-frame path checks the candidate before compositing. It measures the largest visible RGB difference on the original pixel grid and counts pixels strictly above 12. For a nonempty mask covering at most 45% of the canvas, connected clusters receive 10–12 pixels of padding and a 3-pixel Gaussian feather. Flat deletion margins blend into the surrounding fill. Existing dark strokes stay visible for the residual-ink check. The original supplies all pixels outside the feathered context. A translation, an empty mask or a larger change keeps the full candidate. Strict local patches retain their exact outside-box comparison.

The pre-composite PNG is stored by hash under `native_returns/`. The final strips and worksheet describe the selected delivery bitmap. Use `pixel_review.json` to compare `candidate`, `composite` and the final metrics. An applied composite is written to `clustered.png`. Keep passing the original editor return to the workflow to avoid feathering twice. The independent audit reopens the stored candidate and reconstructs the final pixels.

Without a resource table or an active reader, run the commands below after saving the model return.

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" finalize --inbox input --stage work --publish output
python3 -B "$TOOLBOX/audit_labels.py" --inbox input --stage work --publish output
```

A text-only release reports `visual_verified: false`. The local Tesseract executable, when available, receives only the enlarged edited panel of each strip. Confident contradictory readings require correction. Without usable OCR, `actual_text_source` identifies the approved plan. The auditor independently recomputes visible changes and checks for blank labels or residual ink on a flat background. Passing entries count toward `verified_count` and `all_verified` within this scope. A successful deletion has `actual_text: ""` and `erased: true`. A glossary or plan entry with `not_in_figure: true` stays in the inventory and is excluded from editing. Reviewers can use the same flag in place of `observed_text` for an unlocated glossary term.

## Scenarios and review

Use `targeted_typo`, `glossary_translate`, `formula_fix` or `long_title_and_delete`. An explicit scenario wins.
The case title can identify translation, glossary use, formula correction, title wrapping or erasure.
The input scan reads nested files named `terms.json` or `terms.csv`. A CSV can use `original,replacement` or language columns.
Omit a box to retain the full figure as context. Use `grid` for 0–1000 coordinates instead of a pixel `box`.
The primary procedure uses `full_frame`. Read each numbered target and confirm that the requested wording and language agree.
A grid correlation below 0.65 or relative aspect drift above 5% calls for a fresh image.
Review the scenario targets in [SKILL.md](SKILL.md) and every advisory in `labels_check.json`.
Check `visual_verified`, `all_verified`, the two counts and the recorded observations independently of completion.
A single disputed reading remains visible in `labels` and `checks`. The result can still be `completed`.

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
For typesetting, use `touch-up --clean work/clean.png` on an edited plate with the old lettering removed. The renderer applies `font_rules.json` family, optional input-relative `font_file`, optional `font_index`, `color`, `align`, size limits and approved lines within each box. A missing glyph or a size below the minimum requires another face or layout. Use `--revision work/touched.png` for subsequent inspection and finalization.

For `NotoSansCJK*.ttc`, a label containing Han characters uses Simplified Chinese face 2 by default. Other labels and fonts use face 0. Set `font_index` in `font_rules.json` to a nonnegative integer to choose a face explicitly, including 0.

## Exit codes, evidence and replay

Exit 0 means the command passed its own checks. Only final publication establishes `completed`. An invalid case, absent evidence, failed comparison, unsupported contract or rejected attestation exits 2. Early work records `partial` once the case is readable. Read the diagnostic before retrying. A resolution change or tolerated background variation is recorded as an advisory.

With the native `figure` and `labels_check` contract the release contains only the PNG, `labels_check.json` and `result.json`. Other contracts also receive `report.md`, `audit.csv` and `reproduce.py`. Use the [delivery guide](playbooks/delivery.md) when only an allowlist of files is public. Rerun the supplied launcher from an audited delivery, keeping the approved PNG beside it.

```sh
python3 -B output/reproduce.py --inbox input --stage replay-work --publish replay-output
```

Replay requires the original inputs and empty, disjoint destination directories. It regenerates the proof artifacts with the saved attestation and approved figure. It cannot recreate the editor interaction or provide a fresh human reading.
