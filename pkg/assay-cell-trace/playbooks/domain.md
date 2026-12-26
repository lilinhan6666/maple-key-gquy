# Review a normalized assay

## Establish the unit of observation

Identify the participant, visit, specimen and assay batch before combining exports.
Include the replicate identifier when two measurements at the same visit are intentional.
Declare the grain as `aggregate` for summaries. A group mean and a reported spread cannot recover individual values.

## Check scale and classification

| Class | Typical detailed states | Review action |
| --- | --- | --- |
| `observed` | `observed` | Preserve exact decimal zeros, signs and uncertainty |
| `missing` | `blank`, `missing`, `sentinel` | Review empty strings, supplied codes and the legacy −999 sentinel |
| `not_detected` | `not_detected` | Keep ND separate from zeros and unknown values |
| `censored` | `below_lod`, `below_loq`, `above_uloq`, `censored`, `interval` | Preserve direction, available limit or both interval endpoints |
| `invalid` | `invalid`, `unit_error` | Inspect raw text and the declared dimension before correction |

The marker `<LOD` alone gives no numerical limit. Read the protocol before supplying a threshold.
Compare `2 ng/mL` with `0.002 mg/L`. An upper censor status and a lower censor status carry different information.
A concentration inequality stores its converted limit in the `_bound` column, leaving the measurement itself empty.
The `__direction` column retains the inequality symbol. Closed ranges use `__lower` and `__upper`.

Unit symbols are case sensitive. Check that `1 mW` becomes `0.001 W` and `1 MW` becomes `1000000 W`.
A square or inverse square multiplies the scale exponent by 2 or −2. One inverse square centimetre equals 10000 inverse square metres.
The supported powers use superscripts or caret notation on metre units with milli, centi, micro or nano prefixes.
Molarity can be expressed with M or mol/L. A mass-to-molar conversion needs molecular information outside this workflow.
For a temperature of 37 ± 0.2 °C, check for 310.15 ± 0.2 K. Apply the offset to both ends of an interval.

## Check row dispositions

`exact` compares normalized quantities, spreads and all other fields. It holds an entire key when records disagree.
`hold` routes any repeated complete key to the conflict table. Incomplete keys stay separate for manual review.
`most_complete` counts informative text and observed, non-detected or censored measurements. Different top-scoring rows stay in conflict.
`authority` ranks sources by a declared priority list. Review the winning row against every superseded source coordinate.
A superseded reading is retained in the ledger. The workflow never builds a new record by filling blanks from losing rows.
