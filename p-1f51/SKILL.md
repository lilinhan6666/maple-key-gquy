---
name: figure-proofsheet
description: Plan, execute, and independently verify clinical and bioassay figure text corrections, confirmed Chinese or bilingual glossary translations, scientific formula notation, and clean erasures using native full-canvas image editing with clean-plate Pillow typesetting rescue and editable SVG support.
---

# Figure Proofsheet

Correct labels on existing clinical and bioassay figures (`PNG`, `JPEG`, or editable `SVG`) without altering plotted curves, error bars, significance brackets, or color encodings.
Keep `/input` read-only, intermediate diagnostics in `/app/work`, and final deliverables in `/app/output` (default clean 3-file release: `figure.png`, `labels_check.json`, `result.json`).
Budget 64 requests / 900 seconds and reserve at least 150 seconds for strip inspection and contract verification. Every command accepts `--input/--inbox`, `--work/--stage`, and `--output/--publish`.

## Non-Negotiable Guardrails

1. **Scope-driven language lock**: derive the output edition strictly from `capability_scope.json` (`requested_language_mode`, `language_mode`, `output_language`, `target_language`) and `case.json`. Never translate an English-locked figure merely because `task.md` is written in Chinese; conversely, enforce Chinese whenever `requested_language_mode: "zh"` is declared.
2. **Literal Unicode & qualifier fidelity**: copy target code points verbatim—distinguish `μ` (U+03BC) vs `µ` (U+00B5), `−` (U+2212) vs `-`, `×` vs `x`, `°C` vs `℃`, `′` vs `'`, `CO₂` vs `CO2`, `±`, and `≤`. Never drop doses, sample sizes, time points, or assay qualifiers to make text fit.
3. **Protected terms & absent entries**: preserve every `keep_as_english` / `protected_terms` acronym from multi-section `terms.json` untouched; mark glossary terms missing from the artwork with `"not_in_figure": true` so they appear in accounting without triggering spurious edits.
4. **Honest visual verification**: populate `readback.json` exclusively from real inspection of the rendered pixels; never copy planned strings into observed readback.

---

## Step 1 — Read-Only Discovery & Work Plan

```sh
TOOLBOX=/skills/weekly-skill
[ -f "$TOOLBOX/proof.py" ] || TOOLBOX=.
python3 -B "$TOOLBOX/proof.py" inspect
```

Read `/input/task.md`, `case.json`, `capability_scope.json`, `font_rules.json`, `terms.json`/`terms.csv`, and `/app/work/figure_digest.md` (which displays redacted `resources.yaml` exposing `EDIT` vs `VISION` capabilities and env-var pointers like `api_key_env` while stripping literal secrets).
Author `/app/work/figure.json` from real figure content—never submit an unreviewed `figure.starter.json`. Boxes (`[left, top, right, bottom]`, exclusive right/bottom) are optional for full-canvas editing; supply distinct keys or anchor notes for repeated strings:

```json
{
  "artwork": "panel.png",
  "language": "en",
  "scenario": "targeted_typo",
  "labels": [
    {"key": "title", "action": "replace", "box": [12, 8, 432, 55],
     "original": "Serum markr (μg/mL)", "replacement": "Serum marker (μg/mL)"}
  ]
}
```

| Scenario | Execution Policy | Advisory Grid / Color Targets |
| --- | --- | ---: |
| `targeted_typo` | Fix only the named spelling in the locked edition; keep surrounding ticks, axes, and units untouched | `0.88` / `0.92` |
| `glossary_translate` | Translate every visible node using confirmed multi-section mappings; keep `keep_as_english` acronyms verbatim | `0.78` / `0.85` |
| `formula_fix` | Preserve wide-banner aspect ratio and baseline ticks; verify subscripts, superscripts, Greek symbols, and signs | `0.88` / `0.92` |
| `long_title_and_delete` | Split long titles cleanly across two balanced semantic lines (never split value+unit or `(n = 6)`); erase authorized threshold cleanly | `0.84` / `0.90` |

For bilingual panels, set `"language": "bilingual"` and honor `language_order` (defaulting to Chinese above English on the same anchor, without generating extra unrequested language files). Freeze the ledger and compile prompts:

```sh
python3 -B "$TOOLBOX/proof.py" plan-ledger
python3 -B "$TOOLBOX/proof.py" prompt-compile
```

Review `/app/work/ledger.json` and `/app/work/edit_prompt.md`. See [typography and prompt notes](playbooks/typography_and_prompts.md) for symbol code points and wrapping guidance.

---

## Step 2 — Edit Artwork (Native Full-Canvas First, Clean-Plate Rescue When Needed)

### Primary Channel: Full-Canvas Native Editing (`full_frame`)
Submit the unmodified source image together with `/app/work/edit_prompt.md` to the mounted `EDIT` model and store the complete returned PNG at `/app/work/revised.png`. Structure direct editor instructions around this template:

> Edit the attached scientific figure while preserving exact canvas aspect ratio, data curves, error bars, arrows, color palette, axis ticks, and all unlisted text. Apply ONLY these numbered changes (do not render numbers or quotes): (1) At [region/anchor], replace exact text "OLD" with "NEW", matching peer typography, weight, color, and baseline with the specified line break; (2) Remove "OBSOLETE" at [region] and reconstruct the local background texture seamlessly with zero ghost ink. Output only [target language] plus protected acronyms [list], with no watermarks or added annotations.

### Precision Rescue Channel: Clean-Erase + Per-Glyph Pillow Typesetting (`touch-up --clean`)
If small subscripts (`CO₂`, `10⁻³`, `μ`) or dense CJK strokes stay blurred after native editing, overlay a coordinate grid (`proof.py grid`), ask the image model to **erase only the target lettering and restore background texture with zero new text** (`clean.png`), and typeset deterministically (locking exterior pixels to `0` changes and resolving missing glyphs per character via Unicode cmap fallback; `NotoSansCJK*.ttc` defaults to Simplified Chinese face `index=2` unless `font_rules.json` sets `font_index`):

```sh
python3 -B "$TOOLBOX/proof.py" grid
python3 -B "$TOOLBOX/proof.py" touch-up --clean /app/work/clean.png
```

Inspect `/app/work/touched.png` and pass `--revision /app/work/touched.png` into audit and finalization. Editable `.svg` inputs follow the native XML text-node update route automatically.

---

## Step 3 — Pixel Audit, Targeted Repair & Independent Sign-Off

```sh
python3 -B "$TOOLBOX/proof.py" audit-only
python3 -B "$TOOLBOX/proof.py" diff-strip
```

- **Aligned local compositing**: for localized edits (`<= 45%` changed area outside `glossary_translate`, unless `capability_scope.json` forbids compositing or declares `model_only`), the auditor searches integer translations `dx, dy` in `[-4, 4]`, matches per-patch border-ring median RGB tone, expands changed clusters by `10–12 px`, and applies a `3 px` Gaussian feather onto the original so small shifts never leave visible seams. Full glossary translations and scope-locked model-only cases retain the whole candidate.
- **Visual inspection & bounded repair**: examine `/app/work/diff_heatmap.png`, 2×2 quadrants (`audit_tiles/`), and 3× comparison strips (`audit_strips/` and `strips/`). Only `grid_corr < 0.65`, aspect drift `> 5%`, or missing required files hard-fail; scenario thresholds and 2-pixel border ink stay non-blocking in `warnings[]`. Run 1–2 focused repair rounds if any glyph or ghost stroke remains, locking accepted regions.
- **Deliver & verify**: record real pixel readings in `/app/work/readback.json` (accepting list, `rows`, `labels`, or `checks` — e.g. `[{"key": "title", "observed": "..."}]`; keep `/app/work/observations.json` as the blank worksheet generated by `diff-strip`; hashes optional; declared `not_in_figure: true` entries stay accounted without failing visible reviews; stale hashes downgrade cleanly to warnings with `visual_verified: false` rather than deadlocking) and finalize; without a vision reader, omit `--review` (and do not write `readback.json`) to run local Tesseract or honest semantic-and-pixel sign-off (`visual_verified: false`):

```sh
python3 -B "$TOOLBOX/proof.py" finalize --review /app/work/readback.json
# Without a mounted VISION reader: python3 -B "$TOOLBOX/proof.py" finalize
python3 -B "$TOOLBOX/audit_labels.py" --stage /app/work
```

If `output_contract_check.needs_agent_mapping` lists custom fields, write reviewed JSON values to `/app/work/contract_values.json` and run:

```sh
python3 -B "$TOOLBOX/proof.py" --finalize-values /app/work/contract_values.json
python3 -B "$TOOLBOX/audit_labels.py" --stage /app/work
```

Confirm `/app/output/figure.png`, `labels_check.json` (`case_id`, `labels`, `all_verified`, `verified_count`, `visual_verified`), and `result.json` (`status: "completed"`, `contract_valid: true`, `all_present: true`) on disk before finishing. See [USAGE.md](USAGE.md).
