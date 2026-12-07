# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""日本語関数型プログラミング言語「する」のインタプリタ(#298 で suru.py から分けた)

モジュールは層になっていて、下の層は上の層を読み込みません(上の層を使うところは、関数の中で「_モジュール.名前」と書きます)。

    paths・errors → lexer → nodes → layout → externs → parser → doc → loader → values
    → builtins(core・std・net・thread・ffi)→ interp → repl → cli

suru.py は、ここの名前をまとめて出し直す入口です(`python3 suru.py`・`import suru`・`suru` コマンド)。
"""

__version__ = "0.16.0"
