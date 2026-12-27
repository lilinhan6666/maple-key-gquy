# Verifying a bioassay figure

## Start with the original

List each occurrence of the affected label, including repeated concentrations, legend labels and reference anchors. Use the original image coordinates after orientation correction. Keep the right and bottom edges exclusive. An editable box normally covers at most 35% of the canvas. Combined editable boxes must stay within 65%. A source policy may be stricter.

| Review case | Instruction | Check after editing |
| --- | --- | --- |
| Spelling | Copy the approved literal replacement | Inspect neighboring glyphs, capitalization and spaces. |
| Translation | Require the glossary entry for each requested language | Compare line order and terminology to the approved wording. |
| Formula or symbol | Preserve each number, unit, sign and subscript | Read CO₂, μm, ±, ≤, the direction of change and the dose units from the actual pixels. |
| Long title or deletion | Use `wrap` for a balanced split or `erase` to remove only the specified lettering | Inspect the actual line break, identify any ghost marks and check curve clearance. |

Give each reference label a `keep` row. An explicit `override_protected: true` affects only its authorized `replace` box. Confirm all other occurrences separately, including repeated nodes in flowcharts. Omit absent terms from instructions and record `not_in_figure: true`. For bilingual labels, read both lines in the declared order.

## Read the pixel comparison

Default `full_frame` editing retains the entire return. Compare transparent pixels over white and normalize resolution on the source grid. Only an explicit, permitted `local_composite: true` enables local blending. An actual blend, a clean plate or `local_patch` sets `strict_exterior: true`. The exact patch and clean-plate routes additionally enforce their original all-channel locks outside authorized pixels.

Blurred luminance uses a 64×64 grid with a 20 px clearance around edits. For either orientation with a long-to-short ratio ≥1.8 the long edge has 96 cells and the short edge has `max(16, round(96 × short / long))`. A 1200×320 panel uses 96×26. Aspect drift over 2% up to 5% raises an advisory. Drift above 5% or grid correlation below 0.65 stops publication. Bounded jitter and paper-tone compensation affect only the comparison grid. The output pixels remain untouched.

| Code | Trigger and inspection |
| --- | --- |
| `OUTSIDE_EDIT_DRIFT` | Exclude each editable box plus 2 px. In strict mode flag an 8-connected cluster of 16 or more pixels with a channel delta above 12. In native mode compare both directions within ±2 px on the full canvas. Join nearby pixels by 3×3 dilation and count only the original residuals above 45. A cluster of at least 24 counts. Unlocated editable items reduce this check to a warning. |
| `RETAINED_LABEL_MUTATED` | In a located `keep` box use the same strict or tolerant difference. Flag at least 0.5% of the area rounded down, with a minimum of 4 strict or 12 native pixels. |
| `RESIDUAL_ERASE_INK` | Estimate each image’s paper from its own 3 px outer ring. Look for at least 4 residual text pixels and at least 8% retention above 18 channel levels. |
| `ERASE_CUT_LINE` | Separate boundary-connected strokes from text when a path crosses the box. Check for a nearly flat fill cutting away over 80% of the original path. Trace every crossing manually. |

Inspect the 12 px context in `audit_strips/`. For a wide banner also inspect `margin-left.png` and `margin-right.png` in `tile_review.json`. Verify edge ticks, arrowheads and raised negative exponents. Use the exact middle panel in `strips/` for transcription.

Check `candidate` for the raw return, `composite` for the decision and the top-level metrics for final pixels in `pixel_review.json`. Examine the full plot. A small change to a tick, marker or line can matter even if the averages look good. Compare every 3× original, returned and difference crop. Enter the displayed text, including line breaks. Match the approved code points exactly, including punctuation, subscripts, micro signs, Greek letters, minus signs, primes and multiplication signs. Only ordinary spacing and automatic line breaks may vary. For `wrap`, check each requested line separately. A reading of `5 µM` fails for a target of `5 μM`.

The auditor checks the attestation against the approved wording and reconstructs the strips. A responsible reviewer must still verify visual truth, clear space, legibility and the scientific interpretation.

Copy `readback_template.json` to `readback.json` for each new image. Empty slots remain unobserved. An omitted digest binds to the current image, while any supplied digest must match the final output or its corresponding strip. Read `blocking_defects` independently of matching text. A disputed or stale reading, missing visual check or blocking pixel defect yields `needs_review` with exit 0 when the contract is complete.
