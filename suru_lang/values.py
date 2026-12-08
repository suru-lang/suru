# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""値: 実行時の値の形(関数・組・番地など)と、表示・演算・欄の取り出し"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any

from .errors import SuruError, call_pos
from .loader import short_type_name


# ---------------------------------------------------------------------------
# 値
# ---------------------------------------------------------------------------
# 数 int/float、真偽 bool、文字列 str、リスト tuple(変更できない)、関数 Function/Builtin/Partial


class Env:
    def __init__(self, parent: "Env | None" = None):
        self.vars: dict[str, Any] = {}
        self.parent = parent

    def lookup(self, name: str, line: int | None) -> Any:
        env: Env | None = self
        while env is not None:
            if name in env.vars:
                return env.vars[name]
            env = env.parent
        raise SuruError(f"「{name}」は定義されていません", line)


@dataclass
class Function:
    name: str
    params: list  # [(助詞, パターン)]
    body: Any
    closure: Env
    lib: bool = field(default=False, compare=False)  # ライブラリで定義した関数(#154)

    def slots(self) -> list[tuple[str, bool]]:
        return [(p, True) for p, _ in self.params]


@dataclass
class Builtin:
    name: str
    params: list  # [(助詞, 必須か)]
    fn: Any  # fn(interp, args: dict, line) -> 値

    def slots(self) -> list[tuple[str, bool]]:
        return list(self.params)


@dataclass
class Partial:
    """引数の一部を先に渡した関数(「1 を 加算すること」)"""

    fn: Any
    bound: dict

    @property
    def name(self) -> str:
        return self.fn.name

    def slots(self) -> list[tuple[str, bool]]:
        return [(p, r) for p, r in self.fn.slots() if p not in self.bound]


@dataclass
class TraitMethod:
    """性質の関数(「比較する」)。「を」の値の型で、どの実装を使うか選ぶ"""

    name: str
    trait: str
    params: list  # [(助詞, パターン)]

    def slots(self) -> list[tuple[str, bool]]:
        return [(p, True) for p, _ in self.params]


FUNCTION_TYPES = (Function, Builtin, Partial, TraitMethod)


@dataclass(eq=False)
class Action:
    """動作(副作用のある計算)。作っただけでは何も起きず、トップレベルに置くと行われる"""

    name: str
    perform: Any  # perform(interp) -> 結果
    upos: Any = field(default_factory=call_pos, compare=False, repr=False)  # 作ったときの呼んだ場所(#154)


@dataclass
class Pure:
    """「x を 結果にする」: 何もせずに x を結果とする動作。連鎖する相手の型に合わせて使われる"""

    value: Any


ACTION_TYPES = (Action, Pure)
OUT_LOCK = __import__("threading").Lock()  # 「表示する」の出力(スレッドから同時に書くとき)


def write_stdout(text: str) -> None:
    """「続表示する」: 改行を付けずに書いて、すぐ見えるように出す"""
    sys.stdout.write(text)
    sys.stdout.flush()


@dataclass(frozen=True)
class Record:
    """組の値。「（横 は 3 で 縦 は 4 の 点）」"""

    ctor: str
    type_name: str
    fields: tuple
    values: tuple
    # 失敗の値だけが持つ、見えない覚え: 「した 中身」で返した場所と、「失敗説明する」の説明(比べるときは見ない)
    trace: tuple = field(default=(), compare=False)
    notes: tuple = field(default=(), compare=False)

    def get(self, name: str) -> Any:
        return self.values[self.fields.index(name)]


@dataclass(frozen=True)
class Address:
    """番地: 外部の関数とやりとりする C のポインタ(中は見ない)"""

    value: int

    def __str__(self) -> str:
        return f"番地(0x{self.value:x})"


def type_name_of(v: Any) -> str:
    if isinstance(v, Record):
        return v.type_name
    if isinstance(v, Address):
        return "番地"
    if isinstance(v, _b_std.CShape):
        return "C形"
    if isinstance(v, bytes):
        return "バイト列"
    if isinstance(v, ACTION_TYPES):
        return "動作"
    if isinstance(v, bool):
        return "真偽"
    if isinstance(v, (int, float)):
        return "数"
    if isinstance(v, str):
        return "文字列"
    if isinstance(v, tuple):
        return "リスト"
    return "関数"


@dataclass
class Lazy:
    """値の定義(「税率 とは 0.1」)。ブロック内での相互参照のため、使うときに評価する"""

    expr: Any
    env: Env
    value: Any = None
    done: bool = False


def format_value(v: Any, nested: bool = False, fmt: Any = None) -> str:
    """値を表示用の文字列にする。fmt は入れ子の値の表示に使う関数(性質「表示可能」のため)"""
    fmt = fmt or (lambda x: format_value(x, True))
    if isinstance(v, Record):
        if not v.fields:
            return short_type_name(v.ctor)
        inner = " で ".join(f"{f} は {fmt(x)}" for f, x in zip(v.fields, v.values))
        return f"（{inner} の {short_type_name(v.ctor)}）"
    if v is True:
        return "真"
    if v is False:
        return "偽"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, tuple):
        if not v:
            return "空"
        return "（" + " と ".join(fmt(x) for x in v) + "）"
    if isinstance(v, str) and nested:
        return f"「{v}」"
    if isinstance(v, FUNCTION_TYPES):
        return f"<関数 {v.name}>"
    if isinstance(v, Action):
        return f"<動作 {v.name}>"
    if isinstance(v, Pure):
        return "<動作 結果にする>"
    if isinstance(v, bytes):
        return "バイト列（" + " ".join(f"{b:02x}" for b in v) + "）"
    return str(v)


def action_hint(v: Any) -> str:
    if isinstance(v, ACTION_TYPES):
        return "。動作の結果を使うときは、「…してから」か、手順の中で「…した 結果」を使ってください"
    return ""


def need_num(v: Any, line: int | None) -> Any:
    if isinstance(v, ACTION_TYPES):
        raise SuruError(f"動作「{format_value(v)}」で計算しようとしました{action_hint(v)}", line)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SuruError(f"数ではない値「{format_value(v)}」で計算しようとしました", line)
    return v


def need_list(v: Any, what: str, line: int | None) -> tuple:
    if not isinstance(v, tuple):
        raise SuruError(f"{what}はリストでなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def apply_op(op: str, a: Any, b: Any, line: int) -> Any:
    if op == "==":
        return a == b
    if op == "!=":
        return a != b
    if op == "+" and isinstance(a, tuple) and isinstance(b, tuple):
        return a + b
    if op in ("<", ">", "<=", ">=") and isinstance(a, str) and isinstance(b, str):
        # 文字列どうしは文字の番号の順(辞書順)で比べる
        return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
    if op == "+" and (isinstance(a, str) or isinstance(b, str)):
        return format_value(a) + format_value(b)
    a, b = need_num(a, line), need_num(b, line)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op in ("/", "%") and b == 0:
        raise SuruError("0 で割ることはできません", line)
    if op == "/":
        if isinstance(a, int) and isinstance(b, int) and a % b == 0:
            return a // b
        return a / b
    if op == "%":
        return a % b
    if op == "^":
        return a ** b
    if op == "<":
        return a < b
    if op == ">":
        return a > b
    if op == "<=":
        return a <= b
    if op == ">=":
        return a >= b
    raise SuruError(f"未知の演算子 {op}", line)


def get_prop(v: Any, name: str, line: int) -> Any:
    if isinstance(v, Record):
        return get_field(v, name, line)
    if name == "長さ":
        if isinstance(v, str):
            return len(v)
        return len(need_list(v, "「の 長さ」の前", line))
    lst = need_list(v, f"「の {name}」の前", line)
    if name == "残り":
        if not lst:
            raise SuruError("空のリストに「残り」はありません", line)
        return lst[1:]
    if not lst:
        raise SuruError(f"空のリストに「{name}」はありません", line)
    return lst[0] if name == "先頭" else lst[-1]


def get_field(v: Any, name: str, line: int) -> Any:
    if not isinstance(v, Record) or name not in v.fields:
        raise SuruError(f"「{format_value(v)}」には「{name}」というフィールドがありません", line)
    return v.get(name)


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from .builtins import std as _b_std
