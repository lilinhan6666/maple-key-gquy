# Verify the analysis population

## Establish the unit

Record the key, visit, endpoint, assay unit and intended population before selecting data.
Treat identifiers as text. Verify leading zeros and shared fields in both exports.
A join accepts one record per nonempty key on each side. Review missing roster and measurement entries separately.
Resolve repeated visits before a one-to-one join or use a long table with explicit visit labels for pairing.
Keep repeated measurements from one participant out of independent group comparisons.

Use `mirror` for reading copies and `roster_copy` for roster copies. Each copy must match its source as a multiset.
Check QC labels verbatim and verify that floor and ceiling use the measured endpoint's unit.
Inspect the missing, duplicate, mismatch and outlier ledgers before reading any estimate.
An outlier flag alone supplies no reason to remove a participant from a planned analysis.

## Prespecify each comparison

Use a unique `analysis_id` and a `method`. The optional `type` must agree with the method.
Name each `family` before examining the estimates. The default family is `primary`.
Report raw and Holm-adjusted probabilities together. Review adjusted pairwise comparisons separately.

| Type | Method and columns | Checks |
| --- | --- | --- |
| `describe` | `describe` with `outcome` | Review n, mean, spread and available interval |
| `group_compare` | `welch_t`, `student_t` or `mann_whitney` with `group`, `levels` and `outcome` | Fix group order and justify variance or rank assumptions |
| `group_compare` | `anova`, `welch_anova` or `kruskal` with the same fields | Inspect all arms and post hoc contrasts |
| `paired_compare` | `paired_t` or `wilcoxon` with `before` and `after` | Confirm one pair per subject and compare marginal counts |
| `correlation` | `pearson` or `spearman` with `x` and `y` | Check nonlinear patterns, ties and interval limitations |
| `ols` | `ols` with `outcome` and ordered `predictors` | The first predictor supplies the reported primary slope |
| `categorical` | `fisher` or `chi_square` with `group`, `levels`, `event` and `outcome` | Confirm event coding, risk difference and odds ratio |

Long pairs use `time`, ordered `levels` and `outcome` with a subject key. Use only complete pairs for change.
The difference between two marginal means can involve different participants.
For regression, examine HC3 intervals, observations above the 4/n Cook's distance threshold and the refit.
A RESET-2 result is a diagnostic. Review assumptions and design rank before interpreting coefficients.
A requested chi-square test switches to Fisher's exact test when any expected count is below five.
An undefined odds ratio is left unavailable. Do not manufacture a finite ratio for a zero denominator.

## Reconcile evidence

For each question, compare `n` and the unique keys in `members.csv` against `points.csv` and `exclusions.json`.
An incomplete visit can remove a patient from a paired contrast while leaving a baseline observation usable.
Check that attached labels describe the actual population and unit. Do not infer causation from a correlation.
