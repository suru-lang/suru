# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""組み込み関数: どこでも使えるもの(表示する・加算する・選別する など)"""
from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, Any

from ..errors import SuruError
from ..lexer import WO
from ..values import ACTION_TYPES, Action, Builtin, OUT_LOCK, action_hint, need_list, need_num, apply_op, format_value

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from ..interp import Interpreter


# --- 組み込み関数 -------------------------------------------------------------


def _items(v: Any) -> tuple:
    return v if isinstance(v, tuple) else (v,)


def _fold_op(op: str, values: tuple, line: int, unit: Any) -> Any:
    if not values:
        return unit
    acc = values[0]
    for x in values[1:]:
        acc = apply_op(op, acc, x, line)
    return acc


def _b_add(it: "Interpreter", a: dict, line: int) -> Any:
    return _fold_op("+", _items(a[WO]) + (_items(a["に"]) if "に" in a else ()), line, 0)


def _b_mul(it: "Interpreter", a: dict, line: int) -> Any:
    return _fold_op("*", _items(a[WO]) + (_items(a["に"]) if "に" in a else ()), line, 1)


def _b_apply(it: "Interpreter", a: dict, line: int) -> Any:
    if "に" in a:
        return it.apply(a[WO], [a["に"]], line)
    return it.call(a[WO], {}, line)


def _b_filter(it: "Interpreter", a: dict, line: int) -> Any:
    return tuple(x for x in need_list(a["から"], "「選別する」の「から」", line) if it.apply(a["で"], [x], line))


def _b_map(it: "Interpreter", a: dict, line: int) -> Any:
    return tuple(it.apply(a["で"], [x], line) for x in need_list(a[WO], "「写像する」の「を」", line))


def _b_fold(it: "Interpreter", a: dict, line: int) -> Any:
    fn = a["で"]
    acc = a["から"]
    two = sum(1 for _, req in it.slots_of(fn, line) if req) >= 2
    for x in need_list(a[WO], "「畳み込みする」の「を」", line):
        # 引数が2つ以上ある関数には2つの値として、1つの関数には「acc と x」のリストとして渡す
        acc = it.apply(fn, [acc, x] if two else [(acc, x)], line)
    return acc


def _show(it: "Interpreter", a: dict, line: int) -> Any:
    x = a[WO]

    def perform(it2: "Interpreter") -> Any:
        text = it2.format(x)
        with OUT_LOCK:  # スレッドどうしで1行が混ざらないように
            it2.out(text)
        return x

    return Action("表示する", perform)


def _show_cont(it: "Interpreter", a: dict, line: int) -> Any:
    x = a[WO]

    def perform(it2: "Interpreter") -> Any:
        text = it2.format(x)
        with OUT_LOCK:
            it2.write(text)
        return x

    return Action("続表示する", perform)


def _input(it: "Interpreter", a: dict, line: int) -> Any:
    prompt = it.format(a[WO]) if WO in a else ""

    def perform(it2: "Interpreter") -> Any:
        try:
            return it2.read(prompt)
        except EOFError:
            raise SuruError("入力がありません", line) from None

    return Action("入力する", perform)


def to_number(it: "Interpreter", a: dict, line: int) -> Any:
    v = a[WO]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    if isinstance(v, str):
        text = unicodedata.normalize("NFKC", v).strip().replace("−", "-")
        for conv in (int, float):
            try:
                return conv(text)
            except ValueError:
                pass
    raise SuruError(f"「{format_value(v)}」は数値にできません{action_hint(v)}", line)


def _run_all(it: "Interpreter", a: dict, line: int) -> Any:
    acts = need_list(a[WO], "「実行する」の「を」", line)
    for x in acts:
        if not isinstance(x, ACTION_TYPES):
            raise SuruError(f"「{format_value(x)}」は動作ではありません(「実行する」には動作のリストを渡してください)", line)

    def perform(it2: "Interpreter") -> Any:
        return tuple(it2.perform(x) for x in acts)

    return Action("実行する", perform)


BUILTINS = [
    # x を 表示する / 「質問」を 入力する / 動作のリスト を 実行する: どれも動作を返す
    Builtin("表示する", [(WO, True)], _show),
    Builtin("続表示する", [(WO, True)], _show_cont),
    Builtin("入力する", [(WO, False)], _input),
    Builtin("実行する", [(WO, True)], _run_all),
    Builtin("数値にする", [(WO, True)], to_number),
    Builtin("絶対値にする", [(WO, True)], lambda it, a, line: abs(need_num(a[WO], line))),
    # a と b と c を 加算する / x を y に 加算する
    Builtin("加算する", [(WO, True), ("に", False)], _b_add),
    Builtin("乗算する", [(WO, True), ("に", False)], _b_mul),
    # a から b を 減算する
    Builtin("減算する", [("から", True), (WO, True)], lambda it, a, line: apply_op("-", a["から"], a[WO], line)),
    # a を b で 除算する
    Builtin("除算する", [(WO, True), ("で", True)], lambda it, a, line: apply_op("/", a[WO], a["で"], line)),
    # x を リスト に 追加する(末尾へ) / x を リスト に 挿入する(先頭へ)
    Builtin("追加する", [(WO, True), ("に", True)], lambda it, a, line: need_list(a["に"], "「追加する」の「に」", line) + (a[WO],)),
    Builtin("挿入する", [(WO, True), ("に", True)], lambda it, a, line: (a[WO],) + need_list(a["に"], "「挿入する」の「に」", line)),
    # 関数 を 値 に 適用する
    Builtin("適用する", [(WO, True), ("に", False)], _b_apply),
    # リスト から 関数 で 選別する / リスト を 関数 で 写像する / リスト を 初期値 から 関数 で 畳み込みする
    Builtin("選別する", [("から", True), ("で", True)], _b_filter),
    Builtin("畳み込みする", [(WO, True), ("から", True), ("で", True)], _b_fold),
]
