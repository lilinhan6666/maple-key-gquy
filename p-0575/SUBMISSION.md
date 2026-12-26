# Cohort Ledger

## Problem & Scope

A serum assay export can carry a different denominator from the treatment roster. A participant may lack a follow-up visit, have a reading outside the agreed QC range or appear in a second export of the same table. A count from the largest file cannot explain which observations contributed to a change estimate. Cohort Ledger connects each reported analysis to the participant keys, measurements and exclusion rules that produced it.

The toolbox accepts delimited tables and closed SQLite snapshots. A study can start with a single table, named queries or a cardinality-checked reconciliation of roster and assay records. The study plan names the subject, the roles of each field, derived endpoints and the questions to answer. Synthetic examples use serum markers, coded treatment arms and exposure measurements. The user supplies the scientific design and measurement units.

The original descriptive workflow remains available for a single endpoint. It compares the full eligible population with a view that excludes values beyond within-arm IQR fences. Small arms retain every eligible observation. This comparison makes the impact of flagged readings visible without changing the primary population.

## Toolbox/Auditor Architecture & Limits

Five actions separate source selection from inference and publication. The scan records input identities and starts a partial receipt. The join stage validates key cardinality and reconciles mirrors by value and multiplicity. It records source rows, column profiles, named query results and screening ledgers. A repeated key on either side of a one-to-one join stops reconciliation. Missing matches remain visible in the exclusion record. A mirror contributes no additional participants.

SQLite connections open immutable snapshots in read-only mode with query-only enforcement. An authorizer permits reads and a defined set of scalar, aggregate and window functions. The reader rejects active sidecars and WAL format. Query parameters can carry selection values. Derived fields use a restricted expression tree with arithmetic and named mathematical functions. A missing operand can leave an endpoint unavailable while preserving the other fields on that record.

Analysis runs once per declared question. Complete pairs determine the after-minus-before estimate. Marginal means retain their own denominators. Independent comparisons support equal-variance, unequal-variance and rank procedures. Multiple-arm comparisons include adjusted pairwise contrasts. Association results include Fisher-z intervals where defined. Regression records HC3 uncertainty, influential observations, a sensitivity refit when estimable and a RESET-2 diagnostic. Binary comparisons retain the event table and switch from chi-square to Fisher's exact test when expected counts are sparse.

The plot stage checks membership before placing markers. Each analysis has its own panel and coordinate rows. Delivery collects the analytic table, exclusion and membership ledgers, estimates, plot, Markdown tables, source trace, replay program and machine-readable answers. The contract controls field names and types. Only an explicit allowed-file list diverts extra evidence to the work area. A checker can reconstruct the complete inventory from those two locations.

The independent numerical checker opens the original tables and reconstructs the selected observations. It calculates statistics separately from the fitting routines and tests denominators, effects, intervals, probabilities and included subject keys. Shared input and formatting routines define the data representation. The checker also compares the exact expected tables, SVG, report, replay program and receipt with the saved files. Input hashes detect source changes. Numerical checks can still identify incorrect estimates when an artifact has no stored digest.

Prespecified inference requires NumPy and SciPy. Many-to-many joins, unresolved repeated visits and arbitrary Python expressions fall outside the workflow. Singular designs, constant measurements and sparse samples can limit inference. A warning documents an unavailable quantity. A contract requiring a numeric answer cannot be fulfilled by a missing estimate. An internally consistent release still depends on a suitable study design, correct units and a justified comparison family.

## Offline Synthetic Verification Table

These counts come from an offline run of the included synthetic cases. They are not official scores. The tests check data handling and implementation behavior using invented observations. They provide no evidence about the effectiveness of a treatment.

| Module | Passed | Failed | Skipped | Checks |
| --- | ---: | ---: | ---: | --- |
| `test_analysis.py` | 9 | 0 | 0 | Group, paired, correlation, regression and categorical calculations, eligibility and independent numerical checks |
| `test_cohort_flow.py` | 9 | 0 | 0 | Reconciliation, mirror agreement, field mapping, altered files and byte-identical custom replay |
| `test_endpoint_edges.py` | 14 | 0 | 0 | Exclusion reasons, limits, precision, Unicode input, stage integrity and failed retries |
| `test_protocol.py` | 8 | 0 | 0 | Read-only SQL, derivation, restricted files, membership checks and tampered estimates |
| `test_work_plan.py` | 1 | 0 | 0 | Read-only intake, plan precedence, protected fields, independent audit and replay in fresh directories |
| Total | 41 | 0 | 0 | Standalone discovery from the package directory |

Run `python3 -B -m unittest discover -s tests -v` to repeat the checks. Run `python3 -B dryrun/run_dryrun.py` to create sixteen temporary serum records with one missing follow-up. The exercise checks fifteen complete pairs, audits the saved release and compares the rebuilt bundle byte for byte. Temporary inputs, work files and plots are removed when the exercise ends.

The six offline synthetic probes in `checks_bio/guard_probes.py` exercise empty intake, a missing study field, invalid typing, repeat finalization, altered scientific evidence and a revised source. They are local guardrail checks and provide no official score.
