import sys; sys.dont_write_bytecode = True

"""Exercise the CLI in the fixture directory with isolated package imports."""
import contextlib
import io
import os
import importlib
import subprocess
import runpy
import tempfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
MODULES = tuple(p.stem for p in ROOT.glob("*.py"))
PACKAGE = {}
LAUNCH = subprocess.run
ScratchBase = runpy.run_path(str(ROOT/"_scratch.py"))["Scratch"]


class Scratch(ScratchBase):
    """Use the local test volume on Windows when the system temp drive is redirected."""
    def __init__(self, **options):
        if os.name == "nt" and "dir" not in options:
            try:
                super().__init__(dir=ROOT/"tests", **options)
                return
            except OSError:
                # A read-only installation can still exercise the full suite.
                return super().__init__(**options)
        super().__init__(**options)


def environment(folder):
    base = str(Path(folder).resolve())
    return dict(os.environ, PATH="", TMP=base, TEMP=base, TMPDIR=base)


@contextlib.contextmanager
def isolated_imports(nested):
    """Restore package bindings while retaining the interpreter's ordinary library imports."""
    previous = {k: sys.modules.pop(k) for k in MODULES if k in sys.modules}
    try:
        sys.modules.update(PACKAGE)
        if nested:
            sys.modules.pop("_m3", None)
        yield
        if not nested:
            PACKAGE.update({k: sys.modules[k] for k in MODULES if k in sys.modules})
    finally:
        for key in MODULES:
            sys.modules.pop(key, None)
        sys.modules.update(previous)


def audit_or_launch(argv, *args, **kwargs):
    # Execute the real checker with fresh contract state. Dedicated -S tests
    # and replay still cover the independent interpreter and import boundary.
    start = 3 if len(argv) > 2 and argv[2] == "-S" else 2
    if (len(argv) > start and argv[0] == sys.executable and argv[1] == "-B"
            and Path(argv[start]) == ROOT/"audit_revisions.py"):
        return command(Path.cwd(), argv[start:], nested=True)
    return LAUNCH(argv, *args, **kwargs)


def command(cwd, args, *, stdlib=False, nested=False):
    argv = [str(arg) for arg in args]
    if stdlib:
        return subprocess.run([sys.executable, "-B", "-S", *argv], cwd=cwd, timeout=40,
                              capture_output=True, env=environment(cwd))
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.callback(os.chdir, Path.cwd())
        os.chdir(cwd)
        stack.enter_context(patch.dict(os.environ, environment(cwd)))
        stack.enter_context(patch.object(tempfile, "tempdir", str(Path(cwd).resolve())))
        stack.enter_context(patch.object(sys, "path", [str(ROOT), *sys.path]))
        stack.enter_context(patch.object(sys, "argv", argv))
        stack.enter_context(isolated_imports(nested))
        stack.enter_context(patch("shutil.which", return_value=None))
        stack.enter_context(patch.object(subprocess, "run", audit_or_launch))
        stack.enter_context(contextlib.redirect_stdout(output))
        stack.enter_context(contextlib.redirect_stderr(errors))
        program = importlib.import_module(Path(argv[0]).stem)
        wrapper = importlib.import_module("_m3")
        if program.__name__ == "audit_revisions":
            status = wrapper.entry(program.main, checking=True)
        else:
            status = wrapper.entry(program._main)
    return subprocess.CompletedProcess(argv, status, output.getvalue().encode(), errors.getvalue().encode())
