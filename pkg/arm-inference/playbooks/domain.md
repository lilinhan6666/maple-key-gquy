# Verify a clinical comparison

## Observation unit

Confirm that the subject key, treatment level, endpoint unit and visit order agree with the study plan.
The screen records blanks, exact repeated records, extreme numeric values and mixed-type cells before derivation.
Review low-cardinality integer fields against the coding dictionary. Treatment codes rarely have a meaningful numerical spacing.

On the expanded path the primary analysis removes later exact copies. The additional sensitivity analysis retains those copies
as separate records for compatible unpaired methods. Its denominator is record-weighted. The paired analysis never manufactures
a second participant from a repeat. Check the reason recorded for each excluded subject.

## Analysis choice

| Question | Required fields | Interpretation |
| --- | --- | --- |
| Describe a measurement | `outcome` | Verify count, range, median and mean on the eligible set |
| Compare two arms | `group`, ordered `levels`, `outcome` | Welch or pooled t on means, Mann–Whitney on ranks |
| Compare several arms | `group`, ordered `levels`, `outcome` | ANOVA, Welch ANOVA or Kruskal with optional pairwise results |
| Compare paired readings | `subject` and ordered columns or visits | Follow-up minus baseline on complete pairs |
| Relate two measurements | `x` and `y` | Pearson for linear association, Spearman for monotone association |
| Adjust a slope | `outcome` and ordered `predictors` | First coefficient after the intercept is the primary slope |
| Contrast binary risks | `group`, two levels, `outcome` and `event` | First arm minus second for risk difference |

Each analysis receives its own membership. Confirm complete-pair counts separately from each visit's available-case means.
For Wilcoxon, review zero differences and tied absolute ranks. Its displayed median describes the observed differences.
For correlations, intervals use Fisher z when more than three complete observations are available.
The rank-correlation interval is approximate. Constant variables cannot define a correlation.
For sparse binary tables, confirm the actual test recorded and examine zero odds denominators.
A Cook's D value above 4/n triggers the influence check. Report the primary fit alongside any feasible sensitivity refit.
HC3 intervals address heteroscedasticity. Repeated measurements and clusters need a design that handles dependence.
Review adjusted p-values within each declared family and distinguish post-hoc corrections from primary corrections.
