# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""エラー(SuruError)と、その位置(Pos)・文・JSON での出し方"""
from __future__ import annotations

import os
import unicodedata
from typing import Any

from .paths import SOURCE_SUFFIX


# ---------------------------------------------------------------------------
# 例外
# ---------------------------------------------------------------------------


_POS_SRC: str | None = None  # 読み込んだファイルを解析している間は、そのファイルの道(Pos.src に入れる)
SOURCES: dict[str, str] = {}  # 読み込んだファイルの道 → 中身(エラーの行を見せるため)
# ライブラリのファイル(同梱の lib/ と依存のもの、そこから読み込んだもの)の道。それ以外は自分のプログラム(#154)
LIBRARY_SRCS: set[str] = set()


class Pos(int):
    """行番号。int として使えるが、何文字目か(col)と、読み込んだファイルの中ならその道(src)も覚えている"""

    col: int | None
    src: str | None

    def __new__(cls, line: int, col: int | None = None) -> "Pos":
        obj = int.__new__(cls, line)
        obj.col = col
        obj.src = _POS_SRC
        return obj


def file_of(line: Any) -> str:
    """読み込んだファイルの中の位置なら「「部品.suru」の」(本体のファイルなら「」)"""
    src = getattr(line, "src", None)
    return f"「{os.path.basename(src)}」の" if src else ""


def position_text(line: int | None) -> str:
    col = getattr(line, "col", None)
    return f"{line}行目 {col}文字目" if col else f"{line}行目"


# 自分のプログラムから、ライブラリの関数を呼んでいる場所(#154。スレッドごと)。
# ライブラリの中で実行時エラーになったら、この場所をエラーの位置にして、ライブラリの位置は添えるだけにする
CALL_STATE = __import__("threading").local()


def call_pos() -> Any:
    return getattr(CALL_STATE, "pos", None)


def in_library(line: Any) -> bool:
    """ライブラリのファイルの中の位置か"""
    return getattr(line, "src", None) in LIBRARY_SRCS


def is_user_pos(line: Any) -> bool:
    """自分のプログラム(本体と、ライブラリでない読み込んだファイル)の位置か"""
    return bool(line) and getattr(line, "src", None) not in LIBRARY_SRCS


class SuruError(Exception):
    """「する」の実行時・構文エラー"""

    def __init__(self, message: str, line: int | None = None):
        self.lib_where = ""  # ライブラリの中の位置(「(「標準.suru」の43行目)」)。line は自分のプログラムの呼んだ場所
        if line and in_library(line):
            cp = call_pos()
            if cp:
                self.lib_where = f"({file_of(line)}{position_text(line)})"
                line = cp
        self.line = line
        self.col = getattr(line, "col", None)
        self.message = message
        super().__init__(f"{file_of(line)}{position_text(line)}: {message}{self.lib_where}" if line else message)


def module_error(e: Any, name: str, path: str, line: Any) -> "SuruError":
    """読み込んだファイルの中のエラー e を、読み込む行(line)のエラーにする。
    元のエラー(いちばん内側のファイルのもの)は origin に (道, エラー) で残す(--json で使う)"""
    err = SuruError(f"「{name}{SOURCE_SUFFIX}」の{position_text(e.line) if e.line else ''}: {e.message}", line)
    err.origin = getattr(e, "origin", None) or (getattr(e.line, "src", None) or path, e)
    return err


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def error_json(e: "SuruError", kind: str = "実行", path: str = "") -> str:
    """--json のときのエラーの1行の JSON。kind は e に印(e.kind)があればそちら(構文・型・実行・コンパイル)。
    点検の知らせ(lib/点検.suru の 知らせJSON化する)と同じ形。
    型の検査がいっしょに見つけた残りの間違い(e.others)も、1行に1つずつ続ける(#262)"""
    kind = getattr(e, "kind", None) or kind
    return "\n".join(_error_json_one(x, kind, path) for x in [e, *getattr(e, "others", [])])


def _error_json_one(e: "SuruError", kind: str, path: str) -> str:
    import json

    kind = getattr(e, "kind", None) or kind
    origin = getattr(e, "origin", None)
    if origin:  # 読み込んだファイルの中のエラーなら、そのファイルの位置を出す
        path, e = origin
    line = e.line
    src = getattr(line, "src", None)
    return json.dumps(
        {
            "file": src or path or None,
            "line": int(line) if line else None,
            "column": e.col or None,
            "kind": kind,
            "rule": None,
            "message": e.message + getattr(e, "lib_where", ""),
            **({"fixes": fixes} if (fixes := error_fixes(e, src or path)) else {}),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def error_fixes(e: "SuruError", path: str) -> list:
    """エラーの直し方の候補(#267): 置きかえる範囲(行と文字目、終わりは含まない)と文字。
    検査が付けた候補(e.fixes)を、ファイルの中身と照らして、合うものだけ出す(ライブラリの中のエラーには付けない)"""
    fixes = getattr(e, "fixes", None)
    if not fixes or not path or getattr(e, "lib_where", ""):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return []
    out = []
    for kind, old, new in fixes:
        if kind == "先頭":
            out.append({"line": 1, "column": 1, "end_line": 1, "end_column": 1, "text": new})
            continue
        line, col = int(e.line or 0), e.col or 0
        if 0 < line <= len(lines) and col > 0 and lines[line - 1][col - 1 : col - 1 + len(old)] == old:
            out.append({"line": line, "column": col, "end_line": line, "end_column": col + len(old), "text": new})
    return out


def format_error(e: "SuruError", source: str | None = None) -> str:
    """エラーの文と、分かれば該当する行と位置の印(^)を返す。
    型の検査がいっしょに見つけた残りの間違い(e.others)も続ける(#262)"""
    return "\n".join(_format_error_one(x, source) for x in [e, *getattr(e, "others", [])])


def _format_error_one(e: "SuruError", source: str | None) -> str:
    out = f"エラー: {e}"
    src = getattr(e.line, "src", None)
    if src:
        source = SOURCES.get(src)
    lines = source.splitlines() if source is not None else []
    if e.line and 0 < e.line <= len(lines):
        text = lines[e.line - 1].replace("\t", "    ")
        out += f"\n  {text}"
        if e.col:
            raw = lines[e.line - 1][: e.col - 1].replace("\t", "    ")
            out += "\n  " + " " * _display_width(raw) + "^"
    return out
JSON_FLAGS = ("--json", "--JSON")  # エラーと点検の知らせを1行に1つの JSON で出す
