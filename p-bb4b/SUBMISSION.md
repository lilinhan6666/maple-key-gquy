# Slide Revision Kit

The `inspect`, `build` and `verify` commands cover a complete revision. The composition plan can include an editable three-line table and a native chart with an embedded workbook. The delivery gate evaluates solid text colors against their backgrounds at 4.5:1 and flags unresolved styles for review. `evidence_map.json` connects each final slide to the original position, chart workbook and approved operations. `reproduce.py` rebuilds those rounds from the original inputs. The Office timeout defaults to 90 seconds.

## Problem & Scope

A clinical team corrects a follow-up serum CRP value in a presentation before an assay review. The table, chart cache and embedded workbook all contain copies of the observation. A reviewer also requests a new explanation of the paired denominator in the speaker notes. Editing only the visible number could leave a different value in the workbook that supplies the chart the next time a researcher opens it.

Slide Revision Kit applies a sequence of approved changes to native PowerPoint objects and archives the versions. The source can be a supplied PPTX or a brief set of slide headings, points and original images. The author identifies the intended slides, old values, new values and the scope of each correction. The software checks those instructions against the available evidence. It cannot establish whether a newly supplied measurement reflects the actual assay.

## Toolbox/Auditor Architecture & Limits

The root entry point, `revise.py`, captures the attachment inventory and writes a starter case and digest. Once a source is specified, inspection preserves the initial presentation as version zero. The object index exposes the native shape identifiers, text runs and any existing note text. Inspection leaves missing notes absent. A separate media command exports embedded images or a selected region of a supplied PDF.

Each patch applies one ordered list of operations to the preceding version. One-based slide positions follow the current presentation order. Native shape identifiers select the relevant object. A text edit can cross adjacent styled runs. A unique original phrase can locate a text box when its shape identifier is omitted. Text fields that carry a dynamic slide number remain independent of the surrounding wording.

A synchronized numerical correction specifies a table cell, chart shape, series and point. The tool locates the matching range and worksheet cell, checks the prior value and applies the authorized update. When multiple points change in the same chart, the final comparison uses the resulting workbook. The checks also cover neighboring cached points, so an existing disagreement elsewhere in that series can still invalidate the candidate. Formula-backed values require a review of the source calculation.

An explicit notes edit can populate a missing speaker-note body. Existing text requires a matching original phrase. The affected text frames use fixed sizing. Untouched slides retain their original XML, and changes to unrelated master or layout parts are detectable. Reordering and deletion track the original positions and references to shared resources. The revision history identifies changed parts between versions.

The separate `audit_revisions.py` program opens the original inputs and the delivered archive. It checks expected edits, slide positions, formatted runs, worksheet values, locked content and replay instructions. An unrestricted release includes every deck version, the final editable deck, a change log, a content map, a replay kit and the machine-readable result. Replay needs the original evidence and the saved round sequence. Custom values supplied separately at finalization need their own review.

The contract can declare required fields, nested descriptors and required or allowed files. Result fields can refer to computed values using named selectors. An unresolved custom field remains visible in the mapping list. A values file can complete the mapping while the calculation and source fingerprints remain protected. The verifier reads the assembled release before the result is committed.

LibreOffice runs with an isolated user profile when local rendering is available. PyMuPDF reads each page and produces slide previews. A required PDF needs a real render. When optional conversion is unavailable, the review records a warning and its XML-only scope. An actual blank slide or an unexpected page count requires investigation. Inspect fit and readability on the intended fonts and display before presenting.

## Offline Synthetic Verification Table

The following exercises use invented biomarker observations and temporary PowerPoint files. They are offline synthetic checks and are not official scores. Counts describe the test cases included in this package.

| Module | Cases | Evidence examined |
| --- | ---: | --- |
| `test_composition.py` | 10 | Generated presentations, image crops, rendering and page verification |
| `test_operations.py` | 20 | Ordered revisions, styled text, chart and worksheet consistency, speaker notes and page positions |
| `test_release_integrity.py` | 5 | Review hashes, replay code, additional output files and publication retries |
| `test_measurements.py` | 3 | Native tables, signed chart categories, workbook consistency and modified values |
| `test_delivery.py` | 2 | Contrast, three-step execution, replay and a rehashed evidence map |
| `test_work_plan.py` | 1 | Read-only intake, plan precedence, protected fields, independent audit and replay in fresh directories |
| `checks_bio/guard_probes.py` | 6 | Empty intake, missing mapping, wrong value type, repeated overwrite, changed revision log and modified brief |

Run `python3 -B checks_bio/guard_probes.py` from the package directory to exercise the six probes. Run `python3 -B dryrun/run_dryrun.py` for a separate temporary serum trial revision and disk audit. Use `python3 -B -m unittest discover -s tests -v` for the unit suite. The demo and probes deliberately exercise the structural path without a system Office renderer. Their fixtures provide no clinical efficacy assessment.
