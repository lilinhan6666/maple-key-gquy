# Assay Cell Trace

## Problem & Scope

A serum marker export can contain patient IDs with leading zeros, measurements in several concentration units, threshold symbols and a separate line for each assay batch. A second export may repeat a result in another unit or disagree about the reported spread. A numeric conversion that discards the raw cell makes these situations difficult to distinguish. This package keeps a source coordinate for every data cell and explains which rows enter the accepted table.

The input is one or more CSV or TSV files with matching cleaned headings. Each row can describe an individual observation or an aggregate assay summary. The study owner specifies the grain, the identifier fields, the batch boundaries and the measurement units. Each row of an aggregate file remains a summary. The package performs no population inference, estimates no missing measurements and never assumes a participant count from the number of exported rows.

## Toolbox/Auditor Architecture & Limits

Four commands share a dedicated work directory. The first records the source hashes, exact case identifier, encoding, header repairs and row counts. The second preserves each original field alongside the cleaned text and its repair history. The third converts only declared measurements. The last resolves repeated keys, builds a candidate release and calls a separate checker before replacing any verified delivery. The source directory remains read-only. A stage whose inputs or prerequisites have changed cannot be silently reused.

The numeric path uses decimal arithmetic. A value written as 1.20×10⁻³ mW becomes 0.00000120 W. Changing from square centimetres to square metres uses the square of the length scale. For surface density the exponent reverses the direction. Temperature offsets apply to readings and bounds. A reported spread moves only by the unit scale, preserving the original meaning of the uncertainty.

A measurement receives one of five classes and a detailed state. Measured zero, missing data, non-detection, censoring and malformed input remain distinguishable. An accidental missing code of zero triggers a warning and leaves a measured zero intact. Explicit permission is required to treat a listed zero as missing. The bound column stores a converted threshold when supplied. For a symbolic limit without a supplied number it remains empty. Ambiguous visit dates retain their original spelling. Soft range checks identify readings for human review without clipping or deleting them.

Deduplication uses complete composite keys, including all batch identifiers. The exact policy compares normalized values and spreads. The hold policy sends repeated complete keys to review. The most complete policy prefers the record with more informative fields. The authority policy applies a declared source order. In both ranked policies, contradictory top-ranked rows stay in review. The row table identifies representatives for equivalent and superseded records, while the coordinate ledger preserves every competing field.

The independent auditor uses the standard library and imports no producer modules. It reopens the raw sheets, recomputes repairs, conversions, partition decisions and warnings, then checks the report, both audit tables, data exports, ledger, replay sources and output fields. The default bundle includes a standalone reproduction program that can rebuild the release from unchanged inputs in a new directory. When an explicit file list limits publication, the omitted evidence stays in the work directory for the same replay checks.

The unit catalog is finite. Unsupported suffixes remain visible as unit errors. Conversions between mass and molar concentration require additional scientific information. Date order and the authority ranking must come from the study records. The tool cannot determine which assay run was valid solely from a repeated identifier.

## Offline Synthetic Verification Table

The following results are offline synthetic checks and are not official scores. The fixtures use invented serum, dose, IC50 and assay instrument readings. They do not establish suitability for clinical decisions.

| Test module | Passed | Failed | Skipped | Checks exercised |
| --- | ---: | ---: | ---: | --- |
| `test_cleaning.py` | 11 | 0 | 0 | Source coordinates, Unicode repair, repeated batches, aggregate summaries and tampered evidence |
| `test_grid_guards.py` | 7 | 0 | 0 | UTF-16, temperature offsets, case-sensitive units, stage integrity and failed binding retries |
| `test_assay_policies.py` | 9 | 0 | 0 | Zero protection, five classes, bounds, unit powers, duplicate policies, restricted output and standalone replay |
| `test_work_plan.py` | 1 | 0 | 0 | Read-only intake, plan precedence, protected fields, independent audit and replay in fresh directories |
| **Total** | **28** | **0** | **0** | Complete local discovery |

Run `python3 -B -m unittest discover -s tests -v` from the package directory to repeat the checks. The separate `python3 -B dryrun/run_dryrun.py` exercise uses the guide's JSON example and temporary directories. Its four rows contain sixteen source cells, three accepted records and one equivalent duplicate. It verifies the preserved zero, the converted detection limit and the date advisory. A second run through the published replay program produces the same delivery bytes. The temporary data and generated outputs are removed when the exercise finishes.

The six offline synthetic probes in `checks_bio/guard_probes.py` exercise empty intake, a missing study field, invalid typing, repeat finalization, altered scientific evidence and a revised source. They are local guardrail checks and provide no official score.
