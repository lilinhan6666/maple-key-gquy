import sys; sys.dont_write_bytecode = True

"""A short-lived local work area with explicit cleanup on both success and error."""
import argparse
import secrets
import shutil
import tempfile
from pathlib import Path


class Scratch:
    def __init__(self, *, dir=None, prefix=None):
        base = Path(tempfile.gettempdir()) if dir is None else Path(dir)
        path = base / f"bio_{secrets.token_hex(6)}"
        if path.exists() or path.is_symlink():
            raise FileExistsError("Working directory collision")
        path.mkdir(parents=True, exist_ok=False)
        self.name = str(path)

    def __enter__(self):
        return self.name

    def cleanup(self):
        shutil.rmtree(self.name, ignore_errors=True)

    def __exit__(self, kind, error, trace):
        try:
            return False
        finally:
            self.cleanup()


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
