import sys; sys.dont_write_bytecode = True

"""Run a routine CLI check in a temporary process context without restarting Python."""
import io
import os
import runpy
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch


def local_cli(base, *args):
    argv = list(map(str, args))
    package = Path(argv[0]).resolve().parent
    names = {p.stem for p in package.glob("*.py")}
    previous = {name: sys.modules[name] for name in names if name in sys.modules}
    saved = Path.cwd()
    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    try:
        for name in previous:
            sys.modules.pop(name)
        os.chdir(base)
        with patch.object(sys, "path", [str(package), *sys.path]), patch.object(sys, "argv", argv), \
                patch.dict(os.environ, {"PATH": ""}), redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                runpy.run_path(argv[0], run_name="__main__")
            except SystemExit as result:
                code = result.code or 0
    finally:
        os.chdir(saved)
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(previous)
    return subprocess.CompletedProcess(argv, code, stdout.getvalue().encode(), stderr.getvalue().encode())
