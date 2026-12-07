# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""「する」のコンパイラの入口: する のプログラムを LLVM IR にして、clang でバイナリにする。

    python3 suru_compile.py prog.suru            # → prog(実行ファイル)
    python3 suru_compile.py prog.suru -o 名前    # 出力の名前
    python3 suru_compile.py --ll prog.suru       # LLVM IR(prog.ll)だけを出す

中身は suru_lang/compile.py にあります(#298)。`import suru_compile` は suru_lang.compile そのものを返すので、
今までどおり suru_compile.compile_source などを使えます(内部の名前を見る・変えるのも同じモジュールです)。
"""
import sys

from suru_lang import compile as _compile

if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    sys.exit(_compile.main(sys.argv))
sys.modules[__name__] = _compile
