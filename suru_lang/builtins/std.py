# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""組み込み関数: 「標準」の中で使えるもの(文字列・バイト列・C のメモリ・C構造体・成否 など)"""
from __future__ import annotations

import math
import struct
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..errors import SuruError
from ..lexer import GA, WO
from ..loader import short_type_name
from ..values import ACTION_TYPES, Action, Address, Builtin, Pure, Record, need_list, need_num, format_value

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from ..interp import Interpreter


def _int(v: Any, what: str, line: int | None) -> int:
    v = need_num(v, line)
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if not isinstance(v, int):
        raise SuruError(f"{what}は整数でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def need_str(v: Any, what: str, line: int | None) -> str:
    if not isinstance(v, str):
        raise SuruError(f"{what}は文字列でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def _seq(v: Any, what: str, line: int | None) -> Any:
    if not isinstance(v, (str, tuple)):
        raise SuruError(f"{what}は文字列かリストでなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def _floor(it: Any, a: dict, line: int | None) -> Any:
    return math.floor(need_num(a[WO], line))


def _sqrt(it: Any, a: dict, line: int | None) -> Any:
    x = need_num(a[WO], line)
    if x < 0:
        raise SuruError(f"負の数「{format_value(x)}」の平方根は求められません", line)
    r = math.sqrt(x)
    return int(r) if r.is_integer() else r


def _range(it: Any, a: dict, line: int | None) -> tuple:
    lo = _int(a["から"], "「範囲にする」の「から」", line)
    hi = _int(a[WO], "「範囲にする」の「を」", line)
    return tuple(range(lo, hi + 1))


def _take(it: Any, a: dict, line: int | None) -> Any:
    xs = _seq(a["から"], "「先頭取得する」の「から」", line)
    n = _int(a[WO], "「先頭取得する」の「を」", line)
    return xs[: max(n, 0)]


def _drop(it: Any, a: dict, line: int | None) -> Any:
    xs = _seq(a["から"], "「先頭削除する」の「から」", line)
    n = _int(a[WO], "「先頭削除する」の「を」", line)
    return xs[max(n, 0):]


def _nth(it: Any, a: dict, line: int | None) -> Any:
    xs = _seq(a["から"], "「番目取得する」の「から」", line)
    n = _int(a[WO], "「番目取得する」の「を」", line)
    if not 1 <= n <= len(xs):
        raise SuruError(f"{n}番目はありません(長さは{len(xs)}です。位置は1から数えます)", line)
    return xs[n - 1]


def _contains(it: Any, a: dict, line: int | None) -> bool:
    xs = _seq(a[GA], "「含有である」の「が」", line)
    if isinstance(xs, str):
        return need_str(a[WO], "文字列の「含有である」の「を」", line) in xs
    return a[WO] in xs


def _split(it: Any, a: dict, line: int | None) -> tuple:
    s = need_str(a[WO], "「分割する」の「を」", line)
    sep = need_str(a["で"], "「分割する」の「で」", line)
    if not sep:
        raise SuruError("「分割する」の「で」に空の文字列は使えません(1文字ずつにするには「文字分解する」)", line)
    return tuple(s.split(sep))


def _text_join(it: Any, a: dict, line: int | None) -> str:
    xs = need_list(a[WO], "「結合する」の「を」", line)
    sep = need_str(a["で"], "「結合する」の「で」", line)
    return sep.join(need_str(x, "「結合する」のリストの要素", line) for x in xs)


def _replace(it: Any, a: dict, line: int | None) -> str:
    s = need_str(a[WO], "「置換する」の「を」", line)
    old = need_str(a["から"], "「置換する」の「から」", line)
    if not old:
        raise SuruError("「置換する」の「から」に空の文字列は使えません", line)
    return s.replace(old, need_str(a["へ"], "「置換する」の「へ」", line))


def _str_fn(name: str, f: Any) -> Builtin:
    return Builtin(name, [(WO, True)], lambda it, a, line: f(need_str(a[WO], f"「{name}」の「を」", line)))


def _affix(name: str, f: Any) -> Builtin:
    return Builtin(name, [(GA, True), ("で", True)],
                   lambda it, a, line: f(need_str(a[GA], f"「{name}」の「が」", line), need_str(a["で"], f"「{name}」の「で」", line)))


# 直列化: 値をバイト列にする(プロセスどうしで値を渡すため)。runtime/suru_rt.c と同じ形式
_SER_MAGIC = b"SURU\x01"


def serialize(v: Any, line: int) -> bytes:
    out = bytearray(_SER_MAGIC)

    def text(b: bytes) -> None:
        out.extend(len(b).to_bytes(4, "little"))
        out.extend(b)

    def put(x: Any, depth: int) -> None:
        if depth > 10000:
            raise SuruError("入れ子が深すぎて直列化できません", line)
        if x is True or x is False:
            out.extend(b"b\x01" if x else b"b\x00")
        elif isinstance(x, int):
            if not -(1 << 63) <= x < (1 << 63):
                raise SuruError(f"「{format_value(x)}」は大きすぎて直列化できません(±2の63乗までです)", line)
            out.extend(b"i" + x.to_bytes(8, "little", signed=True))
        elif isinstance(x, float):
            out.extend(b"f" + struct.pack("<d", x))
        elif isinstance(x, str):
            out.extend(b"s")
            text(x.encode("utf-8"))
        elif isinstance(x, bytes):
            out.extend(b"y")
            text(x)
        elif isinstance(x, tuple):
            out.extend(b"l" + len(x).to_bytes(4, "little"))
            for y in x:
                put(y, depth + 1)
        elif isinstance(x, Record):
            out.extend(b"r")
            text(x.ctor.encode("utf-8"))
            out.extend(len(x.fields).to_bytes(4, "little"))
            for f, y in zip(x.fields, x.values):
                text(f.encode("utf-8"))
                put(y, depth + 1)
        else:
            raise SuruError(f"「{format_value(x)}」は直列化できません(関数・動作・番地はほかのプロセスへ渡せません)", line)

    put(v, 0)
    return bytes(out)


def deserialize(it: "Interpreter", v: Any, line: int) -> Any:
    d = need_bytes(v, "「復元する」の「を」", line)
    pos = [0]

    def bad() -> SuruError:
        return SuruError(f"バイト列が直列化した値ではありません({pos[0]} バイト目)", line)

    def take(k: int) -> bytes:
        if pos[0] + k > len(d):
            raise bad()
        b = d[pos[0]:pos[0] + k]
        pos[0] += k
        return b

    def u32() -> int:
        return int.from_bytes(take(4), "little")

    def get(depth: int) -> Any:
        if depth > 10000:
            raise SuruError("入れ子が深すぎて復元できません", line)
        t = take(1)
        if t == b"i":
            return int.from_bytes(take(8), "little", signed=True)
        if t == b"f":
            return struct.unpack("<d", take(8))[0]
        if t == b"b":
            x = take(1)[0]
            if x > 1:
                raise bad()
            return x == 1
        if t == b"s":
            try:
                return take(u32()).decode("utf-8")
            except UnicodeDecodeError:
                raise SuruError("復元した文字列が UTF-8 ではありません", line) from None
        if t == b"y":
            return take(u32())
        if t == b"l":
            k = u32()
            if k > len(d) - pos[0]:
                raise bad()
            return tuple(get(depth + 1) for _ in range(k))
        if t == b"r":
            try:
                name = take(u32()).decode("utf-8")
            except UnicodeDecodeError:
                raise bad() from None
            if name not in it.ctx.ctors:
                raise SuruError(f"形「{name}」はこのプログラムにないので復元できません", line)
            type_name, fields = it.ctx.ctors[name]
            nf = u32()
            if nf != len(fields):
                raise SuruError(f"形「{name}」のフィールドの数が違うので復元できません(このプログラムでは{len(fields)}個、バイト列では{nf}個)", line)
            values = []
            for j, f in enumerate(fields):
                if take(u32()) != f.encode("utf-8"):
                    raise SuruError(f"形「{name}」のフィールドが違うので復元できません({j + 1}番目は、このプログラムでは「{f}」)", line)
                values.append(get(depth + 1))
            if not fields:
                return it.shared.vars[name]
            return Record(name, type_name, tuple(fields), tuple(values))
        raise bad()

    if take(5)[:4] != b"SURU":
        raise bad()
    if d[4] != 1:
        raise SuruError(f"直列化の版({d[4]})に対応していません", line)
    r = get(0)
    if pos[0] != len(d):
        raise bad()
    return r


def _fixed_kinds(sample: Any, line: int) -> list:
    """固定の形: 見本の組を、葉のフィールドの並び(「i」整数・「f」小数・「b」真偽、どれも 8 バイト)にする。
    入れ子の組は平らにする(C の構造体と同じ並び)。runtime/suru_rt.c の fixed_kinds と同じ"""
    out: list = []

    def walk(x: Any, depth: int) -> None:
        if depth > 100:
            raise SuruError("入れ子が深すぎて固定の形にできません", line)
        if x is True or x is False:
            out.append("b")
        elif isinstance(x, int):
            out.append("i")
        elif isinstance(x, float):
            out.append("f")
        elif isinstance(x, Record) and x.fields:
            for y in x.values:
                walk(y, depth + 1)
        else:
            raise SuruError(f"「{format_value(x)}」は固定の形にできません(できるのは、数と真偽だけでできた組です)", line)

    if not (isinstance(sample, Record) and sample.fields):
        raise SuruError(f"固定の形の見本は組でなければなりません(「{format_value(sample)}」が渡されました)", line)
    walk(sample, 0)
    return out


def _fixed_serialize(v: Any, sample: Any, line: int) -> bytes:
    out = bytearray()
    _fixed_kinds(sample, line)

    def put(x: Any, s: Any) -> None:
        if isinstance(s, Record):
            if not isinstance(x, Record) or x.ctor != s.ctor:
                raise SuruError(f"「{format_value(x)}」は見本と形が違います(見本は「{s.ctor}」)", line)
            for y, t in zip(x.values, s.values):
                put(y, t)
        elif s is True or s is False:
            if x is not True and x is not False:
                raise SuruError(f"「{format_value(x)}」は見本と違って真偽ではありません", line)
            out.extend((1 if x else 0).to_bytes(8, "little"))
        elif isinstance(s, int):
            if x is True or x is False or not isinstance(x, int):
                raise SuruError(f"「{format_value(x)}」は見本と違って整数ではありません", line)
            if not -(1 << 63) <= x < (1 << 63):
                raise SuruError(f"「{format_value(x)}」は大きすぎて固定の形にできません(±2の63乗までです)", line)
            out.extend(x.to_bytes(8, "little", signed=True))
        else:
            if x is True or x is False or not isinstance(x, (int, float)):
                raise SuruError(f"「{format_value(x)}」は見本と違って数ではありません", line)
            out.extend(struct.pack("<d", float(x)))

    put(v, sample)
    return bytes(out)


def _fixed_deserialize(v: Any, sample: Any, line: int) -> Any:
    d = need_bytes(v, "「固定復元する」の「を」", line)
    n = len(_fixed_kinds(sample, line)) * 8
    if len(d) != n:
        raise SuruError(f"バイト列の長さが見本の形と違います(形は {n} バイト、バイト列は {len(d)} バイト)", line)
    pos = [0]

    def get(s: Any) -> Any:
        if isinstance(s, Record):
            return Record(s.ctor, s.type_name, s.fields, tuple(get(t) for t in s.values))
        b = d[pos[0]:pos[0] + 8]
        pos[0] += 8
        if s is True or s is False:
            return int.from_bytes(b, "little") != 0
        if isinstance(s, int):
            return int.from_bytes(b, "little", signed=True)
        return struct.unpack("<d", b)[0]

    return get(sample)


def _sort_keys(keys: list, name: str, line: int) -> None:
    """整列の基準は、全部が数か、全部が文字列(比べ方は「<」と同じ)"""
    def is_num(k: Any) -> bool:
        return isinstance(k, (int, float)) and not isinstance(k, bool)
    for k in keys:
        if not (is_num(k) or isinstance(k, str)):
            raise SuruError(f"「{name}」では数か文字列しか比べられません(「{format_value(k)}」があります)", line)
    if any(is_num(k) for k in keys) and any(isinstance(k, str) for k in keys):
        raise SuruError(f"「{name}」では数と文字列を比べられません", line)


def _sort(it: Any, a: dict, line: int) -> tuple:
    xs = need_list(a[WO], "「整列する」の「を」", line)
    _sort_keys(list(xs), "整列する", line)
    return tuple(sorted(xs))


def _sort_by(it: Any, a: dict, line: int) -> tuple:
    xs = need_list(a[WO], "「基準整列する」の「を」", line)
    keys = [it.apply(a["で"], [x], line) for x in xs]
    _sort_keys(keys, "基準整列する", line)
    order = sorted(range(len(xs)), key=lambda i: keys[i])  # 同じ基準なら元の順(安定)
    return tuple(xs[i] for i in order)


# 標準.suru の中と、読み込んだ側の「標準内の…」でだけ使える組み込み(する では書けないもの)
STD_PRIMITIVES = [
    Builtin("切捨する", [(WO, True)], _floor),
    Builtin("平方根にする", [(WO, True)], _sqrt),
    Builtin("範囲にする", [("から", True), (WO, True)], _range),
    Builtin("逆順にする", [(WO, True)], lambda it, a, line: _seq(a[WO], "「逆順にする」の「を」", line)[::-1]),
    Builtin("整列する", [(WO, True)], _sort),
    Builtin("基準整列する", [(WO, True), ("で", True)], _sort_by),
    Builtin("先頭取得する", [("から", True), (WO, True)], _take),
    Builtin("先頭削除する", [("から", True), (WO, True)], _drop),
    Builtin("番目取得する", [("から", True), (WO, True)], _nth),
    Builtin("含有である", [(GA, True), (WO, True)], _contains),
    _str_fn("文字分解する", tuple),
    Builtin("分割する", [(WO, True), ("で", True)], _split),
    Builtin("結合する", [(WO, True), ("で", True)], _text_join),
    Builtin("置換する", [(WO, True), ("から", True), ("へ", True)], _replace),
    _str_fn("大文字にする", str.upper),
    _str_fn("小文字にする", str.lower),
    _str_fn("空白除去する", str.strip),
    _affix("先頭一致である", str.startswith),
    _affix("末尾一致である", str.endswith),
    Builtin("バイト数にする", [(WO, True)], lambda it, a, line: len(need_str(a[WO], "「バイト数にする」の「を」", line).encode("utf-8"))),
    Builtin("文字にする", [(WO, True)], lambda it, a, line: _chr(a[WO], line)),
    Builtin("文字コードにする", [(WO, True)], lambda it, a, line: _ord(a[WO], line)),
    Builtin("試行する", [(WO, True), ("で", False)], lambda it, a, line: _try(a[WO], a.get("で"), line)),
    Builtin("後始末実行する", [(WO, True), ("で", True)], lambda it, a, line: _finally(a[WO], a["で"], line)),
    # バイト列と、外部の関数とのやりとり
    Builtin("バイト列にする", [(WO, True)], lambda it, a, line: need_str(a[WO], "「バイト列にする」の「を」", line).encode("utf-8")),
    Builtin("バイト列組立する", [(WO, True)], lambda it, a, line: _bytes_of_list(a[WO], line)),
    Builtin("数列にする", [(WO, True)], lambda it, a, line: tuple(need_bytes(a[WO], "「数列にする」の「を」", line))),
    Builtin("文字列にする", [(WO, True)], lambda it, a, line: _decode(a[WO], line)),
    Builtin("バイト長にする", [(WO, True)], lambda it, a, line: len(need_bytes(a[WO], "「バイト長にする」の「を」", line))),
    Builtin("番地にする", [(WO, True)], lambda it, a, line: Address(_addr_num(a[WO], line))),
    Builtin("番地数値にする", [(WO, True)], lambda it, a, line: signed_addr(need_addr(a[WO], "「番地数値にする」の「を」", line).value)),
    Builtin("直列化する", [(WO, True)], lambda it, a, line: serialize(a[WO], line)),
    Builtin("復元する", [(WO, True)], lambda it, a, line: deserialize(it, a[WO], line)),
    Builtin("固定直列化する", [(WO, True), ("で", True)], lambda it, a, line: _fixed_serialize(a[WO], a["で"], line)),
    Builtin("固定復元する", [(WO, True), ("で", True)], lambda it, a, line: _fixed_deserialize(a[WO], a["で"], line)),
    Builtin("バイト列取得する", [("から", True), (WO, True)], lambda it, a, line: _peek(a["から"], a[WO], line)),
    Builtin("書込する", [(WO, True), ("へ", True)], lambda it, a, line: _poke(a[WO], a["へ"], line)),
    Builtin("番地加算する", [(WO, True), ("で", True)], lambda it, a, line: _addr_add(a[WO], a["で"], line)),
    Builtin("エラー番号取得する", [], lambda it, a, line: Action("エラー番号取得する", lambda it2: _errno())),
    Builtin("失敗する", [(WO, True)], lambda it, a, line: _fail_action(a[WO], line)),
    # 環境(lib/環境.suru が使う)
    Builtin("引数取得する", [], lambda it, a, line: Action("引数取得する", lambda it2: tuple(PROGRAM_ARGS))),
    Builtin("呼出場所取得する", [], lambda it, a, line: Pure(_interp.call_site())),
    Builtin("終了する", [(WO, True)], lambda it, a, line: _exit_action(a[WO], line)),
    # ビット演算(整数を2の補数の並びとして扱う)
    Builtin("ビット積にする", [(WO, True), ("で", True)], lambda it, a, line: _bit_op("ビット積にする", a, line, lambda x, y: x & y)),
    Builtin("ビット和にする", [(WO, True), ("で", True)], lambda it, a, line: _bit_op("ビット和にする", a, line, lambda x, y: x | y)),
    Builtin("排他的論理和にする", [(WO, True), ("で", True)], lambda it, a, line: _bit_op("排他的論理和にする", a, line, lambda x, y: x ^ y)),
    Builtin("左シフトする", [(WO, True), ("で", True)], lambda it, a, line: _shift("左シフトする", a, line, lambda x, n: x << n)),
    Builtin("右シフトする", [(WO, True), ("で", True)], lambda it, a, line: _shift("右シフトする", a, line, lambda x, n: x >> n)),
    Builtin("ビット反転する", [(WO, True)], lambda it, a, line: ~_int(a[WO], "「ビット反転する」の「を」", line)),
    Builtin("バイト列排他和にする", [(WO, True), ("で", True)], lambda it, a, line: _bytes_xor(a[WO], a["で"], line)),
]


def _bit_op(name: str, a: dict, line: int, op: Any) -> int:
    return op(_int(a[WO], f"「{name}」の「を」", line), _int(a["で"], f"「{name}」の「で」", line))


def _shift(name: str, a: dict, line: int, op: Any) -> int:
    x = _int(a[WO], f"「{name}」の「を」", line)
    n = _int(a["で"], f"「{name}」の「で」", line)
    if not 0 <= n <= 63:
        raise SuruError(f"「{name}」の「で」は 0 から 63 までです(「{n}」が渡されました)", line)
    return op(x, n)


def _bytes_xor(v: Any, k: Any, line: int) -> bytes:
    """「b を 鍵 で バイト列排他和にする」: b の各バイトと、鍵を繰り返したものとの排他的論理和"""
    b = need_bytes(v, "「バイト列排他和にする」の「を」", line)
    key = need_bytes(k, "「バイト列排他和にする」の「で」", line)
    if not key:
        raise SuruError("「バイト列排他和にする」の「で」(鍵)が空のバイト列です", line)
    rep = (key * (len(b) // len(key) + 1))[:len(b)]
    return (int.from_bytes(b, "big") ^ int.from_bytes(rep, "big")).to_bytes(len(b), "big") if b else b""

PROGRAM_ARGS: list[str] = []  # プログラムに渡した引数(「suru プログラム.suru a b」の a と b)


def _exit_action(v: Any, line: int) -> Action:
    n = need_num(v, line)
    if not isinstance(n, int) or not 0 <= n <= 255:
        raise SuruError(f"「{format_value(v)}」は終了コードではありません(0 から 255 までの整数です)", line)

    def perform(it: "Interpreter") -> Any:
        sys.stdout.flush()
        sys.stderr.flush()
        raise SystemExit(n)
    return Action("終了する", perform)


def need_bytes(v: Any, what: str, line: int) -> bytes:
    if not isinstance(v, bytes):
        raise SuruError(f"{what}はバイト列でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def need_addr(v: Any, what: str, line: int) -> Address:
    if not isinstance(v, Address):
        raise SuruError(f"{what}は番地でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def _bytes_of_list(v: Any, line: int) -> bytes:
    if not isinstance(v, tuple):
        raise SuruError(f"「バイト列組立する」の「を」はリストでなければなりません(「{format_value(v)}」が渡されました)", line)
    for x in v:
        if isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 255:
            raise SuruError(f"「{format_value(x)}」は 0 から 255 までの整数ではありません", line)
    return bytes(v)


def _decode(v: Any, line: int) -> str:
    try:
        return need_bytes(v, "「文字列にする」の「を」", line).decode("utf-8")
    except UnicodeDecodeError:
        raise SuruError("バイト列が UTF-8 の文字列ではありません", line) from None


def signed_addr(n: int) -> int:
    """番地を C の intptr_t と同じ符号つきの数にする(コンパイルしたものと同じ値)"""
    return n - (1 << 64) if n >= 1 << 63 else n


def _addr_num(v: Any, line: int) -> int:
    n = need_num(v, line)
    if not isinstance(n, int) or not _b_ffi.MIN_COMPILED_INT <= n <= _b_ffi.MAX_COMPILED_INT:
        raise SuruError(f"「{format_value(v)}」は番地にできません(整数が必要です)", line)
    # 負の数は C と同じく2の補数の番地にする(-1 は (void *)-1。SQLITE_TRANSIENT や MAP_FAILED など)
    return n & 0xFFFFFFFFFFFFFFFF


def _peek(p: Any, n: Any, line: int) -> Action:
    addr = need_addr(p, "「バイト列取得する」の「から」", line)
    k = need_num(n, line)
    if not isinstance(k, int) or k < 0:
        raise SuruError(f"「{format_value(n)}」は取得するバイト数ではありません", line)

    def perform(it: "Interpreter") -> bytes:
        import ctypes

        if addr.value == 0 and k > 0:
            raise SuruError("番地(0x0)からは取得できません", line)
        return ctypes.string_at(addr.value, k) if k else b""
    return Action("バイト列取得する", perform)


def _poke(b: Any, p: Any, line: int) -> Action:
    data = need_bytes(b, "「書込する」の「を」", line)
    addr = need_addr(p, "「書込する」の「へ」", line)

    def perform(it: "Interpreter") -> int:
        import ctypes

        if addr.value == 0 and data:
            raise SuruError("番地(0x0)へは書き込めません", line)
        if data:
            ctypes.memmove(addr.value, data, len(data))
        return len(data)
    return Action("書込する", perform)


# --- C のメモリを型を決めて読み書きする(番地 + 位置のところの値を1つ) ---
# C の型の名前 → (struct の書式, 大きさ, 種類)。種類: i 整数、f 小数、p 番地、b 真偽(ほかに C文字列: NUL で終わる文字列)
C_SCALARS = {
    "符号付き8": ("b", 1, "i"), "符号付き16": ("h", 2, "i"), "符号付き32": ("i", 4, "i"), "符号付き64": ("q", 8, "i"),
    "符号なし8": ("B", 1, "i"), "符号なし16": ("H", 2, "i"), "符号なし32": ("I", 4, "i"), "符号なし64": ("Q", 8, "i"),
    "単精度": ("f", 4, "f"), "小数": ("d", 8, "f"), "番地": ("Q", 8, "p"), "真偽": ("B", 1, "b"),
}
C_MEM_TYPES = tuple(C_SCALARS) + ("C文字列",)


def _int_range(t: str) -> tuple[int, int]:
    """C の整数の型に入る範囲(64 ビットはコンパイルしたプログラムの整数の範囲にそろえる)"""
    unsigned = t.startswith("符号なし")
    bits = int(t[4:])
    if unsigned:
        return 0, min((1 << bits) - 1, _b_ffi.MAX_COMPILED_INT)
    return max(-(1 << (bits - 1)), _b_ffi.MIN_COMPILED_INT), min((1 << (bits - 1)) - 1, _b_ffi.MAX_COMPILED_INT)


def _c_offset(v: Any, fn: str, line: int) -> int:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, bool) or not isinstance(v, int) or not _b_ffi.MIN_COMPILED_INT <= v <= _b_ffi.MAX_COMPILED_INT:
        raise SuruError(f"「{fn}」の「で」は位置(整数のバイト数)でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def c_encode(t: str, v: Any, what: str, line: int) -> bytes:
    """する の値を C の型 t のバイト列にする(入らなければエラー)"""
    import struct

    if t == "C文字列":
        if not isinstance(v, str):
            raise SuruError(f"{what}は文字列でなければなりません(「{format_value(v)}」が渡されました)", line)
        data = v.encode("utf-8")
        if b"\0" in data:
            raise SuruError(f"{what}は途中に文字コード 0 を含まない文字列でなければなりません", line)
        return data + b"\0"
    fmt, _, kind = C_SCALARS[t]
    if kind == "p":
        return struct.pack("=" + fmt, need_addr(v, what, line).value)
    if kind == "b":
        if not isinstance(v, bool):
            raise SuruError(f"{what}は真偽でなければなりません(「{format_value(v)}」が渡されました)", line)
        return struct.pack("=" + fmt, 1 if v else 0)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SuruError(f"{what}は数でなければなりません(「{format_value(v)}」が渡されました)", line)
    if kind == "f":
        return struct.pack("=" + fmt, float(v))
    lo, hi = _int_range(t)
    n = int(v) if isinstance(v, float) and v.is_integer() else v
    if not isinstance(n, int) or not lo <= n <= hi:
        raise SuruError(f"「{format_value(v)}」は{t}に入りません({lo} から {hi} までの整数です)", line)
    return struct.pack("=" + fmt, n)


def _c_decode(t: str, data: bytes, line: int) -> Any:
    """C の型 t のバイト列を する の値にする"""
    import struct

    fmt, _, kind = C_SCALARS[t]
    (r,) = struct.unpack("=" + fmt, data)
    if kind == "p":
        return Address(r)
    if kind == "b":
        return r != 0
    if kind == "f":
        return float(r)
    if not _b_ffi.MIN_COMPILED_INT <= r <= _b_ffi.MAX_COMPILED_INT:
        raise SuruError(f"{t}の値 {r} が大きすぎます(整数は ±{_b_ffi.MAX_COMPILED_INT} までです)", line)
    return r


def _mem_read(t: str, p: Any, off: Any, line: int) -> Action:
    fn = t + "読取する"
    base = need_addr(p, f"「{fn}」の「から」", line)
    k = _c_offset(off, fn, line)

    def perform(it: "Interpreter") -> Any:
        import ctypes

        if base.value == 0:
            raise SuruError("番地(0x0)からは読み取れません", line)
        at = (base.value + k) & 0xFFFFFFFFFFFFFFFF
        if t == "C文字列":
            return ctypes.string_at(at).decode("utf-8", "replace")
        return _c_decode(t, ctypes.string_at(at, C_SCALARS[t][1]), line)
    return Action(fn, perform)


def _mem_write(t: str, v: Any, p: Any, off: Any, line: int) -> Action:
    fn = t + "書込する"
    data = c_encode(t, v, f"「{fn}」の「を」", line)
    base = need_addr(p, f"「{fn}」の「へ」", line)
    k = _c_offset(off, fn, line)

    def perform(it: "Interpreter") -> int:
        import ctypes

        if base.value == 0:
            raise SuruError("番地(0x0)へは書き込めません", line)
        ctypes.memmove((base.value + k) & 0xFFFFFFFFFFFFFFFF, data, len(data))
        return len(data)
    return Action(fn, perform)


def _addr_add(p: Any, n: Any, line: int) -> Address:
    base = need_addr(p, "「番地加算する」の「を」", line)
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    if isinstance(n, bool) or not isinstance(n, int) or not _b_ffi.MIN_COMPILED_INT <= n <= _b_ffi.MAX_COMPILED_INT:
        raise SuruError(f"「番地加算する」の「で」は整数でなければなりません(「{format_value(n)}」が渡されました)", line)
    return Address((base.value + n) & 0xFFFFFFFFFFFFFFFF)


def _mem_builtins() -> list:
    out = []
    for t in C_MEM_TYPES:
        out.append(Builtin(t + "読取する", [("から", True), ("で", True)],
                           lambda it, a, line, t=t: _mem_read(t, a["から"], a["で"], line)))
        out.append(Builtin(t + "書込する", [(WO, True), ("へ", True), ("で", True)],
                           lambda it, a, line, t=t: _mem_write(t, a[WO], a["へ"], a["で"], line)))
    return out


STD_PRIMITIVES.extend(_mem_builtins())


# --- C の構造体の形(「C形作成する」): 組と、C と同じ並び(揃えと詰め物)のメモリを行き来する ---
@dataclass(frozen=True, eq=False)
class CField:
    """C形の欄: 型の名前(C_SCALARS か「構造体」)、配列なら要素の数、構造体なら中の形"""

    ctype: str
    count: Any  # 配列の要素の数(配列でなければ None)
    inner: Any = None  # 構造体の欄の形(入れ子設定するまで None)


@dataclass(frozen=True, eq=False)
class CShape:
    """C形: 見本の組と、フィールドごとの欄"""

    sample: Record
    fields: tuple

    def __str__(self) -> str:
        return f"<C形 {short_type_name(self.sample.ctor)}>"


CSHAPE_STRUCT = "構造体"
CSHAPE_MAX_COUNT = 1 << 20  # 配列の欄の要素の数の上限


def _cshape(v: Any, what: str, line: int) -> CShape:
    if not isinstance(v, CShape):
        raise SuruError(f"{what}はC形でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v


def _cfield_spec(s: str, line: int) -> CField:
    """「符号付き32」「符号なし8[16]」「構造体」「構造体[3]」を読む"""
    name, count = s, None
    if s.endswith("]") and "[" in s:
        name, num = s[:-1].split("[", 1)
        if not num.isdigit() or not num.isascii() or not 1 <= int(num) <= CSHAPE_MAX_COUNT:
            raise SuruError(f"C形の欄「{s}」の配列の大きさは 1 から {CSHAPE_MAX_COUNT} までの整数で書きます(「符号なし8[16]」)", line)
        count = int(num)
    if name not in C_SCALARS and name != CSHAPE_STRUCT:
        raise SuruError(f"「{s}」はC形の欄の型ではありません(符号付き8〜64・符号なし8〜64・単精度・小数・番地・真偽・構造体、"
                        "配列は「符号なし8[16]」)", line)
    return CField(name, count)


def _cfield_fits(f: CField, x: Any, k: int, line: int) -> None:
    """見本のフィールドの値 x が欄 f に合うか(合わなければエラー)"""
    def bad(want: str) -> SuruError:
        return SuruError(f"C形の見本の{k}番目のフィールド「{format_value(x)}」は{want}でなければなりません(欄は「{_cfield_name(f)}」)", line)

    if f.count is not None:
        if not isinstance(x, tuple):
            raise bad("リスト")
        items = x
    else:
        items = (x,)
    for y in items:
        if f.ctype == CSHAPE_STRUCT:
            if not isinstance(y, Record):
                raise bad("組")
            if f.inner is not None and y.ctor != f.inner.sample.ctor:
                raise bad(f"「{short_type_name(f.inner.sample.ctor)}」の組")
            continue
        kind = C_SCALARS[f.ctype][2]
        if kind == "p" and not isinstance(y, Address):
            raise bad("番地")
        if kind == "b" and not isinstance(y, bool):
            raise bad("真偽")
        if kind in ("i", "f") and (isinstance(y, bool) or not isinstance(y, (int, float))):
            raise bad("数")


def _cfield_name(f: CField) -> str:
    return f.ctype + (f"[{f.count}]" if f.count is not None else "")


def _cshape_make(sample: Any, specs: Any, line: int) -> CShape:
    if not isinstance(sample, Record) or not sample.fields:
        raise SuruError(f"「C形作成する」の「を」はフィールドのある組でなければなりません(「{format_value(sample)}」が渡されました)", line)
    specs = need_list(specs, "「C形作成する」の「で」", line)
    if len(specs) != len(sample.fields):
        raise SuruError(f"C形の欄の数({len(specs)})が、見本のフィールドの数({len(sample.fields)})と違います", line)
    fields = tuple(_cfield_spec(need_str(s, "C形の欄", line), line) for s in specs)
    for k, (f, x) in enumerate(zip(fields, sample.values), 1):
        _cfield_fits(f, x, k, line)
    return CShape(sample, fields)


def _cshape_nest(shape: Any, k: Any, inner: Any, line: int) -> CShape:
    s = _cshape(shape, "「入れ子設定する」の「を」", line)
    sub = _cshape(inner, "「入れ子設定する」の「に」", line)
    if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= len(s.fields):
        raise SuruError(f"「入れ子設定する」の「で」は 1 から {len(s.fields)} までの欄の番号です(「{format_value(k)}」が渡されました)", line)
    old = s.fields[k - 1]
    if old.ctype != CSHAPE_STRUCT:
        raise SuruError(f"C形の{k}番目の欄は「{_cfield_name(old)}」なので、入れ子にできません(「構造体」と書いた欄だけです)", line)
    f = CField(CSHAPE_STRUCT, old.count, sub)
    _cfield_fits(f, s.sample.values[k - 1], k, line)
    return CShape(s.sample, s.fields[:k - 1] + (f,) + s.fields[k:])


def _cfield_layout(f: CField, line: int) -> tuple[int, int]:
    """欄の (大きさ, 揃え)"""
    if f.ctype == CSHAPE_STRUCT:
        if f.inner is None:
            raise SuruError("C形に、中の形が決まっていない「構造体」の欄があります(「入れ子設定する」で決めます)", line)
        size, align = _cshape_layout(f.inner, line)[:2]
    else:
        size = align = C_SCALARS[f.ctype][1]
    return size * (f.count or 1), align


def _cshape_layout(s: CShape, line: int) -> tuple[int, int, tuple]:
    """C と同じ規則の (大きさ, 揃え, 欄ごとの位置): 欄はその揃えの倍数の位置に置き、全体は一番大きい揃えの倍数"""
    off, top, offs = 0, 1, []
    for f in s.fields:
        size, align = _cfield_layout(f, line)
        off = (off + align - 1) // align * align
        offs.append(off)
        off += size
        top = max(top, align)
    return (off + top - 1) // top * top, top, tuple(offs)


def _cshape_put(s: CShape, x: Any, out: bytearray, at: int, line: int) -> None:
    """組 x を out[at:] に C の並びで書く"""
    if not isinstance(x, Record) or x.ctor != s.sample.ctor:
        raise SuruError(f"「{format_value(x)}」はC形と違う組です(C形は「{short_type_name(s.sample.ctor)}」)", line)
    _, _, offs = _cshape_layout(s, line)
    for k, (f, v, off) in enumerate(zip(s.fields, x.values, offs), 1):
        items = (v,)
        if f.count is not None:
            if not isinstance(v, tuple) or len(v) != f.count:
                raise SuruError(f"「{format_value(v)}」は{f.count}個の要素のリストではありません({k}番目のフィールド「{x.fields[k - 1]}」)", line)
            items = v
        size = _cfield_layout(CField(f.ctype, None, f.inner), line)[0]
        for i, y in enumerate(items):
            if f.ctype == CSHAPE_STRUCT:
                _cshape_put(f.inner, y, out, at + off + i * size, line)
            else:
                data = c_encode(f.ctype, y, f"{k}番目のフィールド「{x.fields[k - 1]}」", line)
                out[at + off + i * size:at + off + (i + 1) * size] = data


def _cshape_get(s: CShape, data: bytes, at: int, line: int) -> Record:
    _, _, offs = _cshape_layout(s, line)
    values = []
    for f, off in zip(s.fields, offs):
        size = _cfield_layout(CField(f.ctype, None, f.inner), line)[0]
        items = []
        for i in range(f.count or 1):
            p = at + off + i * size
            if f.ctype == CSHAPE_STRUCT:
                items.append(_cshape_get(f.inner, data, p, line))
            else:
                items.append(_c_decode(f.ctype, data[p:p + size], line))
        values.append(tuple(items) if f.count is not None else items[0])
    return Record(s.sample.ctor, s.sample.type_name, s.sample.fields, tuple(values))


def _cshape_bytes(x: Any, shape: Any, line: int) -> bytes:
    s = _cshape(shape, "「C直列化する」の「で」", line)
    out = bytearray(_cshape_layout(s, line)[0])
    _cshape_put(s, x, out, 0, line)
    return bytes(out)


def _cshape_from_bytes(b: Any, shape: Any, line: int) -> Record:
    data = need_bytes(b, "「C復元する」の「を」", line)
    s = _cshape(shape, "「C復元する」の「で」", line)
    n = _cshape_layout(s, line)[0]
    if len(data) != n:
        raise SuruError(f"バイト列の長さがC形と違います(C形は {n} バイト、バイト列は {len(data)} バイト)", line)
    return _cshape_get(s, data, 0, line)


def _struct_read(p: Any, off: Any, shape: Any, line: int) -> Action:
    base = need_addr(p, "「構造体読取する」の「から」", line)
    k = _c_offset(off, "構造体読取する", line)
    s = _cshape(shape, "「構造体読取する」の「を」", line)
    n = _cshape_layout(s, line)[0]

    def perform(it: "Interpreter") -> Any:
        import ctypes

        if base.value == 0:
            raise SuruError("番地(0x0)からは読み取れません", line)
        return _cshape_get(s, ctypes.string_at((base.value + k) & 0xFFFFFFFFFFFFFFFF, n), 0, line)
    return Action("構造体読取する", perform)


def _struct_write(x: Any, p: Any, off: Any, shape: Any, line: int) -> Action:
    s = _cshape(shape, "「構造体書込する」の「に」", line)
    data = _cshape_bytes(x, s, line)
    base = need_addr(p, "「構造体書込する」の「へ」", line)
    k = _c_offset(off, "構造体書込する", line)

    def perform(it: "Interpreter") -> int:
        import ctypes

        if base.value == 0:
            raise SuruError("番地(0x0)へは書き込めません", line)
        ctypes.memmove((base.value + k) & 0xFFFFFFFFFFFFFFFF, data, len(data))
        return len(data)
    return Action("構造体書込する", perform)


STD_PRIMITIVES.extend([
    Builtin("C形作成する", [(WO, True), ("で", True)], lambda it, a, line: _cshape_make(a[WO], a["で"], line)),
    Builtin("入れ子設定する", [(WO, True), ("で", True), ("に", True)],
            lambda it, a, line: _cshape_nest(a[WO], a["で"], a["に"], line)),
    Builtin("C大きさにする", [(WO, True)],
            lambda it, a, line: _cshape_layout(_cshape(a[WO], "「C大きさにする」の「を」", line), line)[0]),
    Builtin("C揃えにする", [(WO, True)],
            lambda it, a, line: _cshape_layout(_cshape(a[WO], "「C揃えにする」の「を」", line), line)[1]),
    Builtin("C位置にする", [(WO, True), ("で", True)], lambda it, a, line: _cshape_offset(a[WO], a["で"], line)),
    Builtin("C直列化する", [(WO, True), ("で", True)], lambda it, a, line: _cshape_bytes(a[WO], a["で"], line)),
    Builtin("C復元する", [(WO, True), ("で", True)], lambda it, a, line: _cshape_from_bytes(a[WO], a["で"], line)),
    Builtin("構造体読取する", [("から", True), ("で", True), (WO, True)],
            lambda it, a, line: _struct_read(a["から"], a["で"], a[WO], line)),
    Builtin("構造体書込する", [(WO, True), ("へ", True), ("で", True), ("に", True)],
            lambda it, a, line: _struct_write(a[WO], a["へ"], a["で"], a["に"], line)),
])


def _cshape_offset(shape: Any, k: Any, line: int) -> int:
    s = _cshape(shape, "「C位置にする」の「を」", line)
    if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= len(s.fields):
        raise SuruError(f"「C位置にする」の「で」は 1 から {len(s.fields)} までの欄の番号です(「{format_value(k)}」が渡されました)", line)
    return _cshape_layout(s, line)[2][k - 1]


def _errno() -> int:
    import ctypes

    return ctypes.get_errno()


def _abort(it: Any, a: dict, line: int) -> Any:
    raise SuruError(need_str(a[WO], "「中断する」の「を」", line), line)


PRELUDE_PRIMITIVES = [
    Builtin("中断する", [(WO, True)], _abort),
    Builtin("失敗説明する", [(WO, True), ("で", True)], lambda it, a, line: _interp.explain_failure(it, a, line)),
    Builtin("失敗詳細にする", [(WO, True)], lambda it, a, line: _interp.failure_detail_of(it, a, line)),
    Builtin("数値確認する", [(WO, True)], lambda it, a, line: _interp.number_check(it, a, line)),
    Builtin("入力確認する", [(WO, False)], lambda it, a, line: _interp.input_check(it, a, line)),
    Builtin("試算する", [(WO, True)], lambda it, a, line: _interp.calc_try(it, a, line)),
]


def _fail_action(v: Any, line: int) -> Action:
    msg = need_str(v, "「失敗する」の「を」", line)

    def perform(it: "Interpreter") -> Any:
        raise SuruError(msg, line)
    return Action("失敗する", perform)


def _try(m: Any, alt: Any, line: int) -> Any:
    """「m を 代わり で 試行する」: m を行い、実行時エラーになったら、エラーの文を標準エラーに書いて 代わり を行う。
    「で」を省くと、成功なら 結果 の 成功、実行時エラーなら エラーの文 の 失敗(標準エラーには書かない)"""
    for v, p in ((m, "を"), (alt, "で")):
        if v is None:
            continue
        if not isinstance(v, ACTION_TYPES):
            raise SuruError(f"「試行する」の「{p}」は動作でなければなりません(「{format_value(v)}」が渡されました)", line)

    if alt is None:
        def perform_result(it: "Interpreter") -> Any:
            try:
                return Record("成功", "成否", ("値",), (it.perform(m),))
            except SuruError as e:
                return _interp.caught_failure(e)
            except RecursionError:
                return Record("失敗", "成否", ("理由",), ("再帰が深すぎます",))

        return Action("試行する", perform_result)

    def perform(it: "Interpreter") -> Any:
        try:
            return it.perform(m)
        except SuruError as e:
            print(f"エラー: {e}", file=sys.stderr, flush=True)
        except RecursionError:
            print("エラー: 再帰が深すぎます", file=sys.stderr, flush=True)
        return it.perform(alt)

    return Action("試行する", perform)


def _finally(m: Any, cleanup: Any, line: int) -> Any:
    """「m を 後始末 で 後始末実行する」: m を行い、成功しても実行時エラーでも 後始末 を行う。
    結果は m の結果。m がエラーなら、後始末のあとで同じエラーを続ける"""
    for v, p in ((m, "を"), (cleanup, "で")):
        if not isinstance(v, ACTION_TYPES):
            raise SuruError(f"「後始末実行する」の「{p}」は動作でなければなりません(「{format_value(v)}」が渡されました)", line)

    def perform(it: "Interpreter") -> Any:
        try:
            r = it.perform(m)
        except (SuruError, RecursionError):
            it.perform(cleanup)
            raise
        it.perform(cleanup)
        return r

    return Action("後始末実行する", perform)


def _chr(v: Any, line: int) -> str:
    n = need_num(v, line)
    if not isinstance(n, int) or not 0 <= n <= 0x10FFFF or 0xD800 <= n <= 0xDFFF:
        raise SuruError(f"「{format_value(v)}」は文字の番号ではありません", line)
    return chr(n)


def _ord(v: Any, line: int) -> int:
    s = need_str(v, "「文字コードにする」の「を」", line)
    if len(s) != 1:
        raise SuruError(f"「文字コードにする」の「を」は1文字の文字列です(「{s}」)", line)
    return ord(s)


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from . import ffi as _b_ffi
from .. import interp as _interp
