# Theme Transplant

The main workflow is `inspect`, `build` and `verify`. Editable charts retain their source categories, series and embedded workbook. The category labels of signed plots sit below the plot. `speaker_notes.md` preserves supplied speaker notes and offers an identified presentation cue when no note was supplied. `evidence_map.json` traces source slides, template locks, workbook digests and speaker-note provenance. `reproduce.py` can rebuild the migrated presentation offline. The Office timeout defaults to 90 seconds.

## Problem & Scope

A clinical bioassay team needs to present an approved dose-response study in an institutional template. The source and destination use different aspect ratios, and the template places a logo near the title and a footer below the main content. A transparent table that was clear on a white slide may become unreadable against a dark background. The migration must preserve the values, repeated observations and original images while keeping the table editable.

Theme Transplant assigns separate roles to the approved source deck and the destination template. The operator confirms the intended design, protected regions and output contract. The program calculates the available area and creates one destination slide per source slide. The scientific findings, units and supporting images come from the supplied material. The workflow covers supported native text, simple tables and embedded pictures.

## Toolbox/Auditor Architecture & Limits

The root entry point, `transplant.py`, supports an inventory step followed by template probing, optional media extraction and slide adaptation. The inventory writes a digest and suggested case into the work directory. The migration honors explicitly named files. When a selection is absent, template discovery favors POTX files and names that identify a master, template or theme. A source or draft name helps identify the content deck. A reviewer should confirm these roles when several candidates match.

The probe resolves the first master, selected layout, slide dimensions, theme colors and any layout color override. It reads the solid background and decorative shapes inherited from the master and layout. It combines visible decoration bounds with user-supplied clearance rectangles and records a usable content region. A changed source or template invalidates an existing probe. The optional media inventory records the source role, package part, file size and digest for each embedded image.

The layout engine measures text, tables and pictures within the selected region. It retains source order and cell contents, including repeated concentrations. A populated placeholder gets explicit slide-local position and extent. Empty sample placeholders are omitted. Wrapped titles use a middle vertical anchor and a fitted size from 14 to 28 points. Fixed text sizing avoids automatic shrinkage on a different computer. Pictures retain their original encoded content and use proportional dimensions.

The adapter supports a native Open XML path for supported objects when python-pptx is unavailable. A supplied PowerPoint template file can also use this path. The master, layout and theme XML are protected by part-specific hashes. Template sample slides are replaced with the actual clinical content. Permanent branding belongs on a master or layout that the presentation retains.

The independent `audit_ooxml.py` program reopens the input decks and delivered presentation. It checks the layout relationship and original template parts, content order, picture proportions and required clearances. It evaluates text and table contrast against the effective background. It also checks for an exposed internal case identifier on the cover. A successful unrestricted publication includes the adapted PPTX, a migration index and a machine-readable receipt. The index binds the selected layout and visual review to the presentation.

The contract can specify fields by schema, named descriptor or required-field list. The release records input paths, hashes, output artifacts and any reviewed custom mappings. An incomplete mapping remains visible until the required values are supplied. The independent check verifies the proposed values against their declared types and reopens the scientific evidence before committing the result.

If LibreOffice and PyMuPDF are available, the output can include a PDF and a PNG for each slide. A required PDF needs a successful conversion. Missing optional rendering records a warning and an XML-only review. A blank page or missing slide is a separate integrity issue. Complex charts, merged cells, unusual backgrounds and tightly packed source material may need an approved source revision or another layout. Confirm line breaks with the intended fonts.

## Offline Synthetic Verification Table

These are offline synthetic checks with invented serum measurements and dose-response panels. They are not official scores. Counts describe the included exercises and give no indication of clinical performance.

| Module | Cases | Evidence examined |
| --- | ---: | --- |
| `test_fallback.py` | 6 | Standard-library migration, template discovery, merged-cell handling and proof requirements |
| `test_template_probe.py` | 6 | Inherited backgrounds, reserved regions, probe freshness, title geometry and layout selection |
| `test_transplant.py` | 18 | Content preservation, XML locks, contrast, image proportions and rendering checks |
| `test_chart_transfer.py` | 4 | Native and portable chart migration, negative labels, notes and workbook tampering |
| `test_delivery.py` | 1 | Three-step execution, speaker notes, replay and a rehashed evidence map |
| `test_work_plan.py` | 1 | Read-only intake, plan precedence, protected fields, independent audit and replay in fresh directories |
| `checks_bio/guard_probes.py` | 6 | Empty intake, missing field, invalid type, repeated mapping, forged source hashes and altered brief |

Run `python3 -B checks_bio/guard_probes.py` from the package directory for the six adversarial probes. Run `python3 -B dryrun/run_dryrun.py` to create a synthetic source and template, migrate the observations and audit the release. Both exercises use temporary files and intentionally exercise the structural review path. Use `python3 -B -m unittest discover -s tests -v` for the unit suite.
