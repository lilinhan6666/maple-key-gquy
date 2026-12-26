# Slide Revision Kit

Revise editable PowerPoint slides for a clinical bioassay review. Trace a corrected CRP concentration from the table through every affected chart point and the embedded workbook. Keep a version history and a replayable record of the approved edits.

Start with [SKILL.md](SKILL.md) for the Harbor workflow. [USAGE.md](USAGE.md) includes a local case, note creation, chart updates, reordering and replay. Run `revise.py inspect`, `revise.py build` and `revise.py verify` in that order. The build applies all declared rounds and records the comparisons. A pending custom answer can produce a partial receipt with exit 0. Supply checked answers through `verify --finalize-values`. The independent disk checker is `audit_revisions.py`. Keep the Python modules together at the package root.

A successful unrestricted delivery includes the revised presentation, archived versions, `content_map.json`, `change_log.md`, `evidence_map.json`, `reproduce.py`, a shell replay kit and `result.json`. A working LibreOffice and PyMuPDF installation also produces a PDF and slide PNGs. Office conversion has a 90-second timeout by default. Without a renderer the result records the scope of structural verification. Check any outstanding `output_contract_check.needs_agent_mapping` entries before using the release.

For a new deck, python-pptx creates editable three-line tables and signed column, bar or line charts. The independent audit reads their cells and checks chart labels and values against the embedded workbook. Inspect the evidence map for slide positions, operations, XML hashes and WCAG contrast. Resolved editable text requires at least 4.5:1. Review inherited styles that remain unresolved.

## Offline synthetic verification

Run from this package directory with the fixture dependencies listed in [USAGE.md](USAGE.md).

| Command | Evidence |
| --- | --- |
| `python3 -B checks_bio/guard_probes.py` | Six synthetic probes cover empty intake, a missing field, a wrong value type, repeated mapping, a modified change log and an altered source brief |
| `python3 -B dryrun/run_dryrun.py` | Build a temporary serum trial deck, apply an approved text correction and check the delivered version |
| `python3 -B -m unittest discover -s tests -v` | Exercise native editing, numerical synchronization, packaging, rendering and tamper detection |

The probes and dry run generate their own data and clean up their working files. These checks do not assess a clinical treatment or establish that a particular slide is legible on the intended projector.
