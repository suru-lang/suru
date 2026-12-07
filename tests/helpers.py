"""試験で共通に使う補助(#298)。フィクスチャは conftest.py にあります"""

import atexit
import functools
import os
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXE = ".exe" if os.name == "nt" else ""


@functools.cache
def go_suruc() -> pathlib.Path | None:
    """Go 版の suruc。1つのプロセス(pytest-xdist ではワーカーごと)で1回だけ作る。

    SURU_TEST_SURUC に道があればそれを使う(CI では pytest の前に1回だけ作って渡す)。go がなければ None"""
    given = os.environ.get("SURU_TEST_SURUC")
    if given:
        return pathlib.Path(given)
    if shutil.which("go") is None:
        return None
    d = tempfile.mkdtemp(prefix="suruc-")
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    exe = pathlib.Path(d) / f"suruc{EXE}"
    subprocess.run(["go", "build", "-o", str(exe), "./cmd/suruc"], cwd=ROOT, check=True)
    return exe
