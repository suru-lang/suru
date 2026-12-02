# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""packaging/homebrew/make_formula.py が作る formula を確かめる。"""
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAKE = ROOT / "packaging" / "homebrew" / "make_formula.py"


def make_formula():
    r = subprocess.run([sys.executable, str(MAKE), "--repo", "suru-lang/suru", "1.2.3", "0" * 64],
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return r.stdout


def test_caveats_only_when_clang_missing():
    """clang が入っているのに毎回 xcode-select --install を勧めない"""
    rb = make_formula()
    caveats = rb[rb.index("def caveats"):rb.index("test do")]
    assert "return if MacOS::CLT.installed? || MacOS::Xcode.installed?" in caveats
    assert 'return if which("clang")' in caveats


@pytest.mark.skipif(shutil.which("ruby") is None, reason="ruby がありません")
def test_formula_is_valid_ruby(tmp_path):
    f = tmp_path / "suru.rb"
    f.write_text(make_formula(), encoding="utf-8")
    r = subprocess.run(["ruby", "-c", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
