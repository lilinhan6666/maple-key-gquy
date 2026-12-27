import sys; sys.dont_write_bytecode = True

"""Build and audit one invented serum study without retaining any generated files."""
import argparse
import runpy
from pathlib import Path


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    root = Path(__file__).resolve().parents[1]
    helpers = runpy.run_path(str(root/"checks_bio"/"guard_probes.py"))
    with helpers["Scratch"]() as directory:
        helpers["exercise"](Path(directory), smoke=True)
    if Path(directory).exists():
        raise RuntimeError("Unreleased temporary study data")
    print("PASS: synthetic clinical evidence and independent audit")


if __name__ == "__main__":
    main()
