# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""「する」の静的な型検査

型を書かなくても、実行する前に型の間違いを見つける。Hindley–Milner の型推論を、
助詞つきの引数に合わせて広げたもの。

    python3 suru.py --検査 ファイル

調べるもの: 数・文字列・真偽・リスト・関数・組・選択肢のある型・場合分け・場合ごとの定義・
述語(第1段階)、性質の関数(第2段階)、動作(手順・してから・した 結果・結果にする・の 結果)と
型の引数をとる型(第3段階)。

自分の型は、フィールドごとに型の引数を持つ(「数 の 『たぶん』」)。自分自身を中に持つ
フィールド(木の「左」)は、推論の途中で型が無限に続くと分かったところで「その型自身」とし、
初めからやり直す。エラーでは、いつも同じ型で使うフィールドの型の引数は省いて表示する。
"""

from __future__ import annotations

import itertools
import os
from dataclasses import fields as dc_fields
from dataclasses import is_dataclass
from typing import Any

from .paths import PRELUDE_PATH
from .errors import SuruError, module_error
from .lexer import GA, HOLE, KW_KATSU, KW_MATAHA, MODULE_SEP, RESULT, SURU, WO, is_predicate
from .nodes import (
    visit_method,
    BinOp, Block, Call, Chain, Construct, Define, Do, Each, Field, If, Import, Lambda, ListLit, Match, Module, NamedConstruct, Neg, Not, Num, PBind, PCtor, PNamed, PSeq, PValue, ParseContext, Prop, Ref, Run, Sequel, Str, TOP_LEVEL_ONLY, TraitDecl, TraitImpl, TypeFun, TypeName, TypeSig, TypeVarName, Update, Var,
)
from .parser import TUPLE_TYPE, parse_program
from .loader import short_type_name
from .interp import (
    BIND, LIB_PRIMITIVES, MAP, MAPPABLE, MONAD, SHOWABLE, TO_STRING, UNIT, UNWRAP_TYPES, call_name, run_key, collect_runs,
)

# ---------------------------------------------------------------------------
# 型
# ---------------------------------------------------------------------------

_ids = itertools.count()


class TVar:
    """まだ決まっていない型(型変数)"""

    __slots__ = ("id", "ref")

    def __init__(self) -> None:
        self.id = next(_ids)
        self.ref: Any = None


class PureVar(TVar):
    """「x を 結果にする」の型。どの動作(連鎖可能な型)になるかは、連鎖する相手で決まる。
    c は結果の型。動作やリストとそろえると、その結果の型を c とそろえる"""

    __slots__ = ("c",)

    def __init__(self, c: Any) -> None:
        super().__init__()
        self.c = c


class TCon:
    """数・文字列・真偽、リスト(要素の型)、動作(結果の型)、組や選択肢のある型"""

    __slots__ = ("name", "args")

    def __init__(self, name: str, args: tuple = ()):
        self.name = name
        self.args = tuple(args)


class TFun:
    """関数。引数は (助詞, 型) の並び(定義の順)。関数の値として渡すときは順番で合わせる。
    real: 助詞が本物(定義・無名関数・部分適用・型の宣言のもの。組み込みの型の「を」の仮置きではない)。
    strict: 受け取った関数を助詞を付けて呼ぶところがある(助詞もそろえる。#104)"""

    __slots__ = ("params", "result", "real", "strict")

    def __init__(self, params: list, result: Any, real: bool = False, strict: bool = False):
        self.params = list(params)
        self.result = result
        self.real = real
        self.strict = strict


NUM, STR, BOOL = TCon("数"), TCon("文字列"), TCon("真偽")


def lst(t: Any) -> TCon:
    return TCon("リスト", (t,))


def act(t: Any) -> TCon:
    return TCon("動作", (t,))


# 十進数(「十進」の 十進)に算術や大小の演算子を使ったときに案内する関数(Go 版の decimalOpHint と同じ)
DECIMAL_OP_FUNCS = {
    "+": "a に b を 十進加算する",
    "-": "a から b を 十進減算する",
    "*": "a に b を 十進乗算する",
    "/": "a を b で 桁数 へ 端数方式 に 十進除算する",
    "<": "a を b で 十進比較する",
    ">": "a を b で 十進比較する",
    "<=": "a を b で 十進比較する",
    ">=": "a を b で 十進比較する",
}


def is_decimal_type(t: Any) -> bool:
    t = prune(t)
    return isinstance(t, TCon) and not t.args and (t.name == "十進" or t.name.endswith("内の十進"))


def decimal_op_hint(op: str, a: Any, b: Any) -> str:
    """十進数に「+」などを使ったときのエラーの文(そうでなければ「」)"""
    if op not in DECIMAL_OP_FUNCS or not (is_decimal_type(a) or is_decimal_type(b)):
        return ""
    return (f"十進数には「{op}」を使えません。「十進」の関数で「{DECIMAL_OP_FUNCS[op]}」のように書きます"
            "(「1.5」 を 十進にする のように、数は文字列から十進数にします)")


def prune(t: Any) -> Any:
    while isinstance(t, TVar) and t.ref is not None:
        t = t.ref
    return t


def ftv(t: Any, out: set | None = None) -> set:
    out = set() if out is None else out
    t = prune(t)
    if isinstance(t, TVar):
        out.add(t)
        if isinstance(t, PureVar):
            ftv(t.c, out)
    elif isinstance(t, TCon):
        for a in t.args:
            ftv(a, out)
    elif isinstance(t, TFun):
        for _, a in t.params:
            ftv(a, out)
        ftv(t.result, out)
    return out


class Mismatch(Exception):
    pass


class ParticleMismatch(Mismatch):
    """助詞を付けて呼ぶ関数の、助詞が違う"""


class Occurs(Mismatch):
    """v を t にすると型が無限に続く"""

    def __init__(self, v: TVar, t: Any):
        super().__init__()
        self.v, self.t = v, t


def occurs(v: TVar, t: Any) -> bool:
    return v in ftv(t)


BASIC = ("数", "文字列", "真偽", "番地", "バイト列")
NUM_ALIASES = ("小数", "整数", "無", "単精度")  # 外部の関数の宣言で使う数の別名
MONADS = ("動作", "リスト")  # 組み込みの連鎖可能な型
CSHAPE = "C形"  # C の構造体の形(「C形作成する」。型の引数は組の型)

# 自分の型のフィールドごとの、いつも使う型(型名 → 引数ごとの型か None)。エラーの表示で、
# 引数がすべてこの型(かどうでもよい型変数)なら省く
_usual: dict = {}

# 「結果にする」の値を自分の型とそろえたもの(Checker が、その型の「結果にする」の実装で確かめる)
_pure_deferred: list = []


def _bind(v: TVar, t: Any) -> None:
    if occurs(v, t):
        raise Occurs(v, t)
    v.ref = t


def unify(a: Any, b: Any) -> None:
    a, b = prune(a), prune(b)
    if a is b:
        return
    if isinstance(b, PureVar) and not isinstance(a, PureVar):
        a, b = b, a
    if isinstance(a, PureVar):
        if isinstance(b, PureVar):
            unify(a.c, b.c)
        elif isinstance(b, TVar):
            _bind(b, a)
            return
        elif isinstance(b, TCon) and b.name in MONADS:
            unify(a.c, b.args[0])
        elif isinstance(b, TCon) and b.name not in BASIC:
            _pure_deferred.append((a.c, b))
        else:
            raise Mismatch()
        _bind(a, b)
        return
    if isinstance(a, TVar):
        _bind(a, b)
        return
    if isinstance(b, TVar):
        unify(b, a)
        return
    if isinstance(a, TCon) and isinstance(b, TCon):
        if {a.name, b.name} == {TUPLE_TYPE, "リスト"}:
            # 要素ごとに型の決まったリスト(「a と b を 受け取って」など)に、同じ型の要素のリストを合わせる
            tup, elem = (a, b.args[0]) if a.name == TUPLE_TYPE else (b, a.args[0])
            for x in tup.args:
                unify(x, elem)
            return
        if a.name != b.name or len(a.args) != len(b.args):
            raise Mismatch()
        for x, y in zip(a.args, b.args):
            unify(x, y)
        return
    if isinstance(a, TFun) and isinstance(b, TFun):
        if len(a.params) != len(b.params):
            raise Mismatch()
        if (a.strict or b.strict) and a.real and b.real:
            # 助詞を付けて呼ばれる関数は、助詞もそろえる(助詞ごとに合わせる)
            bp = dict(b.params)
            if sorted(bp) != sorted(p for p, _ in a.params):
                raise ParticleMismatch()
            a.strict = b.strict = True
            for p, x in a.params:
                unify(x, bp[p])
        else:
            for (_, x), (_, y) in zip(a.params, b.params):
                unify(x, y)
        unify(a.result, b.result)
        return
    raise Mismatch()


# --- 表示 ---

VAR_NAMES = "甲乙丙丁戊己庚辛壬癸"


class Namer:
    def __init__(self, *ts: Any) -> None:
        self.names: dict[TVar, str] = {}
        # 一度しか出てこない型変数(どんな型でもよいところ)。自分の型の引数がこれだけなら省く
        counts: dict = {}
        for t in ts:
            _count_vars(t, counts)
        self.lonely = {v for v, n in counts.items() if n == 1}

    def ordinary(self, t: TCon) -> bool:
        usual = _usual.get(t.name) or [None] * len(t.args)
        if len(usual) != len(t.args):
            return False
        return all(prune(a) in self.lonely or (u is not None and _teq(a, u)) for a, u in zip(t.args, usual))

    def __call__(self, t: Any, nested: bool = False) -> str:
        t = prune(t)
        if isinstance(t, PureVar):
            s = f"{self(t.c, True)} を 結果にしたもの"
            return f"（{s}）" if nested else s
        if isinstance(t, TVar):
            if t not in self.names:
                k = len(self.names)
                self.names[t] = VAR_NAMES[k] if k < len(VAR_NAMES) else f"型{k + 1}"
            return self.names[t]
        if isinstance(t, TCon) and t.name == TUPLE_TYPE:
            return "（" + " と ".join(self(a, True) for a in t.args) + "）"
        if isinstance(t, TCon):
            if not t.args or (t.name not in MONADS and self.ordinary(t)):
                return t.name
            inner = " と ".join(self(a, True) for a in t.args)
            s = f"{inner} の {t.name}" if len(t.args) == 1 else f"（{inner}） の {t.name}"
            return f"（{s}）" if nested else s
        if isinstance(t, TFun):
            if not t.params:
                return f"（{self(t.result, True)} を 返すこと）"
            ps = " ".join(f"{self(x, True)} {p}" for p, x in t.params)
            return f"（{ps} 受け取って {self(t.result, True)} を 返すこと）"
        return "?"


def _count_vars(t: Any, counts: dict) -> None:
    t = prune(t)
    if isinstance(t, TVar):
        counts[t] = counts.get(t, 0) + 1
        if isinstance(t, PureVar):
            _count_vars(t.c, counts)
    elif isinstance(t, TCon):
        for a in t.args:
            _count_vars(a, counts)
    elif isinstance(t, TFun):
        for _, a in t.params:
            _count_vars(a, counts)
        _count_vars(t.result, counts)


def show(*ts: Any) -> list[str]:
    n = Namer(*ts)
    return [n(t) for t in ts]


# --- 型スキーム(多相) ---


class Constraint:
    """型の条件。t が決まったときに確かめる。
    kinds があれば「t はこれらの型のどれか」、trait があれば「t は性質を持ち、method の型は実装の型と同じ」。
    op は動作の条件: "bind"(t を連鎖する。extra は 結果・続きの値・全体)、"map"(t を写像する。
    extra は 結果・関数の値・全体)、"wrap"(手順の最後の値 t。extra は 手順の値)、
    "flatten"(動作の続きの値 t。extra は 動作の結果)"""

    __slots__ = ("t", "kinds", "message", "trait", "method", "ftype", "line", "op", "extra")

    def __init__(self, t: Any, line: Any, kinds: tuple = (), message: str = "",
                 trait: str = "", method: str = "", ftype: Any = None, op: str = "", extra: tuple = ()):
        self.t, self.line, self.kinds, self.message = t, line, kinds, message
        self.trait, self.method, self.ftype = trait, method, ftype
        self.op, self.extra = op, tuple(extra)

    def subst(self, m: dict) -> "Constraint":
        return Constraint(
            _subst(self.t, m), self.line, self.kinds, self.message, self.trait, self.method,
            _subst(self.ftype, m) if self.ftype is not None else None,
            self.op, tuple(_subst(x, m) for x in self.extra),
        )

    def type_vars(self) -> set:
        out = ftv(self.t)
        if self.ftype is not None:
            ftv(self.ftype, out)
        for x in self.extra:
            ftv(x, out)
        return out


class Scheme:
    """多相な型: 「すべての vars について t」。constraints は使うたびに写して確かめる条件"""

    def __init__(self, vars_: list, t: Any, constraints: list | None = None):
        self.vars = vars_
        self.t = t
        self.constraints = constraints or []
        # 自由な型変数がない(全部 vars)と分かったら 真。vars の型変数は後から決まらないので、ずっと閉じたまま
        self.closed = False

    def instantiate(self, pending: list | None = None) -> Any:
        mapping: dict = {v: PureVar(None) if isinstance(v, PureVar) else TVar() for v in self.vars}
        for v in self.vars:
            if isinstance(v, PureVar):
                mapping[v].c = _subst(v.c, mapping)
        if pending is not None:
            pending.extend(c.subst(mapping) for c in self.constraints)
        return _subst(self.t, mapping)


def _subst(t: Any, m: dict) -> Any:
    t = prune(t)
    if isinstance(t, TVar):
        if t in m:
            return m[t]
        if isinstance(t, PureVar) and ftv(t.c) & m.keys():
            return PureVar(_subst(t.c, m))
        return t
    if isinstance(t, TCon):
        return TCon(t.name, tuple(_subst(a, m) for a in t.args)) if t.args else t
    if isinstance(t, TFun):
        return TFun([(p, _subst(a, m)) for p, a in t.params], _subst(t.result, m), t.real, t.strict)
    return t


class TEnv:
    def __init__(self, parent: "TEnv | None" = None):
        self.vars: dict[str, Any] = {}  # 名前 → 型 か Scheme
        self.parent = parent
        # 読み込んだファイルの「非公開とする」名前 → そのファイルの名前(見えないが、
        # 呼べば型の検査で「定義されていません」にする)
        self.hidden: dict[str, str] = {}

    def lookup(self, name: str) -> Any:
        e: TEnv | None = self
        while e is not None:
            if name in e.vars:
                return e.vars[name]
            e = e.parent
        return None

    def hidden_in(self, name: str) -> str | None:
        """name が読み込んだファイルの非公開の名前なら、そのファイルの名前"""
        e: TEnv | None = self
        while e is not None:
            if name in e.hidden:
                return e.hidden[name]
            e = e.parent
        return None

    def free_vars(self) -> set:
        out: set = set()
        e: TEnv | None = self
        while e is not None:
            for v in e.vars.values():
                if isinstance(v, Scheme):
                    # 一番外の定義の型はほとんど閉じているので、毎回数え直さない(大きなプログラムで型の検査が遅くなっていた)
                    if v.closed:
                        continue
                    fv = ftv(v.t) - set(v.vars)
                    if not fv:
                        v.closed = True
                    out |= fv
                else:
                    ftv(v, out)
            e = e.parent
        return out


class PrimRef:
    """標準ライブラリの組み込み(「標準内の逆順にする」)。呼んだところで PRIM_CALLS の型の規則で調べる"""

    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name


# ---------------------------------------------------------------------------
# 依存関係(相互再帰する定義をまとめて推論するため)
# ---------------------------------------------------------------------------


def referenced_names(node: Any, out: set) -> set:
    if isinstance(node, (Var, Call, Ref)):
        out.add(node.name)
    if isinstance(node, (Do, Chain, Run)):
        out.update((BIND, UNIT))  # 自分の型の「連鎖する」の実装を使う
    if isinstance(node, Field) and node.name == RESULT:
        out.update((MAP, BIND, UNIT))
    if isinstance(node, (list, tuple)):
        for x in node:
            referenced_names(x, out)
    elif isinstance(node, dict):
        for x in node.values():
            referenced_names(x, out)
    elif is_dataclass(node) and not isinstance(node, type):
        for f in dc_fields(node):
            referenced_names(getattr(node, f.name), out)
    return out


def sccs(defs: list, aliases: dict | None = None) -> list[list]:
    """強連結成分。依存される側から順に返す(Tarjan)。
    aliases は「性質の関数の名前 → その実装の定義の名前」(呼び出しは実装に依存する)"""
    aliases = aliases or {}
    names = {d.name: d for d in defs}
    graph = {}
    for d in defs:
        refs = set()
        for n in referenced_names(d.body, set()):
            refs.add(n)
            refs.update(aliases.get(n, ()))
        graph[d.name] = [n for n in refs if n in names]
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set = set()
    out: list[list] = []
    counter = itertools.count()

    def visit(v: str) -> None:
        index[v] = low[v] = next(counter)
        stack.append(v)
        on.add(v)
        for w in graph[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(names[w])
                if w == v:
                    break
            out.append(comp)

    for d in defs:
        if d.name not in index:
            visit(d.name)
    return out


# ---------------------------------------------------------------------------
# 推論
# ---------------------------------------------------------------------------


def _line(node: Any, default: Any = None) -> Any:
    return getattr(node, "line", None) or default


def first_line(node: Any) -> Any:
    """式の中で最初に見つかる行番号(行を持たない式のエラー用)"""
    line = getattr(node, "line", None)
    if line:
        return line
    if isinstance(node, (list, tuple)):
        items = list(node)
    elif isinstance(node, dict):
        items = list(node.values())
    elif is_dataclass(node) and not isinstance(node, type):
        items = [getattr(node, f.name) for f in dc_fields(node)]
    else:
        return None
    for x in items:
        line = first_line(x)
        if line:
            return line
    return None


# ---------------------------------------------------------------------------
# 自分の型の形(型の引数)
# ---------------------------------------------------------------------------

TVAR_KEY = "\0"  # フィールドの型を書いた型の、型の引数(甲・乙 …)の印
SELF = TCon("\0自身")  # 再帰するフィールドの型の中で「その型自身」を表す印


MAX_ERRORS = 20  # 型の検査で一度に出す間違いの数の上限(#262)


class Restart(Exception):
    """自分自身を中に持つフィールドが見つかったので、初めから推論し直す"""


class Shapes:
    """自分の型のフィールドの型の決め方。推論をやり直しても引き継ぐ。
    フィールドは (型名, フィールド名) で表し、同じ型の形どうしで同じ名前のフィールドは同じ型にする。
    ふつうのフィールドは型の引数になる。recursive は自分自身を中に持つフィールドの型(SELF と
    ほかのフィールドの ph を含む)"""

    def __init__(self, ctx: ParseContext):
        self.keys: dict[str, list] = {}
        # フィールドの型を書いた型(「番号 は 数 で … の 組」): (型名, フィールド名) → 型の書き方。
        # この型の引数はフィールドではなく、書いた 甲・乙 …(出てきた順)で、keys には (型名, TVAR_KEY + 甲) を置く
        self.declared: dict = {}
        self.declared_vars: dict[str, list] = {}
        field_types = getattr(ctx, "field_types", {})
        for _, (tname, fs) in ctx.ctors.items():
            if tname in field_types:
                if tname not in self.keys:
                    vs: list = []
                    for te in field_types[tname].values():
                        _type_var_names(te, vs)
                    self.declared_vars[tname] = vs
                    self.keys[tname] = [(tname, TVAR_KEY + v) for v in vs]
                    for f, te in field_types[tname].items():
                        self.declared[(tname, f)] = te
                continue
            ks = self.keys.setdefault(tname, [])
            for f in fs:
                if (tname, f) not in ks:
                    ks.append((tname, f))
        self.ph = {k: TVar() for ks in self.keys.values() for k in ks}
        self.recursive: dict = {}

    def params(self, tname: str) -> list:
        return [k for k in self.keys.get(tname, []) if k not in self.recursive]

    def is_user(self, t: Any) -> bool:
        return isinstance(t, TCon) and t.name in self.keys and len(t.args) == len(self.params(t.name))

    def find_recursion(self, v: TVar, t: Any) -> bool:
        """v を t にそろえると型が無限に続くとき、t の中の自分の型で、引数に v を含むものがあれば、
        そのフィールドを「自分自身を中に持つ」ことにする"""
        for n in _nodes(t):
            if not self.is_user(n) or n.name in self.declared_vars:
                continue
            ps = self.params(n.name)
            for i, a in enumerate(n.args):
                if v not in ftv(a):
                    continue
                mapping: dict = {}
                for j, b in enumerate(n.args):
                    rb = prune(b)
                    if j != i and isinstance(rb, TVar) and rb is not v:
                        mapping[rb] = self.ph[ps[j]]
                self.recursive[ps[i]] = _template(a, n, v, t, mapping)
                # 同じ値のほかのフィールドに、そろえられる同じ型がもう入っていれば、それも自分自身を中に持つ
                # (やり直す回数を減らす。「木 の 木」のように型の引数が違う同じ型は入れ子の別の型なので除く)
                for j, b in enumerate(n.args):
                    if j != i and any(isinstance(m, TCon) and m.name == n.name and _compatible(m, n) for m in _nodes(b)):
                        self.recursive[ps[j]] = _template(b, n, TVar(), TVar(), mapping)
                return True
        return False

    def learn_usual(self, instances: list) -> bool:
        """どの使い方でも同じ型(型変数を含まない)のフィールドを覚える(エラーの表示を短くするため)"""
        found = False
        for tname in self.keys:
            ps = self.params(tname)
            mine = [x for x in instances if x.name == tname and len(x.args) == len(ps)]
            usual = []
            for j in range(len(ps)):
                ts = [prune(x.args[j]) for x in mine]
                ok = bool(ts) and not any(ftv(x) for x in ts) and all(_teq(ts[0], x) for x in ts[1:])
                usual.append(_subst(ts[0], {}) if ok else None)
                found = found or ok
            _usual[tname] = usual
        return found


def _type_var_names(te: Any, out: list) -> None:
    """型の書き方 te の中の 甲・乙 … を、出てきた順に out に足す"""
    if isinstance(te, TypeVarName):
        if te.name not in out:
            out.append(te.name)
    elif isinstance(te, TypeFun):
        for _, a in te.params:
            _type_var_names(a, out)
        _type_var_names(te.result, out)
    elif isinstance(te, TypeName):
        for a in te.args:
            _type_var_names(a, out)


def _nodes(t: Any, out: list | None = None) -> list:
    out = [] if out is None else out
    t = prune(t)
    if isinstance(t, TCon):
        out.append(t)
        for a in t.args:
            _nodes(a, out)
    elif isinstance(t, TFun):
        for _, a in t.params:
            _nodes(a, out)
        _nodes(t.result, out)
    return out


def _template(a: Any, node: TCon, v: TVar, t: Any, mapping: dict) -> Any:
    """再帰するフィールドの型 a を、推論の型変数を含まない形にする(node は SELF、v は t)"""
    fresh: dict = {}
    seen = [False]

    def build(x: Any) -> Any:
        x = prune(x)
        if x is node or (isinstance(x, TCon) and x.name == node.name):
            # 同じ型は同じ型の引数で中に持つ(別の型の引数のまま覚えると、後でフィールドがまた再帰するものに
            # なって型の引数の数が変わったとき、そろわなくなる)
            return SELF
        if x is v:
            if seen[0]:
                return TVar()
            seen[0] = True
            return build(t)
        if isinstance(x, TVar):
            if x in mapping:
                return mapping[x]
            return fresh.setdefault(x, TVar())
        if isinstance(x, TCon):
            return TCon(x.name, tuple(build(y) for y in x.args)) if x.args else x
        if isinstance(x, TFun):
            return TFun([(p, build(y)) for p, y in x.params], build(x.result), x.real, x.strict)
        return x

    return build(a)


def _compatible(a: Any, b: Any) -> bool:
    """a と b をそろえられそうか(型変数は何にでもそろうとみなす。何も決めない)"""
    a, b = prune(a), prune(b)
    if a is b or isinstance(a, TVar) or isinstance(b, TVar):
        return True
    if isinstance(a, TCon) and isinstance(b, TCon):
        return a.name == b.name and len(a.args) == len(b.args) and all(map(_compatible, a.args, b.args))
    if isinstance(a, TFun) and isinstance(b, TFun):
        return (len(a.params) == len(b.params) and all(_compatible(x, y) for (_, x), (_, y) in zip(a.params, b.params))
                and _compatible(a.result, b.result))
    return False


def _teq(a: Any, b: Any) -> bool:
    a, b = prune(a), prune(b)
    if isinstance(a, TCon) and isinstance(b, TCon):
        return a.name == b.name and len(a.args) == len(b.args) and all(map(_teq, a.args, b.args))
    if isinstance(a, TFun) and isinstance(b, TFun):
        return (len(a.params) == len(b.params) and all(_teq(x, y) for (_, x), (_, y) in zip(a.params, b.params))
                and _teq(a.result, b.result))
    return a is b


def _fill(t: Any, mapping: dict, self_t: Any) -> Any:
    if t is SELF:
        return self_t
    if isinstance(t, TVar):
        return mapping.get(t, t)
    if isinstance(t, TCon):
        return TCon(t.name, tuple(_fill(a, mapping, self_t) for a in t.args)) if t.args else t
    if isinstance(t, TFun):
        return TFun([(p, _fill(a, mapping, self_t)) for p, a in t.params], _fill(t.result, mapping, self_t), t.real, t.strict)
    return t


class Checker:
    def __init__(self, ctx: ParseContext, shapes: Shapes | None = None):
        self.ctx = ctx
        # 「した 中身」の失敗を返す先: ("関数", 値の型) / ("手順", 結果の型, [使ったか]) / ("なし",)
        self.exits: list = []
        self.shapes = shapes or Shapes(ctx)
        self.instances: list[TCon] = []  # 作った自分の型(いつも同じ型のフィールドを見つけるため)
        _pure_deferred.clear()
        self.traits: dict[str, dict] = {}  # 性質 → {"methods": {関数名: 引数}, "defaults": {関数名}}
        self.method_trait: dict[str, str] = {}  # 性質の関数 → 性質
        self.impls: dict[tuple[str, str], set] = {}  # (性質, 型名) → 実装した関数
        self.show_impls: set[str] = set()  # 「表示可能」の実装の定義の名前(文字列を返す)
        self.aliases: dict[str, list] = {}
        self.pending: list[Constraint] = []  # まだ確かめていない条件
        self.line: Any = None  # 今見ている式の行(位置の分からない式のエラー用)
        self.env: TEnv = TEnv()  # 組み込み関数の型を調べるときの環境
        self.mono_names: set = set()  # 今推論している定義の名前(引数と区別する)

    # --- エラー ---------------------------------------------------------

    def error_at(self, message: str, line: Any) -> SuruError:
        return SuruError(message, line or self.line)

    def unify(self, a: Any, b: Any) -> None:
        """a と b をそろえる。自分の型が無限に続くなら、そのフィールドを再帰するものにしてやり直す"""
        try:
            unify(a, b)
        except Occurs as e:
            if self.shapes.find_recursion(e.v, e.t):
                raise Restart() from None
            raise Mismatch() from None

    def unify_or(self, a: Any, b: Any, line: Any, message: "Any") -> None:
        """a と b をそろえる。そろわなければ message(a, b の表示) のエラー"""
        try:
            self.unify(a, b)
        except Mismatch as e:
            sa, sb = show(a, b)
            note = ("(受け取る関数は、助詞を付けて呼ばれるので、残りの引数の助詞もそろえてください)"
                    if isinstance(e, ParticleMismatch) else "")
            raise self.error_at(message(sa, sb) + note, line) from None

    def expect(self, actual: Any, expected: Any, line: Any, what: str) -> None:
        self.unify_or(
            actual, expected, line,
            lambda sa, sb: f"{what}には{sb}が必要ですが、{sa}になっています",
        )

    # --- プログラム -----------------------------------------------------

    def check_program(self, program: list, want: Any = ()) -> None:
        """want に入っている文(id)の式の型を self.recorded に、定義の型の環境を self.env に残す(対話モードで使う)"""
        self.base = TEnv()  # 性質の実装(どのファイルのものも)
        self.checked: dict = {}  # 読み込んだファイル(絶対パス → その定義の型)
        self.recorded: dict = {}
        # lib/ のファイルそのものを調べるときは、そのファイルの組み込みも見える
        path = os.path.abspath(self.ctx.path) if getattr(self.ctx, "path", "") else ""
        names = [b.name for b in LIB_PRIMITIVES.get(path, ())] if path else []
        # 一番外の定義と文で見つけた間違いは、ここに集めて最後にまとめて出す(互いに関係しないものを一度に。#262)
        self.errors: list = []
        env = self.env = self.check_unit(program, {n: PrimRef(n) for n in names} or None, top=True)
        for s in program:
            if isinstance(s, (Define,) + TOP_LEVEL_ONLY):
                continue
            self.line = first_line(s)

            def one(s=s) -> None:
                t = self.infer(s, env)
                if id(s) in want:
                    self.recorded[id(s)] = t
                self.solve(env)
            self.attempt_top(one)
        self.attempt_top(lambda: self.solve(env))
        if self.errors:
            first = self.errors[0]
            first.others = self.errors[1:]
            raise first

    def attempt_top(self, f) -> bool:
        """f を行い、間違いがあれば覚えて True を返す。その間に足した型の条件は捨て(後の間違いの元にしないため)、
        途中で止まった「した 中身」の行き先などは戻す"""
        before = {id(c) for c in self.pending}
        exits, mono = len(self.exits), self.mono_names
        try:
            f()
            return False
        except SuruError as e:
            del self.exits[exits:]
            self.mono_names = mono
            self.pending = [c for c in self.pending if id(c) in before]
            self.note_error(e)
            return True

    def note_error(self, e: SuruError) -> None:
        """見つけた間違いを覚える。同じ行の同じ間違いは1つにし、多すぎるときは MAX_ERRORS で打ち切る"""
        if any(x.line == e.line and x.message == e.message for x in self.errors):
            return
        self.errors.append(e)
        if len(self.errors) >= MAX_ERRORS:
            first = self.errors[0]
            first.others = self.errors[1:]
            raise first

    def check_unit(self, program: list, prims: dict | None = None, top: bool = False) -> TEnv:
        """1つのファイルの定義を推論して、その型の環境を返す。prims は標準ライブラリの組み込み。
        top(調べるファイルそのもの)なら、間違いのあった定義を飛ばして続ける"""
        local = TEnv(self.base)
        local.vars.update(prims or {})
        for s in program:
            if isinstance(s, Import):
                scope = self.check_module(s.module, s.line)
                for name in s.module.private:
                    local.hidden[s.module.name + MODULE_SEP + name] = s.module.name
                    if s.open:
                        local.hidden[name] = s.module.name
                for name, v in exported_vars(scope).items():
                    if not name.startswith("\0") and MODULE_SEP not in name and name not in s.module.private:
                        local.vars[s.module.name + MODULE_SEP + name] = v
                        if s.open:
                            local.vars[name] = v
        defs = [s for s in program if isinstance(s, Define)]
        for s in program:
            if isinstance(s, TraitDecl):
                methods = dict(s.sigs)
                methods.update({d.name: d.params for d in s.defaults})
                self.traits[s.name] = {"methods": methods, "defaults": {d.name for d in s.defaults}}
                for m in methods:
                    self.method_trait[m] = s.name
                for d in s.defaults:
                    defs.append(self._renamed(d, impl_key(s.name, "", d.name)))
        for s in program:
            if isinstance(s, TraitImpl):
                self.impls[(s.trait, s.type_name)] = {d.name for d in s.defs}
                for d in s.defs:
                    key = impl_key(s.trait, s.type_name, d.name)
                    if s.trait == SHOWABLE:
                        self.show_impls.add(key)
                    defs.append(self._renamed(d, key))
        for d in defs:
            if d.name.startswith("\0"):
                self.aliases.setdefault(d.name.split("\0")[-1], []).append(d.name)
        sigs = self.collect_sigs(program, defs)
        scope = self.infer_defs(defs, local, sigs, top)
        for name, v in scope.vars.items():
            if name.startswith("\0"):
                self.base.vars[name] = v
        return scope

    def check_module(self, module: Module, line: Any) -> TEnv:
        scope = self.checked.get(module.path)
        if scope is None:
            try:
                names = [b.name for b in LIB_PRIMITIVES.get(module.path, ())]
                prims = {n: PrimRef(n) for n in names} if names else None
                scope = self.checked[module.path] = self.check_unit(module.program, prims)
                for n, v in (prims or {}).items():
                    scope.vars.setdefault(n, v)
                self.solve(scope)
            except SuruError as e:
                raise module_error(e, module.name, module.path, line) from None
        return scope

    @staticmethod
    def _renamed(d: Define, name: str) -> Define:
        return Define(name, d.params, d.body, d.is_function, d.line)

    def inst(self, v: Any, line: Any = None, name: str = "") -> Any:
        """多相な型を写す。条件は呼んだ場所(line)のものとして確かめる"""
        if not isinstance(v, Scheme):
            return v
        start = len(self.pending)
        t = v.instantiate(self.pending)
        if line:
            for c in self.pending[start:]:
                c.line = line
                if c.kinds and name and "に渡した値: " not in c.message:
                    c.message = f"「{display_name(name)}」に渡した値: {c.message}"
        return t

    def infer_defs(self, defs: list, env: TEnv, sigs: dict | None = None, top: bool = False) -> TEnv:
        """定義の並びを推論し、それぞれの名前に多相な型を付けた新しい環境を返す。
        sigs は一番外の型の宣言(名前 → TypeSig)。top なら、間違いのあった定義(互いに呼び合う組)は
        どんな型にもなる名前にして続ける(使うところで同じ間違いを重ねて出さないため。#262)"""
        sigs = sigs or {}
        scope = TEnv(env)
        for comp in sccs(defs, self.aliases):
            if not top:
                self.infer_comp(comp, scope, sigs)
                continue
            if self.attempt_top(lambda comp=comp: self.infer_comp(comp, scope, sigs)):
                for d in comp:
                    a = TVar()
                    scope.vars[d.name] = Scheme([a], a, [])
        return scope

    def infer_comp(self, comp: list, scope: TEnv, sigs: dict) -> None:
        """互いに呼び合う定義の組を推論して、scope に多相な型を付ける"""
        mono = {d.name: TVar() for d in comp}
        saved_mono = self.mono_names
        self.mono_names = saved_mono | set(mono)
        inner = TEnv(scope)
        inner.vars.update(mono)
        # 宣言した型を先に付ける
        declared = {d.name: self.declared_type(sigs[d.name], d) for d in comp if d.name in sigs}
        for name, (t, _) in declared.items():
            if sigs[name].params is None:
                self.unify(mono[name], t)
        # 関数は先に引数の型を決めておく(互いに呼び合う中でも引数を調べられるように)
        heads = {d.name: self.function_head(d, inner, mono[d.name], declared.get(d.name, (None,))[0])
                 for d in comp if d.is_function}
        for name, (t, _) in declared.items():
            if name in heads:
                self.apply_sig(sigs[name], t, heads[name][1])
        for d in comp:
            self.line = d.line
            t = self.infer_define(d, inner, heads.get(d.name), sigs.get(d.name))
            self.unify_or(
                mono[d.name], t, d.line,
                (lambda sa, sb, d=d: f"「{display_name(d.name)}」は{sa}と宣言されていますが、{sb}になっています")
                if d.name in declared and not d.is_function else
                (lambda sa, sb, d=d: f"「{display_name(d.name)}」の型が合いません({sa} と {sb})"),
            )
        self.solve(inner)
        self.mono_names = saved_mono
        for name, (_, tvars) in declared.items():
            self.check_rigid(sigs[name], tvars)
        # 型変数が残っていなければ一般化するものはないので、環境の自由な型変数は数えない
        outer_free = scope.free_vars() if any(ftv(mono[d.name]) for d in comp) else set()
        taken: set = set()
        for d in comp:
            t = mono[d.name]
            quantified = ftv(t) - outer_free
            # 条件の中だけに出てくる型変数(手順の途中の結果など)も、使うたびに写す
            while True:
                mine = [c for c in self.pending if c.type_vars() & quantified]
                more = set().union(*(c.type_vars() for c in mine)) - outer_free - quantified
                if not more:
                    break
                quantified |= more
            taken |= {id(c) for c in mine}
            scope.vars[d.name] = Scheme(list(quantified), t, mine)
        self.pending = [c for c in self.pending if id(c) not in taken]

    # --- 型の条件 ---------------------------------------------------------

    def solve(self, env: TEnv) -> None:
        """型が決まった条件を確かめる"""
        progress = True
        while progress:
            progress = False
            for c in list(self.pending):
                r = prune(c.t)
                if isinstance(r, TVar) and not (c.op and isinstance(r, PureVar)):
                    continue
                if c not in self.pending:
                    continue
                self.pending.remove(c)
                if self.discharge(c, env):
                    progress = True
                else:
                    self.pending.append(c)
            for item in list(_pure_deferred):
                if self.coerce_pure(*item, env):
                    _pure_deferred.remove(item)
                    progress = True

    def add_constraint(self, c: Constraint, env: TEnv) -> None:
        self.pending.append(c)
        self.solve(env)

    def impl_type(self, trait: str, tname: str, method: str, env: TEnv) -> Any:
        """自分の型の性質の実装の型(まだ推論していなければ None)"""
        v = env.lookup(impl_key(trait, tname, method))
        return None if v is None else prune(self.inst(v))

    def coerce_pure(self, c: Any, t: TCon, env: TEnv) -> bool:
        """「結果にする」の値を自分の型 t にした: t の「結果にする」の実装があれば、その型で確かめる"""
        if UNIT not in self.impls.get((MONAD, t.name), ()):
            return True  # 実装がなければ、何もしない動作のまま連鎖の相手に渡る
        impl = self.impl_type(MONAD, t.name, UNIT, env)
        if impl is None:
            return False
        if isinstance(impl, TFun) and impl.params:
            self.unify_or(c, impl.params[0][1], self.line,
                          lambda sa, sb: f"「{UNIT}」({t.name}の実装)には{sb}が必要ですが、{sa}が渡されています")
            self.unify_or(t, impl.result, self.line, lambda sa, sb: f"「{UNIT}」の値の型が合いません({sa} と {sb})")
        return True

    def discharge(self, c: Constraint, env: TEnv) -> bool:
        if c.op:
            try:
                return getattr(self, "solve_" + c.op)(prune(c.t), c, env)
            except Mismatch:
                raise self.error_at(f"動作の結果の型が合いません({show(c.t)[0]})", c.line) from None
        r = prune(c.t)
        name = r.name if isinstance(r, TCon) else "関数"
        if not c.trait:
            if name not in c.kinds:
                raise self.error_at(f"{c.message}です({show(r)[0]}になっています)", c.line)
            return True
        methods = self.impls.get((c.trait, name))
        if methods is None:
            raise self.error_at(f"{show(r)[0]}は性質「{c.trait}」を持っていません(「{c.method}」が使えません)", c.line)
        if c.method in methods:
            key = impl_key(c.trait, name, c.method)
        elif c.method in self.traits[c.trait]["defaults"]:
            key = impl_key(c.trait, "", c.method)
        else:
            return True  # 実装の足りない性質は実行時にエラーになる
        v = env.lookup(key)
        if v is None:
            return False
        impl = prune(self.inst(v))
        if not isinstance(impl, TFun):
            return True
        params = dict(impl.params)
        for p, t in c.ftype.params:
            if p in params:
                self.unify_or(
                    t, params[p], c.line,
                    lambda sa, sb, p=p: f"「{c.method}」({show(r)[0]}の実装)の「{p}」には{sb}が必要ですが、{sa}が渡されています",
                )
        self.unify_or(
            c.ftype.result, impl.result, c.line,
            lambda sa, sb: f"「{c.method}」({show(r)[0]}の実装)の値の型が合いません({sb} と {sa})",
        )
        return True

    def trait_fun(self, name: str, line: Any) -> TFun:
        """性質の関数の型。「を」(なければ最初の引数)の型で実装を選ぶ"""
        trait = self.method_trait[name]
        sig = self.traits[trait]["methods"][name]
        t = TVar()
        dispatch = next((p for p, _ in sig if p == WO), sig[0][0] if sig else None)
        params = []
        for p, pat in sig:
            if p == dispatch:
                params.append((p, t if isinstance(pat, str) else lst(t)))
            else:
                params.append((p, TVar()))
        ftype = TFun(params, TVar())
        if sig:
            self.pending.append(Constraint(t, line, trait=trait, method=name, ftype=ftype))
        return ftype

    # --- 型の宣言 ---------------------------------------------------------

    def collect_sigs(self, program: list, defs: list) -> dict:
        names = {d.name: d for d in defs}
        sigs: dict = {}
        for s in program:
            if not isinstance(s, TypeSig):
                continue
            if s.name in sigs:
                raise self.error_at(f"「{s.name}」の型が2回宣言されています", s.line)
            if s.name in self.method_trait:
                raise self.error_at(f"「{s.name}」は性質の関数なので、型は性質の宣言で決まります", s.line)
            d = names.get(s.name)
            if d is None:
                raise self.error_at(f"「{s.name}」の型を宣言していますが、一番外にその定義がありません", s.line)
            if (s.params is not None) != d.is_function:
                what = "関数" if d.is_function else "値"
                raise self.error_at(f"「{s.name}」は{what}なので、型の宣言の書き方が違います", s.line)
            if s.params is not None:
                want = sorted(p for p, _ in d.params)
                got = sorted(p for p, _ in s.params)
                if want != got:
                    raise self.error_at(
                        f"「{s.name}」の型の宣言の助詞({'・'.join(got) or 'なし'})が定義の助詞({'・'.join(want) or 'なし'})と違います",
                        s.line)
            sigs[s.name] = s
        return sigs

    def declared_type(self, sig: TypeSig, d: Define) -> tuple:
        """宣言の型と、その中の型変数(甲・乙 … → TVar)"""
        tvars: dict = {}
        result = self.type_of(sig.result, tvars, sig.line)
        if sig.params is None:
            return result, tvars
        return TFun([(p, self.type_of(t, tvars, sig.line)) for p, t in sig.params], result), tvars

    def type_of(self, te: Any, tvars: dict, line: Any, own: tuple | None = None) -> Any:
        """型の書き方(TypeName など)から型を作る。own は (型名, その型の値の型): フィールドの型の中の、その型自身"""
        if isinstance(te, TypeVarName):
            return tvars.setdefault(te.name, TVar())
        if isinstance(te, TypeFun):
            return TFun([(p, self.type_of(t, tvars, line, own)) for p, t in te.params],
                        self.type_of(te.result, tvars, line, own), real=True)
        if own is not None and te.name == own[0] and not te.args:
            return own[1]  # 「左 は 木」: 同じ型の引数の、その型自身
        args = [self.type_of(a, tvars, line, own) for a in te.args]
        if te.name == TUPLE_TYPE:
            return TCon(TUPLE_TYPE, tuple(args))
        if te.name in NUM_ALIASES:
            return NUM
        if te.name in BASIC:
            return TCon(te.name)
        if te.name in MONADS:
            return TCon(te.name, (args[0],))
        if te.name == CSHAPE:
            return TCon(CSHAPE, (args[0],))
        if te.name not in self.shapes.keys:
            return TVar()  # 「関数」: どんな関数でもよい
        inst = self.fresh_type(te.name)
        keys = [k for k in self.shapes.keys[te.name] if k not in self.shapes.recursive]
        if len(args) > len(keys):
            if te.name in self.shapes.declared_vars:
                raise self.error_at(f"「{te.name}」がとる型の引数は{len(keys)}個です"
                               f"(フィールドの型に書いた{'・'.join(self.shapes.declared_vars[te.name]) or '甲・乙 …'})", line)
            raise self.error_at(f"「{te.name}」がとる型の引数は{len(keys)}個です(フィールド: {'・'.join(f for _, f in keys)})", line)
        for k, a in zip(keys, args):
            self.unify_or(self.field_type(inst, k), a, line,
                          lambda sa, sb, k=k: f"「{te.name}」の「{k[1].lstrip(TVAR_KEY)}」は{sa}なので、{sb}にはできません")
        return inst

    def apply_sig(self, sig: TypeSig, declared: TFun, head: TFun) -> None:
        """関数の宣言の型を、定義の引数(助詞ごと)と値に付ける"""
        params = dict(head.params)
        for p, t in declared.params:
            self.unify_or(params[p], t, sig.line,
                          lambda sa, sb, p=p: f"「{sig.name}」の「{p}」は{sb}と宣言されていますが、定義では{sa}です")
        self.unify_or(head.result, declared.result, sig.line,
                      lambda sa, sb: f"「{sig.name}」の値は{sb}と宣言されていますが、定義では{sa}です")

    def check_rigid(self, sig: TypeSig, tvars: dict) -> None:
        """甲・乙 … と宣言したところが、どんな型でもよいままか(決まった型や、互いに同じ型になっていないか)"""
        seen: dict = {}
        for name, v in tvars.items():
            r = prune(v)
            if not isinstance(r, TVar) or isinstance(r, PureVar):
                raise self.error_at(f"「{sig.name}」の型の宣言の「{name}」は、定義では{show(r)[0]}に決まります"
                               "(どんな型でもよいときだけ甲・乙 … を使います)", sig.line)
            if r in seen:
                raise self.error_at(f"「{sig.name}」の型の宣言の「{seen[r]}」と「{name}」は、定義では同じ型になります", sig.line)
            seen[r] = name

    def function_head(self, d: Define, env: TEnv, mono: Any = None, declared: Any = None) -> tuple:
        local = TEnv(env)
        want = dict(declared.params) if isinstance(declared, TFun) else {}
        params = [(p, self.bind_param(pat, local, want.get(p))) for p, pat in d.params]
        t = TFun(params, TVar(), real=True)
        if mono is not None:
            self.unify(mono, t)
        return local, t

    def infer_define(self, d: Define, env: TEnv, head: tuple | None = None, sig: Any = None) -> Any:
        if not d.is_function:
            return self.infer(d.body, env)
        local, t = head or self.function_head(d, env)
        params = t.params
        self.exits.append(("関数", t.result))
        try:
            result = self.infer(d.body, local)
        finally:
            self.exits.pop()
        if sig is not None:
            self.unify_or(t.result, result, d.line,
                          lambda sa, sb: f"「{display_name(d.name)}」の値は{sa}と宣言されていますが、{sb}になっています")
        self.unify_or(t.result, result, d.line,
                      lambda sa, sb: f"「{display_name(d.name)}」の値の型が合いません({sa} と {sb})")
        if d.name in self.show_impls:
            self.expect(result, STR, d.line, f"「{TO_STRING}」の値")
        if is_predicate(d.name):
            self.expect(result, BOOL, d.line, f"述語「{d.name}」の値")
        return TFun(params, result, real=True)

    def bind_param(self, pat: Any, env: TEnv, declared: Any = None) -> Any:
        """関数の引数(「a」か「a と b」)に型を付ける。
        「a と b」の型が「文字列 と JSON」と宣言されていれば、a・b に別々の型を付ける"""
        if isinstance(pat, str):
            t = TVar()
            env.vars[pat] = t
            return t
        declared = prune(declared)
        if isinstance(declared, TCon) and declared.name == TUPLE_TYPE and len(declared.args) == len(pat):
            items = [TVar() for _ in pat]
            for name, t in zip(pat, items):
                env.vars[name] = t
            return TCon(TUPLE_TYPE, tuple(items))
        elem = TVar()
        for name in pat:
            env.vars[name] = elem
        return lst(elem)

    # --- 式 ---------------------------------------------------------------

    def infer(self, node: Any, env: TEnv) -> Any:
        line = _line(node)
        if line:
            self.line = line
        method = visit_method(type(self), "infer_", node)
        if method is None:
            return TVar()  # 調べない式
        return method(self, node, env)

    def infer_Num(self, node: Num, env: TEnv) -> Any:
        if isinstance(node.value, bool):
            return BOOL
        if node.value == ():
            return lst(TVar())
        return NUM

    def infer_Str(self, node: Str, env: TEnv) -> Any:
        return STR

    def infer_Var(self, node: Var, env: TEnv) -> Any:
        v = env.lookup(node.name)
        if isinstance(v, PrimRef):
            return PRIM_FUNS[v.name]()
        if v is not None:
            return self.inst(v, node.line)
        info = self.ctx.ctors.get(node.name)
        if info is not None and not info[1]:
            return self.ctor_type(node.name)  # 中身のない形(「赤」)
        raise self.unknown_name(node.name, env, node.line)

    def infer_ListLit(self, node: ListLit, env: TEnv) -> Any:
        return self.list_type([(self.infer(item, env), first_line(item)) for item in node.items])

    def list_type(self, items: list) -> Any:
        """要素の型 [(型, 行)] のリストの型"""
        elem = TVar()
        for t, line in items:
            self.unify_or(
                elem, t, line,
                lambda sa, sb: f"リストの要素の型がそろっていません({sa} と {sb})。"
                "違う型の値をまとめるときは、組か選択肢のある型を使ってください"
                "(関数の引数なら、型の宣言で「文字列 と 数 を …」のように要素ごとの型を書けます)",
            )
        return lst(elem)

    def match_list(self, t: Any, items: list) -> None:
        """引数に書いた「a と b」(要素の型 [(型, 行)])を、関数の引数の型 t に合わせる"""
        r = prune(t)
        if isinstance(r, TCon) and r.name == TUPLE_TYPE and len(r.args) == len(items):
            for k, (want, (got, line)) in enumerate(zip(r.args, items)):
                self.unify_or(want, got, line,
                              lambda sa, sb, k=k: f"「と」でつないだ{k + 1}番目の値は{sa}のはずですが、{sb}です")
            return
        self.unify_or(t, self.list_type(items), items[0][1] if items else self.line,
                      lambda sa, sb: f"「と」でつないだ値の型が合いません({sa} と {sb})")

    def tuple_param(self, name: str, part: str, env: TEnv) -> bool:
        """関数 name の引数 part の型が「文字列 と 数」(要素ごとに型の決まったリスト)と宣言されているか"""
        v = env.lookup(name)
        t = prune(v.t if isinstance(v, Scheme) else v)
        if not isinstance(t, TFun):
            return False
        want = prune(dict(t.params).get(part))
        return isinstance(want, TCon) and want.name == TUPLE_TYPE

    def infer_Prop(self, node: Prop, env: TEnv) -> Any:
        t = self.infer(node.target, env)
        if node.name == "長さ":
            self.need_kind(t, ("文字列", "リスト"), node.line, "「の 長さ」の前は文字列かリスト")
            return NUM
        elem = TVar()
        self.expect(t, lst(elem), node.line, f"「の {node.name}」の前")
        return lst(elem) if node.name == "残り" else elem

    def infer_Each(self, node: Each, env: TEnv) -> Any:
        t = self.infer(node.target, env)
        self.expect(t, lst(TVar()), node.line, "「の それぞれ」の前")
        return t

    def infer_Neg(self, node: Neg, env: TEnv) -> Any:
        self.expect(self.infer(node.operand, env), NUM, self.line, "「-」の後")
        return NUM

    def infer_Not(self, node: Not, env: TEnv) -> Any:
        self.expect(self.infer(node.operand, env), BOOL, node.line, "「でない」の前")
        return BOOL

    def infer_BinOp(self, node: BinOp, env: TEnv) -> Any:
        a = self.infer(node.left, env)
        b = self.infer(node.right, env)
        op = node.op
        for x in (a, b):
            if _is_action(x):
                raise self.error_at(
                    f"「{op}」の{'左' if x is a else '右'}が動作({show(x)[0]})です。動作の結果で計算するときは"
                    "「…してから」か「… の 結果 を …」を使ってください", node.line)
        hint = decimal_op_hint(op, a, b)
        if hint:
            raise self.error_at(hint, node.line)
        if op in (KW_KATSU, KW_MATAHA):
            self.expect(a, BOOL, node.line, f"「{op}」の左")
            self.expect(b, BOOL, node.line, f"「{op}」の右")
            return BOOL
        if op in ("==", "!="):
            self.unify_or(a, b, node.line, lambda sa, sb: f"{sa} と {sb} は比べられません(同じ型どうしで比べてください)")
            return BOOL
        if op in ("<", ">", "<=", ">="):
            self.unify_or(a, b, node.line, lambda sa, sb: f"「{op}」の両側の型が違います({sa} と {sb})。同じ型どうしで比べてください")
            self.need_kind(a, ("数", "文字列"), node.line, f"「{op}」で比べられるのは数・文字列")
            return BOOL
        if op == "+":
            self.unify_or(
                a, b, node.line,
                lambda sa, sb: f"「+」の両側の型が違います({sa} と {sb})。"
                "数を文字列につなぐときは「x を 文字列化する」を使ってください",
            )
            self.need_kind(a, ("数", "文字列", "リスト"), node.line, "「+」で足せるのは数・文字列・リスト")
            return a
        self.expect(a, NUM, node.line, f"「{op}」の左")
        self.expect(b, NUM, node.line, f"「{op}」の右")
        return NUM

    def need_kind(self, t: Any, kinds: tuple, line: Any, message: str) -> None:
        """t が kinds のどれかの型であること(t がまだ決まっていなければ、決まったときに確かめる)"""
        c = Constraint(t, line, kinds, message)
        if isinstance(prune(t), TVar):
            self.pending.append(c)
        else:
            self.discharge(c, TEnv())

    def infer_If(self, node: If, env: TEnv) -> Any:
        line = first_line(node) or self.line
        self.expect(self.infer(node.cond, env), BOOL, line, "「もし」の条件")
        a = self.infer(node.then, env)
        b = self.infer(node.otherwise, env)
        self.unify_or(a, b, first_line(node.otherwise) or line, lambda sa, sb: f"「ならば」と「そうでなければ」の値の型が違います({sa} と {sb})")
        return a

    def infer_Block(self, node: Block, env: TEnv) -> Any:
        defs = [s for s in node.statements if isinstance(s, Define)]
        local = self.infer_defs(defs, env)
        result: Any = TVar()
        for s in node.statements:
            if not isinstance(s, Define):
                result = self.infer(s, local)
        return result

    def infer_Lambda(self, node: Lambda, env: TEnv) -> Any:
        local = TEnv(env)
        # 「a と b を 受け取って」の a・b は別々の型でよい(#150)
        params = [(p, self.bind_param(pat, local, None if isinstance(pat, str) else TCon(TUPLE_TYPE, tuple(TVar() for _ in pat))))
                  for p, pat in node.params]
        result = TVar()
        self.exits.append(("関数", result))
        try:
            self.unify_or(result, self.infer(node.body, local), node.line,
                          lambda sa, sb: f"無名関数の値の型が合いません({sa} と {sb})")
        finally:
            self.exits.pop()
        return TFun(params, result, real=True)

    def unwrap_type(self, value: Any, target: Any, call: Any, line: Any, name: str = "") -> Any:
        """「した 中身」: value(成否・有無)の中の値の型。失敗は target(返す先の型)として返す。
        「xs の それぞれ を f した 中身」なら value は成否(有無)のリストで、中の値のリストになる"""
        if isinstance(call, Call) and any(isinstance(a, Each) for a in call.args.values()):
            elem = TVar()
            self.expect(value, lst(elem), line, "「それぞれ … した 中身」の前")
            return lst(self.unwrap_type(elem, target, None, line, name=call_name(call)))
        name = name or call_name(call)
        kind = next((t.name for t in (prune(value), prune(target)) if isinstance(t, TCon) and t.name in UNWRAP_TYPES),
                    UNWRAP_TYPES[0])
        inner = TVar()
        rest = (TVar(),) if kind == UNWRAP_TYPES[0] else ()
        self.unify_or(value, TCon(kind, (inner,) + rest), line,
                      lambda sa, sb: f"「{name}した 中身」: {sa}は成否でも有無でもありません")
        self.unify_or(target, TCon(kind, (TVar(),) + rest), line,
                      lambda sa, sb: f"「{name}した 中身」の失敗を返す先の値は{sa}です({sb}を返す関数か手順の中で使ってください)")
        return inner

    def infer_Run_unwrap(self, node: Run, env: TEnv) -> Any:
        """関数の本体の中の「した 中身」(手順の文の中のものは do_type で扱う)"""
        top = self.exits[-1] if self.exits else ("なし",)
        if top[0] == "手順":
            raise self.error_at("「した 中身」は手順の文の中では条件分岐の枝の中に書けません(そこを「手順（…）」で囲みます)", node.line)
        if top[0] != "関数":
            raise self.error_at("「した 中身」の失敗を返す先がありません(成否か有無を返す関数か手順の中で使ってください)", node.line)
        return self.unwrap_type(self.infer(node.call, env), top[1], node.call, node.line)

    # --- 呼び出し ---------------------------------------------------------

    def infer_Call(self, node: Call, env: TEnv) -> Any:
        args: dict = {}
        each = False
        lifted: list = []  # 「の 結果」の引数: (値の型, 結果の型, 行)
        listed: list = []  # 「a と b」の引数: (引数の型, [(要素の型, 行)])
        for p, a in node.args.items():
            if isinstance(a, Each):
                t = self.infer(a.target, env)
                elem = TVar()
                self.expect(t, lst(elem), a.line, "「の それぞれ」の前")
                args[p] = elem
                each = True
            elif isinstance(a, Field) and a.name == RESULT and not self._has_field(RESULT):
                # 「入力 の 結果 を …」: 動作(や連鎖可能な型)の結果に関数を適用する
                m = self.infer(a.target, env)
                elem = TVar()
                self.monad_elem(m, elem, env)
                args[p] = elem
                lifted.append((m, elem, a.line or node.line))
            elif isinstance(a, ListLit) and self.tuple_param(node.name, p, env):
                # 「「a」 と 3 を 一項目にする」: 引数の型が「文字列 と 数」と宣言されていれば要素ごとに合わせる
                items = [(self.infer(item, env), first_line(item)) for item in a.items]
                args[p] = TVar()
                listed.append((args[p], items))
            else:
                args[p] = self.infer(a, env)
        result = self.call_type(node.name, args, node.line, env)
        for t, items in listed:
            self.match_list(t, items)
        if each:
            result = lst(result)
        # 最後の「の 結果」は写像、その前のものは前から順に連鎖する
        for idx in reversed(range(len(lifted))):
            m, elem, ln = lifted[idx]
            if idx == len(lifted) - 1:
                out = TVar()
                self.add_constraint(Constraint(m, ln, message=f"{{t}}は性質「{MAPPABLE}」を持っていません(「の 結果」が使えません)",
                                     op="map", extra=(elem, result, out)), env)
                result = out
            else:
                result = self.bind(m, elem, result, ln, f"{{t}}は性質「{MONAD}」を持っていません(「の 結果」が使えません)", env)
        return result

    def call_type(self, name: str, args: dict, line: Any, env: TEnv) -> Any:
        v = env.lookup(name)
        if isinstance(v, PrimRef):
            self.env = env
            return PRIM_CALLS[v.name](self, args, line)
        if v is not None:
            t = prune(self.inst(v, line, name))
            if isinstance(t, TFun):
                if not isinstance(v, Scheme) and name not in self.mono_names:
                    t.strict = True  # 受け取った関数を助詞を付けて呼ぶ
                return self.call_fun(name, t, args, line)
            return TVar()
        if name in self.method_trait:
            result = self.call_fun(name, self.trait_fun(name, line), args, line)
            self.solve(env)
            return result
        typer = BUILTIN_CALLS.get(name)
        if typer is not None:
            self.env = env
            return typer(self, args, line)
        raise self.unknown_name(name, env, line)

    def unknown_name(self, name: str, env: TEnv, line: Any) -> SuruError:
        """どこにも定義のない名前のエラー(打ち間違いを動かす前に知らせる #149)"""
        ctor = self.ctor_hint(name)
        m = env.hidden_in(name)
        if m is not None:
            raise self.error_at(f"「{name}」は定義されていません(「{m}」で非公開とされています){'。' + ctor if ctor else ''}", line)
        if ctor:
            raise self.error_at(f"「{name}」は定義されていません({ctor})", line)
        self.check_hidden(name, env, line)
        e = self.error_at(f"「{display_name(name)}」は定義されていません{unknown_hint(name, env, self)}", line)
        e.fixes = unknown_fixes(name, env, self)
        return e

    def ctor_hint(self, name: str) -> str:
        """形の名前に「にする」を付けて関数として使ったときの案内(#155)"""
        base = name.removesuffix("にする")
        if base != name and any(c == base or short_type_name(c) == base for c in self.ctx.ctors):
            return f"「{base}」は形の名前で、関数ではありません。関数として渡すときは「（x を 受け取って x の {base} を 返すこと）」と書きます"
        return ""

    def check_hidden(self, name: str, env: TEnv, line: Any) -> None:
        """読み込んだファイルの非公開の名前を使っていれば「定義されていません」にする
        (分からない名前はふつう実行時にエラーになるが、非公開の名前は動かす前に知らせる #118)"""
        m = env.hidden_in(name)
        if m is not None:
            raise self.error_at(f"「{name}」は定義されていません(「{m}」で非公開とされています)", line)

    def call_fun(self, name: str, t: TFun, args: dict, line: Any) -> Any:
        params = dict(t.params)
        for p in args:
            if p not in params:
                raise self.error_at(f"「{name}」は「{p}」の引数を受け取りません", line)
        for p, pt in t.params:
            if p not in args:
                raise self.error_at(f"「{name}」には「{p}」の引数が必要です", line)
            self.check_arg(args[p], pt, line, name, p)
        return t.result

    def check_arg(self, actual: Any, expected: Any, line: Any, name: str, part: str) -> None:
        self.unify_or(
            actual, expected, line,
            lambda sa, sb: f"「{name}」の「{part}」には{sb}が必要ですが、{sa}が渡されています",
        )

    def fun_value(self, name: str, env: TEnv, line: Any) -> Any:
        """「三倍すること」の型"""
        v = env.lookup(name)
        if isinstance(v, PrimRef):
            return PRIM_FUNS[v.name]()
        if v is not None:
            return self.inst(v, line, name)
        if name in self.method_trait:
            return self.trait_fun(name, line)
        sig = BUILTIN_FUNS.get(name)
        if sig is not None:
            return sig()
        raise self.unknown_name(name, env, line)

    def infer_Ref(self, node: Ref, env: TEnv) -> Any:
        t = prune(self.fun_value(node.name, env, node.line))
        if not node.args:
            return t
        given = {p: self.infer(a, env) for p, a in node.args.items()}
        if not isinstance(t, TFun):
            return TVar()
        params = dict(t.params)
        for p, at in given.items():
            if p not in params:
                raise self.error_at(f"「{node.name}」は「{p}」の引数を受け取りません", node.line)
            self.check_arg(at, params[p], node.line, node.name, p)
        return TFun([(p, x) for p, x in t.params if p not in given], t.result, t.real)

    def apply(self, fn: Any, values: list, line: Any, what: str) -> Any:
        """関数の値に値を順に渡したときの型(足りなければ部分適用)"""
        t = prune(fn)
        if isinstance(t, TVar):
            r = TVar()
            self.unify(t, TFun([(WO, v) for v in values], r))
            return r
        if not isinstance(t, TFun):
            raise self.error_at(f"{what}には関数が必要ですが、{show(t)[0]}になっています", line)
        if len(values) > len(t.params):
            raise self.error_at(f"{what}の関数{show(t)[0]}に渡す値が多すぎます", line)
        for (p, pt), v in zip(t.params, values):
            self.unify_or(v, pt, line, lambda sa, sb: f"{what}の関数は{sb}を受け取りますが、{sa}が渡されます")
        rest = t.params[len(values):]
        return TFun(rest, t.result, t.real) if rest else t.result

    # --- 組 ---------------------------------------------------------------

    def fresh_type(self, tname: str) -> TCon:
        t = TCon(tname, tuple(TVar() for _ in self.shapes.params(tname)))
        self.instances.append(t)
        return t

    def ctor_type(self, ctor: str) -> TCon:
        return self.fresh_type(self.ctx.ctors[ctor][0])

    def field_type(self, t: Any, key: tuple, seen: frozenset = frozenset()) -> Any:
        """自分の型 t(TCon)の値のフィールド key の型"""
        sh = self.shapes
        ps = sh.params(key[0])
        if key in ps:
            return t.args[ps.index(key)]
        if key in sh.declared:
            tvars = {v: t.args[i] for i, v in enumerate(sh.declared_vars[key[0]])}
            return self.type_of(sh.declared[key], tvars, self.line, (key[0], t))
        tmpl = sh.recursive[key]
        mapping: dict = {}
        for v in ftv(tmpl):
            other = next((k for k, ph in sh.ph.items() if ph is v), None)
            if other is not None and other[0] == key[0] and other not in seen:
                mapping[v] = self.field_type(t, other, seen | {key})
            else:
                mapping[v] = TVar()
        return _fill(tmpl, mapping, t)

    def ctor_field(self, t: Any, ctor: str, f: str) -> Any:
        return self.field_type(prune(t), (self.ctx.ctors[ctor][0], f))

    def _has_field(self, name: str) -> bool:
        return any(name in fs for _, fs in self.ctx.ctors.values())

    def field_of(self, t: Any, name: str, line: Any) -> Any:
        """t の型の値の「name」フィールドの型"""
        r = prune(t)
        types = {tn for tn, fs in self.ctx.ctors.values() if name in fs}
        if isinstance(r, TCon):
            if r.name not in types or not self.shapes.is_user(r):
                if name == RESULT and (r.name in MONADS or (MONAD, r.name) in self.impls):
                    raise self.error_at("「の 結果」は「入力 の 結果 を 数値にする」のように呼び出しの引数に書いてください", line)
                raise self.error_at(f"{show(r)[0]}には「{name}」というフィールドがありません", line)
            return self.field_type(r, (r.name, name))
        if isinstance(r, PureVar) and name == RESULT:
            raise self.error_at("「の 結果」は「入力 の 結果 を 数値にする」のように呼び出しの引数に書いてください", line)
        if len(types) == 1:
            self.expect(t, self.fresh_type(types.pop()), line, f"「の {name}」の前")
            return self.field_of(t, name, line)
        return TVar()

    def infer_Construct(self, node: Construct, env: TEnv) -> Any:
        fields = self.ctx.ctors[node.ctor][1]
        items = [self.infer(i, env) for i in node.items]
        if len(items) == 1 and len(fields) >= 2:
            # 「（3 と 4） の 点」: リストを1つ渡す
            elem = TVar()
            self.expect(items[0], lst(elem), node.line, f"「{node.ctor}」に渡す値")
            items = [elem] * len(fields)
        if len(items) != len(fields):
            raise self.error_at(f"「{node.ctor}」には{len(fields)}個の値が必要です(渡されたのは{len(items)}個)", node.line)
        result = self.ctor_type(node.ctor)
        for f, t in zip(fields, items):
            self.unify_or(
                t, self.ctor_field(result, node.ctor, f), node.line,
                lambda sa, sb, f=f: f"「{node.ctor}」の「{f}」は{sb}ですが、{sa}が渡されています",
            )
        return result

    def infer_NamedConstruct(self, node: NamedConstruct, env: TEnv) -> Any:
        result = self.ctor_type(node.ctor)
        for f, e in node.fields:
            if f not in self.ctx.ctors[node.ctor][1]:
                raise self.error_at(f"「{node.ctor}」には「{f}」というフィールドがありません", node.line)
            self.unify_or(
                self.infer(e, env), self.ctor_field(result, node.ctor, f), node.line,
                lambda sa, sb, f=f: f"「{node.ctor}」の「{f}」は{sb}ですが、{sa}が渡されています",
            )
        return result

    def infer_Update(self, node: Update, env: TEnv) -> Any:
        t = self.infer(node.target, env)
        for f, e in node.fields:
            ft = self.field_of(t, f, node.line)
            self.unify_or(
                self.infer(e, env), ft, node.line,
                lambda sa, sb, f=f: f"「{f}」は{sb}ですが、{sa}が渡されています",
            )
        return t

    def infer_Field(self, node: Field, env: TEnv) -> Any:
        t = self.infer(node.target, env)
        return self.field_of(t, node.name, node.line)

    # --- 場合分け ---------------------------------------------------------

    def infer_Match(self, node: Match, env: TEnv) -> Any:
        if isinstance(node.subject, ListLit):
            parts = [self.infer(i, env) for i in node.subject.items]
            subject: Any = None
        else:
            parts = None
            subject = self.infer(node.subject, env)
        result = TVar()
        for pat, guard, body in node.cases:
            local = TEnv(env)
            if parts is not None and isinstance(pat, PSeq) and len(pat.items) == len(parts):
                for p, t in zip(pat.items, parts):
                    self.bind_pattern(p, t, local, node.line)
            else:
                if subject is None:
                    subject = self.infer(node.subject, env)
                self.bind_pattern(pat, subject, local, node.line)
            if guard is not None:
                self.expect(self.infer(guard, local), BOOL, node.line, "「かつ」の条件")
            self.unify_or(
                self.infer(body, local), result, _line(body, node.line),
                lambda sa, sb: f"場合ごとの値の型がそろっていません({sb} と {sa})",
            )
        if node.default is not None:
            self.unify_or(
                self.infer(node.default, env), result, node.line,
                lambda sa, sb: f"「そうでなければ」の値の型がほかの場合と違います({sb} と {sa})",
            )
        return result

    def bind_pattern(self, pat: Any, t: Any, env: TEnv, line: Any) -> None:
        def mismatch(sa: str, sb: str) -> str:
            return f"パターンの型が合いません({sa} の値を {sb} のパターンで調べています)"

        if isinstance(pat, PBind):
            env.vars[pat.name] = t
        elif isinstance(pat, PValue):
            self.unify_or(t, self.infer(pat.expr, env), line, mismatch)
        elif isinstance(pat, PCtor):
            ct = self.ctor_type(pat.ctor)
            self.unify_or(t, ct, pat.line, mismatch)
            for f, p in zip(self.ctx.ctors[pat.ctor][1], pat.items):
                self.bind_pattern(p, self.ctor_field(ct, pat.ctor, f), env, pat.line)
        elif isinstance(pat, PNamed):
            if pat.ctor is not None:
                ct = self.ctor_type(pat.ctor)
                self.unify_or(t, ct, pat.line, mismatch)
                for f, p in pat.fields:
                    self.bind_pattern(p, self.ctor_field(ct, pat.ctor, f), env, pat.line)
            elif all(f in ("先頭", "残り") for f, _ in pat.fields) and not prune_is_record(t):
                elem = TVar()
                self.unify_or(t, lst(elem), pat.line, mismatch)
                for f, p in pat.fields:
                    self.bind_pattern(p, elem if f == "先頭" else lst(elem), env, pat.line)
            else:
                for f, p in pat.fields:
                    self.bind_pattern(p, self.field_of(t, f, pat.line), env, pat.line)
        elif isinstance(pat, PSeq):
            elem = TVar()
            self.unify_or(t, lst(elem), line, mismatch)
            for p in pat.items:
                self.bind_pattern(p, elem, env, line)

    # --- 動作 -------------------------------------------------------------

    def monad_elem(self, m: Any, elem: Any, env: TEnv | None = None) -> None:
        """m の型が分かっていれば、その結果の型を elem とそろえる(続きを推論する前に)"""
        r = prune(m)
        if isinstance(r, PureVar):
            self.unify(elem, r.c)
        elif isinstance(r, TCon) and r.name in MONADS:
            self.unify(elem, r.args[0])
        elif isinstance(r, TCon) and env is not None:
            # 自分の型: 「連鎖する」(なければ「写像する」)の実装で、関数に渡す値の型を見る
            for trait, method in ((MONAD, BIND), (MAPPABLE, MAP)):
                if method not in self.impls.get((trait, r.name), ()):
                    continue
                impl = self.impl_type(trait, r.name, method, env)
                if isinstance(impl, TFun):
                    params = dict(impl.params)
                    f = prune(params.get("で"))
                    if WO in params and isinstance(f, TFun) and f.params:
                        try:
                            self.unify(params[WO], r)
                            self.unify(f.params[0][1], elem)
                        except Mismatch:
                            pass  # 連鎖するところでエラーにする
                return

    def bind(self, m: Any, elem: Any, k: Any, line: Any, message: str, env: TEnv) -> Any:
        """m を行い、結果(elem)を続き(値 k)に渡したものの型"""
        out = TVar()
        self.add_constraint(Constraint(m, line, message=message, op="bind", extra=(elem, k, out)), env)
        return out

    def not_monad(self, m: Any, c: Constraint) -> SuruError:
        return self.error_at(c.message.format(t=show(m)[0]), c.line)

    def solve_bind(self, m: Any, c: Constraint, env: TEnv) -> bool:
        elem, k, out = c.extra
        if isinstance(m, PureVar):  # 何もしない動作: 続きの値がそのまま全体の値
            self.unify(elem, m.c)
            self.unify(out, k)
            return True
        if not isinstance(m, TCon) or m.name in BASIC:
            raise self.not_monad(m, c)
        if m.name == "動作":
            self.unify(elem, m.args[0])
            b = TVar()
            self.unify(out, act(b))
            self.pending.append(Constraint(k, c.line, op="flatten", extra=(b,)))
            return True
        if m.name == "リスト":
            self.unify(elem, m.args[0])
            b = TVar()
            self.unify_or(k, lst(b), c.line,
                          lambda sa, sb: f"リストを連鎖するときは、続きもリストを返す必要があります({sa}が返ります)")
            self.unify(out, lst(b))
            return True
        if (MONAD, m.name) not in self.impls:
            raise self.not_monad(m, c)
        impl = self.impl_type(MONAD, m.name, BIND, env)
        if impl is None:
            return False
        self.use_impl(impl, m, elem, k, out, BIND, c.line)
        return True

    def use_impl(self, impl: Any, m: Any, elem: Any, k: Any, out: Any, method: str, line: Any) -> None:
        """自分の型の「連鎖する」「写像する」の実装の型で、m を f(elem を受け取って k を返す)で使う"""
        if not isinstance(impl, TFun):
            return
        params = dict(impl.params)
        tname = prune(m).name
        if WO in params:
            self.unify_or(m, params[WO], line,
                          lambda sa, sb: f"「{method}」({tname}の実装)の「を」には{sb}が必要ですが、{sa}が渡されています")
        if "で" in params:
            self.unify_or(TFun([(WO, elem)], k), params["で"], line,
                          lambda sa, sb: f"「{method}」({tname}の実装)の「で」には{sb}が必要ですが、{sa}が渡されています")
        self.unify_or(out, impl.result, line, lambda sa, sb: f"「{method}」({tname}の実装)の値の型が合いません({sa} と {sb})")

    def solve_item(self, t: Any, c: Constraint, env: TEnv) -> bool:
        """文字列かリストの要素: 文字列なら文字列(1文字)、リストなら要素の型"""
        (item,) = c.extra
        if isinstance(t, TCon) and t.name == "文字列":
            self.unify_or(item, STR, c.line, lambda sa, sb: f"{c.message}の要素には{sb}が必要ですが、{sa}になっています")
        elif isinstance(t, TCon) and t.name == "リスト":
            self.unify_or(item, t.args[0], c.line, lambda sa, sb: f"{c.message}の要素には{sb}が必要ですが、{sa}になっています")
        else:
            raise self.error_at(f"{c.message}の「{c.method}」は文字列かリストです({show(t)[0]}になっています)", c.line)
        return True

    def solve_flatten(self, k: Any, c: Constraint, env: TEnv) -> bool:
        """動作の続きが返した値: 動作ならそれも行い、その結果が全体の結果になる"""
        (b,) = c.extra
        if isinstance(k, PureVar):
            self.unify(b, k.c)
        elif isinstance(k, TCon) and k.name == "動作":
            self.unify(b, k.args[0])
        else:
            self.unify(b, k)
        return True

    def solve_map(self, m: Any, c: Constraint, env: TEnv) -> bool:
        elem, r, out = c.extra
        if isinstance(m, PureVar):
            self.unify(elem, m.c)
            self.unify(out, PureVar(r))
            return True
        if isinstance(m, TCon) and m.name in MONADS:
            self.unify(elem, m.args[0])
            self.unify(out, TCon(m.name, (r,)))
            return True
        if isinstance(m, TCon) and (MAPPABLE, m.name) in self.impls:
            impl = self.impl_type(MAPPABLE, m.name, MAP, env)
            if impl is None:
                return False
            self.use_impl(impl, m, elem, r, out, MAP, c.line)
            return True
        if isinstance(m, TCon) and (MONAD, m.name) in self.impls:
            self.pending.append(Constraint(m, c.line, message=c.message, op="bind", extra=(elem, PureVar(r), out)))
            return True
        raise self.not_monad(m, c)

    def solve_wrap(self, v: Any, c: Constraint, env: TEnv) -> bool:
        """手順の最後の値: 動作でなければ、何もしない動作にする"""
        (out,) = c.extra
        if isinstance(v, PureVar) or (isinstance(v, TCon) and (v.name in MONADS or (MONAD, v.name) in self.impls)):
            self.unify(out, v)
        else:
            self.unify(out, PureVar(v))
        return True

    def infer_Run(self, node: Run, env: TEnv) -> Any:
        t = env.lookup(run_key(node))
        if t is None and node.unwrap:
            return self.infer_Run_unwrap(node, env)
        if t is None:
            raise self.error_at(
                "「した 結果」は手順の文の中で使ってください(関数の本体や条件分岐の枝の中では、そこを「手順（…）」で囲みます)",
                node.line,
            )
        return t

    def infer_Chain(self, node: Chain, env: TEnv) -> Any:
        m = self.infer(node.call, env)
        elem = TVar()
        self.monad_elem(m, elem, env)
        local = TEnv(env)
        local.vars[HOLE] = elem
        self.exits.append(("なし",))
        try:
            k = self.infer(node.cont, local)
        finally:
            self.exits.pop()
        return self.bind(m, elem, k, node.line,
                         "「してから」の前の値({t})は動作ではありません(純粋な値なら「して」を使います)", env)

    def infer_Do(self, node: Do, env: TEnv) -> Any:
        target, used = TVar(), []
        self.exits.append(("手順", target, used))
        try:
            t = self.infer_do(node.statements, 0, TEnv(env), node.line)
        finally:
            self.exits.pop()
        if used:
            self.unify_or(t, act(target), node.line,
                          lambda sa, sb: f"「した 中身」を使う手順の値は{sb}になりますが、{sa}になっています")
        if getattr(node, "io", False):
            self.unify_or(t, act(TVar()), node.line,
                          lambda sa, sb: f"「入出力手順」の値は動作でなければなりませんが、{sa}になっています"
                          "(動作でない連鎖には「手順」を使ってください)")
        return t

    def infer_do(self, stmts: list, i: int, env: TEnv, line: Any) -> Any:
        """手順の i 番目からの型。「した 結果」は連鎖に、途中の文は「それから」になる"""
        s = stmts[i]
        for r in collect_runs(s, []):
            key = run_key(r)
            if env.lookup(key) is not None:
                continue
            if r.unwrap:
                return self.do_unwrap_type(stmts, i, env, line, r, key)
            m = self.infer(r.call, env)
            elem = TVar()
            self.monad_elem(m, elem, env)
            local = TEnv(env)
            local.vars[key] = elem
            k = self.infer_do(stmts, i, local, line)
            name = getattr(r.call, "name", "")
            name = name[: -len(SURU)] if name.endswith(SURU) else name
            return self.bind(m, elem, k, r.line, f"「{name}した 結果」: {{t}}は動作ではありません", env)
        if isinstance(s, Define):
            local = self.infer_defs([s], env)
            self.check_stored_action(s, local, stmts[i + 1:])
            if i + 1 == len(stmts):
                return TVar()
            return self.infer_do(stmts, i + 1, local, line)
        v = self.infer(s, env)
        self.check_action_list(v, first_line(s) or line)
        if i + 1 == len(stmts):
            out = TVar()
            self.add_constraint(Constraint(v, first_line(s) or line, op="wrap", extra=(out,)), env)
            return out
        k = self.infer_do(stmts, i + 1, env, line)
        return self.bind(v, TVar(), k, first_line(s) or line, "手順の途中の文の値({t})は動作ではありません", env)

    def check_stored_action(self, d: Define, env: TEnv, rest: list) -> None:
        """手順の局所の名前に動作そのもの(「した 結果」の書き忘れ)が入っていて、それを組に入れていたら、
        定義の行でエラーにする(#168)"""
        if d.is_function or d.params or isinstance(d.body, (Lambda, Ref)):
            return
        v = env.vars.get(d.name)
        t = prune(v.t if isinstance(v, Scheme) else v)
        if not (isinstance(t, TCon) and t.name == "動作"):
            return
        hit = find_stored(d.name, rest, self.ctx)
        if hit is not None:
            raise self.error_at(stored_action_message(d.name, hit[0], hit[1], first_call_name(d.body)), d.line)

    def check_action_list(self, t: Any, line: Any) -> None:
        """手順の文の値が動作のリストなら、行われないのでエラーにする(#151)"""
        r = prune(t)
        if isinstance(r, TCon) and r.name == "リスト" and r.args:
            e = prune(r.args[0])
            if isinstance(e, TCon) and e.name == "動作":
                raise self.error_at(ACTION_LIST_MESSAGE, line)

    def do_unwrap_type(self, stmts: list, i: int, env: TEnv, line: Any, r: Run, key: str) -> Any:
        """手順の文の中の「した 中身」: 動作なら行ってから、その結果(成否・有無)の中の値を使う"""
        top = self.exits[-1]
        top[2].append(True)
        m = self.infer(r.call, env)
        pm = prune(m)
        is_act = isinstance(pm, TCon) and pm.name == "動作"
        value = pm.args[0] if is_act else m
        local = TEnv(env)
        local.vars[key] = self.unwrap_type(value, top[1], r.call, r.line)
        k = self.infer_do(stmts, i, local, line)
        if is_act:
            return self.bind(m, value, k, r.line, "{t}は動作ではありません", env)
        return k

    def infer_Sequel(self, node: Sequel, env: TEnv) -> Any:
        return self.infer(node.expr, env)


def impl_key(trait: str, type_name: str, method: str) -> str:
    """性質の実装(型名が空なら既定の実装)の定義に付ける内部の名前"""
    return f"\0{trait}\0{type_name}\0{method}"


def display_name(name: str) -> str:
    return name.split("\0")[-1]


def exported_vars(scope: TEnv) -> dict:
    """読み込んだファイルから見える名前。実行するときと同じく、そのファイルが読み込んだ名前(「読み込んで 使う」の名前や
    lib/ の組み込み)も、自分の定義と一緒に見える(scope の親は check_unit の local)"""
    out = dict(scope.parent.vars) if scope.parent is not None else {}
    out.update(scope.vars)
    return out


ACTION_LIST_MESSAGE = ("この文は動作のリストを作るだけで、行いません。"
                       "行うには「を 実行する」を付けてください(例: （xs の それぞれ を 表示する） を 実行する)")


def find_stored(name: str, nodes: Any, ctx: ParseContext) -> tuple | None:
    """nodes の中で、名前 name をそのまま組の項目に入れているところ (形の名前, 項目の名前)。
    同じ名前を定義し直したら、その後は見ない"""
    if isinstance(nodes, (list, tuple)):
        for n in nodes:
            if isinstance(n, Define) and n.name == name and not n.params:
                return find_stored(name, n.body, ctx)
            hit = find_stored(name, n, ctx)
            if hit is not None:
                return hit
        return None
    node = nodes
    if isinstance(node, Construct):
        fields = ctx.ctors.get(node.ctor, ("", []))[1]
        for k, item in enumerate(node.items):
            if isinstance(item, Var) and item.name == name:
                return node.ctor, fields[k] if k < len(fields) else ""
    elif isinstance(node, NamedConstruct):
        for f, e in node.fields:
            if isinstance(e, Var) and e.name == name:
                return node.ctor, f
    elif isinstance(node, Update):
        for f, e in node.fields:
            if isinstance(e, Var) and e.name == name:
                return "", f
    if isinstance(node, dict):
        return find_stored(name, list(node.values()), ctx)
    if hasattr(node, "__dataclass_fields__"):
        return find_stored(name, [getattr(node, f) for f in node.__dataclass_fields__], ctx)
    return None


def first_call_name(node: Any) -> str:
    """式の中で最初に出てくる関数の呼び出しの名前(「する」を除く)。なければ空"""
    if isinstance(node, Call):
        return node.name[: -len(SURU)] if node.name.endswith(SURU) else node.name
    if isinstance(node, (list, tuple)):
        items = node
    elif isinstance(node, dict):
        items = list(node.values())
    elif hasattr(node, "__dataclass_fields__"):
        items = [getattr(node, f) for f in node.__dataclass_fields__]
    else:
        return ""
    for x in items:
        n = first_call_name(x)
        if n:
            return n
    return ""


def stored_action_message(name: str, ctor: str, field: str, call: str) -> str:
    """手順の局所の名前に入った動作を組に入れたときのエラー(#168)"""
    where = f"「{ctor}」の「{field}」" if ctor else f"「{field}」"
    run = f"…を {call}した 結果" if call else "…した 結果"
    return (f"「{name}」には動作そのものが入っていて、行われていません(それを{where}に入れています)。"
            f"動作を行った結果を使うなら「{name} とは {run}」と書いてください。"
            f"動作のまま入れるなら、{where}に直接書いてください")


def unknown_hint(name: str, env: TEnv, checker: Any) -> str:
    """定義のない名前のエラーに付ける案内(演算子の詰め書き・読み込み忘れ・近い名前)"""
    if any(op in name for op in "+-*/%^<>=＋－＊／×÷"):
        return "(演算子の前後に空白を入れてください。詰めて書くと1つの名前になります)"
    lib = missing_lib(name)
    if lib:
        return f"(「{lib}」 を 読み込んで 使う と書くと使えます)"
    close = unknown_close(name, env, checker)
    return f"(「{close}」のことですか)" if close else ""


def missing_lib(name: str) -> str:
    """組み込みの名前を、読み込んでいない lib/ のファイル(「標準」など)が持っていれば、そのファイルの名前"""
    for path, prims in LIB_PRIMITIVES.items():
        if path != PRELUDE_PATH and any(b.name == name for b in prims):
            return os.path.splitext(os.path.basename(path))[0]
    return ""


def unknown_fixes(name: str, env: TEnv, checker: Any) -> list:
    """定義のない名前のエラーの直し方の候補(--json の fixes、#267)。
    ("先頭", 文) はファイルの先頭に文を足す、("置換", 前, 後) はエラーの位置の 前 を 後 にする。
    動詞は活用しても語幹は同じなので、「する」「である」で終わる名前どうしは語幹を置きかえる(「表示しして」→「表示して」)"""
    if any(op in name for op in "+-*/%^<>=＋－＊／×÷"):
        return []
    lib = missing_lib(name)
    if lib:
        return [("先頭", "", f"「{lib}」 を 読み込んで 使う\n")]
    close = unknown_close(name, env, checker)
    if not close:
        return []
    old, new = display_name(name), close
    for suffix in ("する", "である"):
        if old.endswith(suffix) and new.endswith(suffix):
            old, new = old[: -len(suffix)], new[: -len(suffix)]
            break
    return [("置換", old, new)] if old else []


def unknown_close(name: str, env: TEnv, checker: Any) -> str:
    """打ち間違いと思われる名前に一番近い、見える名前(なければ「」)"""
    known: set = set(BUILTIN_CALLS) | set(BUILTIN_FUNS) | set(checker.method_trait) | set(checker.ctx.ctors)
    e: TEnv | None = env
    while e is not None:
        known.update(n for n in e.vars if not n.startswith("\0"))
        e = e.parent
    return closest_name(name, known)


def edit_distance(a: str, b: str) -> int:
    """文字ごとの編集距離(足す・消す・置きかえる)"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def closest_name(name: str, known: Any) -> str:
    """打ち間違いと思われる名前に一番近い名前(文字数の3分の1まで、少なくとも1文字の違い。同じ近さなら文字の番号の順で先のもの)"""
    limit = max(1, len(name) // 3)
    best, best_d = "", limit + 1
    for k in sorted(known):
        if k == name or abs(len(k) - len(name)) > limit:
            continue
        d = edit_distance(name, k)
        if d < best_d:
            best, best_d = k, d
    return best


def _is_tuple(t: Any, n: int) -> bool:
    """t が n 個の要素の「と」の型(要素ごとに型の決まったリスト)か"""
    r = prune(t)
    return isinstance(r, TCon) and r.name == TUPLE_TYPE and len(r.args) == n


def _is_action(t: Any) -> bool:
    r = prune(t)
    return isinstance(r, PureVar) or (isinstance(r, TCon) and r.name == "動作")


def prune_is_record(t: Any) -> bool:
    r = prune(t)
    return isinstance(r, TCon) and r.name not in ("数", "文字列", "真偽", "リスト", "動作", "番地", "バイト列", CSHAPE)


# ---------------------------------------------------------------------------
# 組み込み関数の型
# ---------------------------------------------------------------------------


def _need(c: Checker, args: dict, p: str, t: Any, line: Any, name: str) -> None:
    if p in args:
        c.check_arg(args[p], t, line, name, p)


def _check_parts(name: str, args: dict, allowed: dict, line: Any, c: Checker) -> None:
    for p in args:
        if p not in allowed:
            raise c.error_at(f"「{name}」は「{p}」の引数を受け取りません", line)
    for p, required in allowed.items():
        if required and p not in args:
            raise c.error_at(f"「{name}」には「{p}」の引数が必要です", line)


def builtin(name: str, parts: dict):
    BUILTIN_PARTS[name] = parts
    def deco(fn):
        def typer(c: Checker, args: dict, line: Any) -> Any:
            _check_parts(name, args, parts, line, c)
            return fn(c, args, line)

        BUILTIN_CALLS[name] = typer
        return fn

    return deco


BUILTIN_CALLS: dict = {}
BUILTIN_PARTS: dict = {}  # 名前 → {助詞: 必須か}(試験で実装と表が合っているかを見る、#298)


@builtin("表示する", {WO: True})
def _type_show(c, a, line):
    return act(TVar())


@builtin("続表示する", {WO: True})
def _type_show_cont(c, a, line):
    return act(TVar())


@builtin("入力する", {WO: False})
def _type_input(c, a, line):
    return act(STR)


@builtin("実行する", {WO: True})
def _type_run(c, a, line):
    r = TVar()
    _need(c, a, WO, lst(act(r)), line, "実行する")
    return act(lst(r))


@builtin("数値にする", {WO: True})
def _type_number(c, a, line):
    c.need_kind(a[WO], ("文字列", "数"), line, "「数値にする」の「を」は文字列")
    return NUM


@builtin("絶対値にする", {WO: True})
def _type_abs(c, a, line):
    _need(c, a, WO, NUM, line, "絶対値にする")
    return NUM


def _type_sum(name):
    def typer(c, a, line):
        if "に" in a:
            _need(c, a, WO, NUM, line, name)
            _need(c, a, "に", NUM, line, name)
            return NUM
        if not (isinstance(prune(a[WO]), TCon) and prune(a[WO]).name == "数"):
            _need(c, a, WO, lst(NUM), line, name)
        return NUM

    return typer


builtin("加算する", {WO: True, "に": False})(_type_sum("加算する"))
builtin("乗算する", {WO: True, "に": False})(_type_sum("乗算する"))


@builtin("減算する", {"から": True, WO: True})
def _type_sub(c, a, line):
    _need(c, a, "から", NUM, line, "減算する")
    _need(c, a, WO, NUM, line, "減算する")
    return NUM


@builtin("除算する", {WO: True, "で": True})
def _type_div(c, a, line):
    _need(c, a, WO, NUM, line, "除算する")
    _need(c, a, "で", NUM, line, "除算する")
    return NUM


def _type_cons(name):
    def typer(c, a, line):
        _need(c, a, "に", lst(a[WO]), line, name)
        return a["に"]

    return typer


builtin("追加する", {WO: True, "に": True})(_type_cons("追加する"))
builtin("挿入する", {WO: True, "に": True})(_type_cons("挿入する"))


@builtin("適用する", {WO: True, "に": False})
def _type_apply(c, a, line):
    return c.apply(a[WO], [a["に"]] if "に" in a else [], line, "「適用する」の「を」")


@builtin("選別する", {"から": True, "で": True})
def _type_filter(c, a, line):
    elem = TVar()
    _need(c, a, "から", lst(elem), line, "選別する")
    r = c.apply(a["で"], [elem], line, "「選別する」の「で」")
    c.expect(r, BOOL, line, "「選別する」の「で」の関数の値")
    return a["から"]


@builtin("畳み込みする", {WO: True, "から": True, "で": True})
def _type_fold(c, a, line):
    elem = TVar()
    acc = a["から"]
    _need(c, a, WO, lst(elem), line, "畳み込みする")
    f = prune(a["で"])
    if isinstance(f, TFun) and len(f.params) == 1 and _is_tuple(f.params[0][1], 2):
        # 「a と b を 受け取って」(要素ごとに型の決まったリスト)には、累積値と要素を別々の型のまま渡す
        r = c.apply(f, [TCon(TUPLE_TYPE, (acc, elem))], line, "「畳み込みする」の「で」")
    elif isinstance(f, TFun) and len(f.params) == 1:
        # 引数が1つの関数には（累積値 と 要素）のリストを渡す
        c.unify_or(acc, elem, line, lambda sa, sb: f"「畳み込みする」の初期値({sa})と要素({sb})の型が違います")
        r = c.apply(f, [lst(acc)], line, "「畳み込みする」の「で」")
    else:
        r = c.apply(f, [acc, elem], line, "「畳み込みする」の「で」")
    c.unify_or(r, acc, line, lambda sa, sb: f"「畳み込みする」の関数の値({sa})が初期値の型({sb})と違います")
    return acc


@builtin(MAP, {WO: True, "で": True})
def _type_map(c, a, line):
    elem = TVar()
    c.monad_elem(a[WO], elem, c.env)
    r = c.apply(a["で"], [elem], line, "「写像する」の「で」")
    out = TVar()
    c.add_constraint(Constraint(a[WO], line, message=f"「写像する」の「を」の{{t}}は性質「{MAPPABLE}」を持っていません",
                      op="map", extra=(elem, r, out)), c.env)
    return out


@builtin(TO_STRING, {WO: True})
def _type_to_string(c, a, line):
    return STR


@builtin(BIND, {WO: True, "で": True})
def _type_chain(c, a, line):
    elem = TVar()
    c.monad_elem(a[WO], elem, c.env)
    k = c.apply(a["で"], [elem], line, "「連鎖する」の「で」")
    return c.bind(a[WO], elem, k, line, f"「連鎖する」の「を」の{{t}}は性質「{MONAD}」を持っていません", c.env)


@builtin(UNIT, {WO: True})
def _type_unit(c, a, line):
    return PureVar(a[WO])


# 関数の値(「加算すること」)として使うときの型
BUILTIN_FUNS = {
    "表示する": lambda: TFun([(WO, TVar())], act(TVar())),
    "続表示する": lambda: TFun([(WO, TVar())], act(TVar())),
    "入力する": lambda: TFun([], act(STR)),
    "数値にする": lambda: TFun([(WO, STR)], NUM),
    "絶対値にする": lambda: TFun([(WO, NUM)], NUM),
    "加算する": lambda: TFun([(WO, NUM), ("に", NUM)], NUM),
    "乗算する": lambda: TFun([(WO, NUM), ("に", NUM)], NUM),
    "減算する": lambda: TFun([("から", NUM), (WO, NUM)], NUM),
    "除算する": lambda: TFun([(WO, NUM), ("で", NUM)], NUM),
    TO_STRING: lambda: TFun([(WO, TVar())], STR),
    UNIT: lambda: (lambda x: TFun([(WO, x)], PureVar(x)))(TVar()),
}


def _cons_fun():
    a = TVar()
    return TFun([(WO, a), ("に", lst(a))], lst(a))


BUILTIN_FUNS["追加する"] = _cons_fun
BUILTIN_FUNS["挿入する"] = _cons_fun


# ---------------------------------------------------------------------------
# 標準ライブラリの組み込み(「標準」を読み込んだときだけ「標準内の…」で使える)
# ---------------------------------------------------------------------------

PRIM_CALLS: dict = {}
PRIM_FUNS: dict = {}
PRIM_PARTS: dict = {}  # 名前 → {助詞: 必須か}


def prim(name: str, parts: dict, fun: Any):
    PRIM_PARTS[name] = parts
    def deco(fn):
        def typer(c: Checker, args: dict, line: Any) -> Any:
            _check_parts(name, args, parts, line, c)
            return fn(c, args, line)

        PRIM_CALLS[name] = typer
        PRIM_FUNS[name] = fun
        return fn

    return deco


def _simple(name: str, params: list, result: Any) -> None:
    """引数と値の型が決まっている組み込み"""
    def fn(c, a, line):
        for p, t in params:
            _need(c, a, p, t, line, name)
        return result

    prim(name, {p: True for p, _ in params}, lambda: TFun(list(params), result))(fn)


_simple("切捨する", [(WO, NUM)], NUM)
_simple("平方根にする", [(WO, NUM)], NUM)
_simple("範囲にする", [("から", NUM), (WO, NUM)], lst(NUM))
_simple("文字分解する", [(WO, STR)], lst(STR))
_simple("分割する", [(WO, STR), ("で", STR)], lst(STR))
_simple("結合する", [(WO, lst(STR)), ("で", STR)], STR)
_simple("置換する", [(WO, STR), ("から", STR), ("へ", STR)], STR)
for _n in ("大文字にする", "小文字にする", "空白除去する"):
    _simple(_n, [(WO, STR)], STR)
for _n in ("先頭一致である", "末尾一致である"):
    _simple(_n, [(GA, STR), ("で", STR)], BOOL)
_simple("バイト数にする", [(WO, STR)], NUM)
_simple("文字にする", [(WO, NUM)], STR)
_simple("文字コードにする", [(WO, STR)], NUM)


# バイト列と、外部の関数とのやりとり
ADDR, BYTES = TCon("番地"), TCon("バイト列")
_simple("バイト列にする", [(WO, STR)], BYTES)
_simple("バイト列組立する", [(WO, lst(NUM))], BYTES)
_simple("数列にする", [(WO, BYTES)], lst(NUM))
_simple("文字列にする", [(WO, BYTES)], STR)
_simple("バイト長にする", [(WO, BYTES)], NUM)
_simple("番地にする", [(WO, NUM)], ADDR)
_simple("番地数値にする", [(WO, ADDR)], NUM)
for _n in ("ビット積にする", "ビット和にする", "排他的論理和にする", "左シフトする", "右シフトする"):
    _simple(_n, [(WO, NUM), ("で", NUM)], NUM)
_simple("ビット反転する", [(WO, NUM)], NUM)
_simple("バイト列排他和にする", [(WO, BYTES), ("で", BYTES)], BYTES)
@prim("直列化する", {WO: True}, lambda: TFun([(WO, TVar())], BYTES))
def _type_serialize(c, a, line):
    return BYTES


@prim("復元する", {WO: True}, lambda: TFun([(WO, BYTES)], TVar()))
def _type_deserialize(c, a, line):
    _need(c, a, WO, BYTES, line, "復元する")
    return TVar()


def _type_fixed_ser():
    x = TVar()
    return TFun([(WO, x), ("で", x)], BYTES)


@prim("固定直列化する", {WO: True, "で": True}, _type_fixed_ser)
def _type_fixed_serialize(c, a, line):
    x = TVar()
    _need(c, a, WO, x, line, "固定直列化する")
    _need(c, a, "で", x, line, "固定直列化する")
    return BYTES


def _type_fixed_de():
    x = TVar()
    return TFun([(WO, BYTES), ("で", x)], x)


@prim("固定復元する", {WO: True, "で": True}, _type_fixed_de)
def _type_fixed_deserialize(c, a, line):
    x = TVar()
    _need(c, a, WO, BYTES, line, "固定復元する")
    _need(c, a, "で", x, line, "固定復元する")
    return x


_simple("バイト列取得する", [("から", ADDR), (WO, NUM)], act(BYTES))
_simple("書込する", [(WO, BYTES), ("へ", ADDR)], act(NUM))
_simple("番地加算する", [(WO, ADDR), ("で", NUM)], ADDR)


def _cshape_t(t: Any) -> Any:
    return TCon(CSHAPE, (t,))


def _shape_prim(name: str, params: Any, result: Any) -> None:
    """型の引数に組の型をとる、C形の組み込み(params と result は x(組の型)と y(どんな型でもよい)から作る)"""
    def sig():
        x, y = TVar(), TVar()
        return TFun(params(x, y), result(x, y))

    def fn(c, a, line):
        x, y = TVar(), TVar()
        for p, t in params(x, y):
            _need(c, a, p, t, line, name)
        return result(x, y)

    prim(name, {p: True for p, _ in sig().params}, sig)(fn)


_shape_prim("C形作成する", lambda x, y: [(WO, x), ("で", lst(STR))], lambda x, y: _cshape_t(x))
_shape_prim("入れ子設定する", lambda x, y: [(WO, _cshape_t(x)), ("で", NUM), ("に", _cshape_t(y))], lambda x, y: _cshape_t(x))
_shape_prim("C大きさにする", lambda x, y: [(WO, _cshape_t(x))], lambda x, y: NUM)
_shape_prim("C揃えにする", lambda x, y: [(WO, _cshape_t(x))], lambda x, y: NUM)
_shape_prim("C位置にする", lambda x, y: [(WO, _cshape_t(x)), ("で", NUM)], lambda x, y: NUM)
_shape_prim("C直列化する", lambda x, y: [(WO, x), ("で", _cshape_t(x))], lambda x, y: BYTES)
_shape_prim("C復元する", lambda x, y: [(WO, BYTES), ("で", _cshape_t(x))], lambda x, y: x)
_shape_prim("構造体読取する", lambda x, y: [("から", ADDR), ("で", NUM), (WO, _cshape_t(x))], lambda x, y: act(x))
_shape_prim("呼び戻し番地作成する", lambda x, y: [(WO, x), ("で", STR), ("に", STR)], lambda x, y: act(ADDR))
_simple("呼び戻し解放する", [(WO, ADDR)], act(NUM))
_shape_prim("構造体書込する", lambda x, y: [(WO, x), ("へ", ADDR), ("で", NUM), ("に", _cshape_t(x))], lambda x, y: act(NUM))
# C のメモリを型を決めて読み書きする(suru.py の C_MEM_TYPES)
for _t, _v in [("符号付き8", NUM), ("符号付き16", NUM), ("符号付き32", NUM), ("符号付き64", NUM), ("符号なし8", NUM),
               ("符号なし16", NUM), ("符号なし32", NUM), ("符号なし64", NUM), ("単精度", NUM), ("小数", NUM),
               ("番地", ADDR), ("真偽", BOOL), ("C文字列", STR)]:
    _simple(_t + "読取する", [("から", ADDR), ("で", NUM)], act(_v))
    _simple(_t + "書込する", [(WO, _v), ("へ", ADDR), ("で", NUM)], act(NUM))
_simple("エラー番号取得する", [], act(NUM))
_simple("引数取得する", [], act(lst(STR)))
_simple("呼出場所取得する", [], act(STR))


@prim("終了する", {WO: True}, lambda: TFun([(WO, NUM)], act(TVar())))
def _type_exit(c, a, line):
    _need(c, a, WO, NUM, line, "終了する")
    return act(TVar())


@prim("失敗する", {WO: True}, lambda: TFun([(WO, STR)], act(TVar())))
def _type_fail(c, a, line):
    _need(c, a, WO, STR, line, "失敗する")
    return act(TVar())


@prim("中断する", {WO: True}, lambda: TFun([(WO, STR)], TVar()))
def _type_abort(c, a, line):
    _need(c, a, WO, STR, line, "中断する")
    return TVar()


def _result_t(a: Any, e: Any) -> TCon:
    return TCon("成否", (a, e))


@prim("失敗説明する", {WO: True, "で": True},
      lambda: (lambda a, e: TFun([(WO, _result_t(a, e)), ("で", STR)], _result_t(a, e)))(TVar(), TVar()))
def _type_explain(c, a, line):
    r = _result_t(TVar(), TVar())
    _need(c, a, WO, r, line, "失敗説明する")
    _need(c, a, "で", STR, line, "失敗説明する")
    return r


@prim("失敗詳細にする", {WO: True}, lambda: TFun([(WO, _result_t(TVar(), TVar()))], STR))
def _type_detail(c, a, line):
    _need(c, a, WO, _result_t(TVar(), TVar()), line, "失敗詳細にする")
    return STR


@prim("入力確認する", {WO: False}, lambda: TFun([], act(TCon("有無", (STR,)))))
def _type_input_check(c, a, line):
    return act(TCon("有無", (STR,)))


@prim("数値確認する", {WO: True}, lambda: TFun([(WO, STR)], _result_t(NUM, STR)))
def _type_numcheck(c, a, line):
    _need(c, a, WO, STR, line, "数値確認する")
    return _result_t(NUM, STR)


@prim("試算する", {WO: True}, lambda: (lambda a: TFun([(WO, TFun([], a))], _result_t(a, STR)))(TVar()))
def _type_calc_try(c, a, line):
    r = TVar()
    if WO in a:
        c.unify_or(a[WO], TFun([], r), line,
                   lambda sa, sb: f"「試算する」の「を」には、引数を全部渡した関数の値(「… すること」)が必要ですが、{sa}が渡されています")
    return _result_t(r, STR)


@prim("試行する", {WO: True, "で": False}, lambda: (lambda x: TFun([(WO, act(x)), ("で", act(x))], act(x)))(TVar()))
def _type_try(c, a, line):
    x = TVar()
    _need(c, a, WO, act(x), line, "試行する")
    if "で" not in a:
        return act(TCon("成否", (x, STR)))  # 「で」を省くと、実行時エラーを失敗(エラーの文)にする
    _need(c, a, "で", act(x), line, "試行する")
    return act(x)
@prim("後始末実行する", {WO: True, "で": True}, lambda: (lambda x: TFun([(WO, act(x)), ("で", act(TVar()))], act(x)))(TVar()))
def _type_finally(c, a, line):
    x = TVar()
    _need(c, a, WO, act(x), line, "後始末実行する")
    _need(c, a, "で", act(TVar()), line, "後始末実行する")
    return act(x)


# 通信(「通信」の組み込み)。待受口と接続は番号
def _type_listen(name: str):
    """「ポート を アドレス に 待受開始する」(「に」は省ける)"""
    @prim(name, {WO: True, "に": False}, lambda: TFun([(WO, NUM)], act(NUM)))
    def fn(c, a, line):
        _need(c, a, WO, NUM, line, name)
        if "に" in a:
            _need(c, a, "に", STR, line, name)
        return act(NUM)


_type_listen("待受開始する")
_simple("接続受付する", [("から", NUM)], act(NUM))
_simple("接続する", [("に", STR), ("で", NUM)], act(NUM))
_simple("期限付き接続する", [("に", STR), ("で", NUM), (WO, NUM)], act(NUM))
_simple("行受信する", [("から", NUM)], act(STR))
_simple("受信する", [("から", NUM), (WO, NUM)], act(STR))
_simple("バイト列受信する", [("から", NUM), (WO, NUM)], act(BYTES))
_simple("送信する", [(WO, STR), ("へ", NUM)], act(NUM))
_simple("バイト列送信する", [(WO, BYTES), ("へ", NUM)], act(NUM))
_simple("切断する", [(WO, NUM)], act(NUM))
_simple("待機時間設定する", [(WO, NUM), ("で", NUM)], act(NUM))
_type_listen("UDP開始する")
_simple("ポート取得する", [(WO, NUM)], act(NUM))
_simple("記述子取得する", [(WO, NUM)], act(NUM))
_simple("相手アドレス取得する", [(WO, NUM)], act(STR))
_simple("相手ポート取得する", [(WO, NUM)], act(NUM))
_simple("ブロードキャスト許可する", [(WO, NUM)], act(NUM))
_simple("マルチキャスト参加する", [(WO, NUM), ("に", STR)], act(NUM))
_simple("マルチキャスト離脱する", [(WO, NUM), ("から", STR)], act(NUM))
_simple("UDPバイト列送信する", [(WO, BYTES), ("から", NUM), ("に", STR), ("で", NUM)], act(NUM))
_simple("UDPバイト列受信する", [("から", NUM)], act(TCon("UDP便", (BYTES, STR, NUM))))  # lib/通信.suru の型

# スレッド(「スレッド」の組み込み)。並行開始した結果は、合流する(待って結果を返す)動作
def _thread(t: Any) -> TCon:
    return TCon("スレッド", (t,))  # lib/スレッド.suru の型


@prim("並行開始する", {WO: True}, lambda: (lambda x: TFun([(WO, act(x))], act(_thread(x))))(TVar()))
def _type_spawn(c, a, line):
    x = TVar()
    _need(c, a, WO, act(x), line, "並行開始する")
    return act(_thread(x))


@prim("合流する", {WO: True}, lambda: (lambda x: TFun([(WO, _thread(x))], act(x)))(TVar()))
def _type_join(c, a, line):
    x = TVar()
    _need(c, a, WO, _thread(x), line, "合流する")
    return act(x)


@prim("並列写像する", {WO: True, "で": True},
      lambda: (lambda x, y: TFun([(WO, lst(x)), ("で", TFun([(WO, x)], y))], lst(y)))(TVar(), TVar()))
def _type_pmap(c, a, line):
    elem = TVar()
    _need(c, a, WO, lst(elem), line, "並列写像する")
    return lst(c.apply(a["で"], [elem], line, "「並列写像する」の「で」"))


_simple("コア数取得する", [], act(NUM))


def _chan(t: Any) -> TCon:
    return TCon("通路", (t,))  # lib/スレッド.suru の型


def _chan_prim(name: str, params: Any, result: Any) -> None:
    """型変数 甲 を1つ持つ通路の組み込み。params と result は 甲 を受け取って型を返す"""
    def fun():
        x = TVar()
        return TFun(params(x), result(x))

    def fn(c, a, line):
        x = TVar()
        for p, t in params(x):
            _need(c, a, p, t, line, name)
        return result(x)

    prim(name, {p: True for p, _ in params(TVar())}, fun)(fn)


_chan_prim("通路作成する", lambda x: [("で", NUM)], lambda x: act(_chan(x)))
_chan_prim("プロセス間通路作成する", lambda x: [], lambda x: act(_chan(x)))
_chan_prim("名前つき通路作成する", lambda x: [(WO, STR)], lambda x: act(_chan(x)))
_chan_prim("名前つき通路接続する", lambda x: [(WO, STR)], lambda x: act(_chan(x)))
_simple("名前つき通路削除する", [(WO, STR)], act(NUM))
_chan_prim("通路送信する", lambda x: [(WO, x), ("へ", _chan(x))], lambda x: act(x))
_chan_prim("通路受信する", lambda x: [("から", _chan(x))], lambda x: act(x))
_chan_prim("通路閉鎖する", lambda x: [(WO, _chan(x))], lambda x: act(_chan(x)))
_chan_prim("通路送り番地作成する", lambda x: [(WO, x), ("へ", _chan(x)), ("で", STR)], lambda x: act(ADDR))


LOCK, SLOT = TCon("ロック", (ADDR,)), TCon("枠", (ADDR,))  # 中身の欄はいつも番地(表示では省かれる)


def _box(t: Any) -> TCon:
    return TCon("箱", (t,))


_simple("ロック作成する", [], act(LOCK))
_simple("枠作成する", [("で", NUM)], act(SLOT))
_chan_prim("排他実行する", lambda x: [("で", LOCK), (WO, act(x))], lambda x: act(x))
_chan_prim("枠内実行する", lambda x: [("で", SLOT), (WO, act(x))], lambda x: act(x))
_chan_prim("箱作成する", lambda x: [("で", x)], lambda x: act(_box(x)))
_chan_prim("箱読取する", lambda x: [(WO, _box(x))], lambda x: act(x))
_chan_prim("箱書込する", lambda x: [(WO, x), ("へ", _box(x))], lambda x: act(x))


@prim("箱更新する", {WO: True, "で": True},
      lambda: (lambda x: TFun([(WO, _box(x)), ("で", TFun([(WO, x)], x))], act(x)))(TVar()))
def _type_box_update(c, a, line):
    x = TVar()
    _need(c, a, WO, _box(x), line, "箱更新する")
    r = c.apply(a["で"], [x], line, "「箱更新する」の「で」")
    c.expect(r, x, line, "「箱更新する」の「で」の関数の値")
    return act(x)


@prim("通路処理する", {WO: True, "で": True},
      lambda: (lambda x, y: TFun([(WO, _chan(x)), ("で", TFun([(WO, x)], act(y)))], act(NUM)))(TVar(), TVar()))
def _type_chan_each(c, a, line):
    x = TVar()
    _need(c, a, WO, _chan(x), line, "通路処理する")
    r = c.apply(a["で"], [x], line, "「通路処理する」の「で」")
    c.expect(r, act(TVar()), line, "「通路処理する」の「で」の関数の値")
    return act(NUM)


def _seq_fun():
    a = TVar()
    return TFun([(WO, a)], a)


@prim("逆順にする", {WO: True}, _seq_fun)
def _type_reverse(c, a, line):
    c.need_kind(a[WO], ("文字列", "リスト"), line, "「逆順にする」の「を」は文字列かリスト")
    return a[WO]


def _sort_fun():
    a = TVar()
    return TFun([(WO, lst(a))], lst(a))


@prim("整列する", {WO: True}, _sort_fun)
def _type_sort(c, a, line):
    c.need_kind(a[WO], ("リスト",), line, "「整列する」の「を」はリスト")
    elem = TVar()
    _need(c, a, WO, lst(elem), line, "整列する")
    c.need_kind(elem, ("数", "文字列"), line, "「整列する」のリストの要素は数か文字列")
    return a[WO]


def _sort_by_fun():
    a, k = TVar(), TVar()
    return TFun([(WO, lst(a)), ("で", TFun([(WO, a)], k))], lst(a))


@prim("基準整列する", {WO: True, "で": True}, _sort_by_fun)
def _type_sort_by(c, a, line):
    c.need_kind(a[WO], ("リスト",), line, "「基準整列する」の「を」はリスト")
    elem = TVar()
    _need(c, a, WO, lst(elem), line, "基準整列する")
    key = c.apply(a["で"], [elem], line, "「基準整列する」の「で」")
    c.need_kind(key, ("数", "文字列"), line, "「基準整列する」の「で」の関数の値は数か文字列")
    return a[WO]


def _slice(name):
    def fn(c, a, line):
        c.need_kind(a["から"], ("文字列", "リスト"), line, f"「{name}」の「から」は文字列かリスト")
        _need(c, a, WO, NUM, line, name)
        return a["から"]

    def fun():
        s = TVar()
        return TFun([("から", s), (WO, NUM)], s)

    prim(name, {"から": True, WO: True}, fun)(fn)


_slice("先頭取得する")
_slice("先頭削除する")


def _item(c, seq, item, line, name, part):
    c.add_constraint(Constraint(seq, line, message=f"「{name}」", method=part, op="item", extra=(item,)), c.env)


@prim("番目取得する", {"から": True, WO: True}, lambda: (lambda e: TFun([("から", lst(e)), (WO, NUM)], e))(TVar()))
def _type_nth(c, a, line):
    _need(c, a, WO, NUM, line, "番目取得する")
    item = TVar()
    _item(c, a["から"], item, line, "番目取得する", "から")
    return item


@prim("含有である", {GA: True, WO: True}, lambda: (lambda e: TFun([(GA, lst(e)), (WO, e)], BOOL))(TVar()))
def _type_contains(c, a, line):
    _item(c, a[GA], a[WO], line, "含有である", "が")
    return BOOL


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def check(source: str, base_dir: str = ".", path: str = "") -> None:
    """型を調べる。間違いがあれば SuruError を出す。読み込むファイルは base_dir から探す(path は調べるファイル自身)"""
    ctx = ParseContext(base_dir=base_dir, path=path)
    try:
        program = parse_program(source, ctx)
    except SuruError as e:
        e.kind = "構文"  # --json の「kind」
        raise
    try:
        check_parsed(program, ctx)
    except SuruError as e:
        for x in [e, *getattr(e, "others", [])]:
            x.kind = "型"
        raise


def check_parsed(program: list, ctx: ParseContext, want: Any = ()) -> "Checker":
    """解析済みのプログラムの型を調べて、調べ終わった Checker を返す。間違いがあれば SuruError を出す"""
    shapes = Shapes(ctx)

    def attempt() -> tuple:
        for _ in range(100):
            checker = Checker(ctx, shapes)
            try:
                checker.check_program(program, want)
                return None, checker
            except Restart:
                continue
            except SuruError as e:
                return e, checker
        return None, checker

    _usual.clear()
    first, checker = attempt()
    if first is None:
        return checker
    # いつも同じ型で使うフィールドを覚えて、もう一度調べる(エラーの型の表示が短くなる)
    if shapes.learn_usual(checker.instances):
        second, _ = attempt()
        _usual.clear()
        raise second or first
    raise first


def session_types(program: list, ctx: ParseContext, values: list, names: list) -> tuple[list, list]:
    """対話モード用。program の型を調べて、values(文)の式の型と、names の定義の型を文字で返す。
    定義は「数 を 二乗する は 数」「税率 は 数」のように型の宣言の形で書く"""
    checker = check_parsed(program, ctx, {id(s) for s in values})
    checker.shapes.learn_usual(checker.instances)  # いつも同じ型で使う型の引数は省いて表示する
    try:
        return _session_types(checker, values, names)
    finally:
        _usual.clear()


def _session_types(checker: "Checker", values: list, names: list) -> tuple[list, list]:
    value_types = [show(checker.recorded[id(s)])[0] if id(s) in checker.recorded else "?" for s in values]
    sigs = []
    for name in names:
        v = checker.env.vars.get(name)
        if v is None:
            continue
        t = prune(v.t if isinstance(v, Scheme) else v)
        n = Namer(t)
        if isinstance(t, TFun) and t.params:
            ps = " ".join(f"{n(x, True)} {p}" for p, x in t.params)
            sigs.append(f"{ps} {name} は {n(t.result)}")
        else:
            sigs.append(f"{name} は {n(t)}")
    return value_types, sigs
