import sys; sys.dont_write_bytecode = True

"""Exercise the CLI in the fixture directory with isolated package imports."""
import contextlib
import io
import os
import importlib
import subprocess
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
MODULES = tuple(p.stem for p in ROOT.glob("*.py"))
PACKAGE = {}
LAUNCH = subprocess.run


def audit_or_launch(argv, *args, **kwargs):
    # Execute the real checker with fresh contract state. Dedicated -S tests
    # and replay still cover the independent interpreter and import boundary.
    if (len(argv) >= 4 and argv[0] == sys.executable and argv[1] == "-B"
            and Path(argv[3]) == ROOT/"audit_revisions.py" and argv[2] == "-S"):
        return command(Path.cwd(), argv[3:], nested=True)
    return LAUNCH(argv, *args, **kwargs)


def command(cwd, args, *, stdlib=False, nested=False):
    argv = [str(arg) for arg in args]
    if stdlib:
        return subprocess.run([sys.executable, "-B", "-S", *argv], cwd=cwd, timeout=40,
                              capture_output=True, env=dict(os.environ, PATH=""))
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.callback(os.chdir, Path.cwd())
        os.chdir(cwd)
        stack.enter_context(patch.dict(os.environ, PATH=""))
        stack.enter_context(patch.object(sys, "path", [str(ROOT), *sys.path]))
        stack.enter_context(patch.object(sys, "argv", argv))
        stack.enter_context(patch.dict(sys.modules))
        for module in MODULES:
            sys.modules.pop(module, None)
        sys.modules.update(PACKAGE)
        if nested:
            sys.modules.pop("_m3", None)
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
        if not nested:
            PACKAGE.update({k: sys.modules[k] for k in MODULES if k in sys.modules})
    return subprocess.CompletedProcess(argv, status, output.getvalue().encode(), errors.getvalue().encode())
