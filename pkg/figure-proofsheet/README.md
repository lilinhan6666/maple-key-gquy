# Figure Proofsheet

Verify edited serum marker panels, dose-response labels and scientific symbols using the original image and approved wording. Use [SKILL.md](SKILL.md) for a complete Harbor example and [USAGE.md](USAGE.md) for local paths, review methods and localized rescue.

Start with `proof.py inspect`. The native editor receives a full canvas and a numbered set of language-locked instructions. The local tools prepare those instructions, register the returned bitmap and produce tiled comparisons and enlarged label strips. No external editing service is invoked by the toolbox.

The digest displays redacted resource tables. Without a resource table or an active VISION reader, `finalize` checks the approved wording and pixel changes. It reads the edited 3× crops with local Tesseract when available. Each checked string identifies its source, and `visual_verified` remains false without an independent visual reading. EDIT alone cannot confirm wording. Whole-canvas editing is the default. Explicit, permitted `local_composite: true` enables feathering of localized regions. Use `touch-up --clean work/clean.png` to typeset approved lines on an existing clean plate. The independent audit rebuilds the composite from the saved candidate.

The label report distinguishes actual observations from approved text. Review `visual_verified`, `verified_count` and the warnings even when the delivery status is `completed`. A disputed reading, unobserved text or blocking pixel defect yields `needs_review` with a complete inventory and exit 0. Use `readback_template.json` to transcribe the final image. A stage with no reported evidence cannot establish a verified transcription.

Run these local commands from the package directory with Python 3.9+, Pillow 10.1+, PyYAML and fontTools for the full offline test suite.

```sh
python3 -B checks_bio/guard_probes.py
python3 -B dryrun/run_dryrun.py
python3 -B -m unittest discover -s tests -v
```

The seven guard probes are offline synthetic checks of intake, tampering and result mapping. The demonstration uses a synthetic serum panel and a controlled edit. Neither constitutes an official score or clinical validation.
