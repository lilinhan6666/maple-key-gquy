"""Core library for pv-paper-deck evidence-first paper-to-slides generation and auditing."""

import sys

sys.dont_write_bytecode = True

__all__ = ["ingest_and_profile", "deck_builder", "render_and_audit"]
