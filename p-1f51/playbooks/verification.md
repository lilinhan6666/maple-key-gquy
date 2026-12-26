# Verifying a bioassay figure

## Start with the original

List each occurrence of the affected label, including repeated concentrations, legend labels and reference anchors. Use the original image coordinates after orientation correction. Keep the right and bottom edges exclusive. An editable box normally covers at most 35% of the canvas. Combined editable boxes must stay within 65%. A source policy may be stricter.

| Review case | Instruction | Check after editing |
| --- | --- | --- |
| Spelling | Copy the approved literal replacement | Inspect neighboring glyphs, capitalization and spaces. |
| Translation | Require the glossary entry for each requested language | Compare line order and terminology to the approved wording. |
| Formula or symbol | Preserve each number, unit, sign and subscript | Read CO₂, μm, ±, ≤, the direction of change and the dose units from the actual pixels. |
| Long title or deletion | Use `wrap` for a balanced split or `erase` to remove only the specified lettering | Inspect the actual line break, identify any ghost marks and check curve clearance. |

Use `keep` for a reference label. Set the expected language independently of the task prose. A bilingual label needs one approved line in each language. Do not guess missing words.

## Read the pixel comparison

A local patch preserves exact RGB and alpha outside the authorized edit boxes. Its in-box change must exceed one visible channel step. The default `full_frame` route supports PNG and JPEG, including palette and grayscale PNGs. It composites transparency onto white and uses bilinear resampling for comparisons on the source grid. A changed resolution is advisory up to a 5% relative aspect-ratio difference. Localized returns use the original grid for compositing. Full translations and returns without a usable local mask keep the candidate dimensions.

The full canvas is the default. A 64×64 grid compares gently blurred luminance and non-white foreground ink. Located edits have 20 pixels of clearance. Use the [scenario targets](../SKILL.md#build-and-verify). An aspect difference above 5% or correlation below 0.65 requires a fresh candidate. The recorded changed ratio, large differences, two-pixel edge ink, alpha variation and localized damage guide visual inspection. Other discrepancies remain visible with their warning messages.

Check `candidate` for the raw return, `composite` for the decision and the top-level metrics for final pixels in `pixel_review.json`. Examine the full plot. A small change to a tick, marker or line can matter even if the averages look good. Compare every 3× original, returned and difference crop. Enter the displayed text, including line breaks. Match the approved code points exactly, including punctuation, subscripts, micro signs, Greek letters, minus signs, primes and multiplication signs. Only ordinary spacing and automatic line breaks may vary. For `wrap`, check each requested line separately. A reading of `5 µM` fails for a target of `5 μM`.

The auditor checks the attestation against the approved wording and reconstructs the strips. A responsible reviewer must still verify visual truth, clear space, legibility and the scientific interpretation.
