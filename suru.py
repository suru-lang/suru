#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""日本語関数型プログラミング言語「する」のインタプリタ(プロトタイプ)

使い方:
    python3 suru.py ファイル.suru     # ファイルを実行(トップレベルの式の値を表示)
    python3 suru.py                   # 対話モード(REPL)
    python3 suru.py --手引き          # AI の手引き(docs/AIの手引き.md)を出す

中身は suru_lang/ にあります(#298)。このファイルは、そのモジュールの名前をまとめて出し直す入口です。
`import suru` で今までどおり suru.parse_program などを使えます。
ただし、動かしている間に変わる名前(_CTX など)を見る・変えるときは、それを持つモジュール(suru_lang.parser など)を使います。
"""
from __future__ import annotations

from suru_lang import __version__  # noqa: F401  (suru.__version__)
from suru_lang import cli as _cli_mod
from suru_lang import doc, errors, externs, interp, layout, lexer, loader, nodes, parser, paths, repl, values
from suru_lang.builtins import core, ffi, net, std, thread

# 下の層から順に、モジュールの名前を全部このモジュールの名前にする(__ で始まるものを除く)
for _m in (paths, errors, lexer, nodes, layout, externs, parser, doc, loader, values,
           core, std, net, thread, ffi, interp, repl, _cli_mod):
    globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})
del _m
cli = _cli_mod.cli

if __name__ == "__main__":
    cli()
