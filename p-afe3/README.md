# Theme Transplant

Move a clinical serum assay presentation into a supplied institutional template. Retain the source observations and editable tables while respecting master artwork, reserved regions and local contrast.

Follow [SKILL.md](SKILL.md) for Harbor or [USAGE.md](USAGE.md) for a local case. Keep the root Python modules together.

1. Run `transplant.py inspect` and check the proposed clinical source and the design template.
2. Run `transplant.py build` to probe the layout, migrate the editable content and audit the candidate. Compare each signed chart value with the embedded worksheet. Category and horizontal tick labels move to `LOW` for negative observations.
3. Run `transplant.py verify` after reviewing the release. Append `--finalize-values FILE` for reviewed custom fields. A build can succeed with a `partial` receipt when `output_contract_check.needs_agent_mapping` still lists questions. Verification requires a complete result.

The default open release includes `adapted.pptx`, `transplant.json`, `speaker_notes.md`, `evidence_map.json`, `reproduce.py` and `result.json`. Notes retain source wording or identify a cue derived from slide content. Use the evidence map to check the template locks, slide and chart hashes and note provenance. Replay into fresh directories using the original source and template.

LibreOffice and PyMuPDF add a PDF and slide previews. The renderer has a 30-second limit. If optional rendering is unavailable, review the warning and inspect the editable deck in its intended presentation environment. List a required PDF under `required_files` to make rendering mandatory.

## Offline synthetic verification

Run the following checks from the package directory with the fixture dependencies listed in [USAGE.md](USAGE.md).

| Command | Evidence |
| --- | --- |
| `python3 -B checks_bio/guard_probes.py` | Six synthetic probes cover empty intake, a missing custom field, an invalid type, repeated mapping, a forged template manifest and a changed source brief |
| `python3 -B dryrun/run_dryrun.py` | Create two temporary decks, inspect the template, migrate serum findings and audit the saved files |
| `python3 -B -m unittest discover -s tests -v` | Exercise discovery, layout selection, independent validation, structural fallback and rendered proof handling |

The temporary fixture files are removed after each exercise. These checks concern software behavior. They provide no evidence about clinical efficacy.
