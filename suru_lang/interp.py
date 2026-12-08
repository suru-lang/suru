# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""評価: 構文木を動かすインタプリタ(Interpreter)と、その前の変換"""
from __future__ import annotations

import dataclasses
from typing import Any

from .paths import NET_PATH, PRELUDE_PATH, STD_PATH, THREAD_PATH
from .errors import SuruError, CALL_STATE, file_of, position_text, call_pos, in_library, is_user_pos
from .lexer import DENAI, HOLE, KW_KATSU, KW_MATAHA, MODULE_SEP, RESULT, SURU, Token, WO, is_predicate
from .nodes import (
    visit_method,
    BUILTIN_TYPES, BinOp, Block, Call, Chain, Construct, Define, Do, Each, Extern, Field, If, Import, Lambda,
    ListLit, Match, Module, NamedConstruct, Neg, Not, Num, PBind, PCtor, PNamed, PSeq, PValue, ParseContext, Prop,
    Ref, Run, Str, TOP_LEVEL_ONLY, TraitDecl, TraitImpl, TypeDef, Update, Var,
)
from .parser import parse_program
from .loader import first_line_of
from .values import (
    ACTION_TYPES, Action, Builtin, Env, FUNCTION_TYPES, Function, Lazy, Partial, Pure, Record, TraitMethod, need_list,
    need_num, write_stdout, apply_op, format_value, get_field, get_prop, type_name_of,
)
from .builtins.core import BUILTINS, to_number
from .builtins.std import PRELUDE_PRIMITIVES, STD_PRIMITIVES, need_str
from .builtins.net import NET_PRIMITIVES
from .builtins.thread import THREAD_PRIMITIVES
from .builtins.ffi import FFI_BASE, extern_builtin


# lib/ のファイルごとの組み込み(そのファイルの中と、読み込んだ側の「標準内の…」「通信内の…」で使える)
LIB_PRIMITIVES = {STD_PATH: STD_PRIMITIVES, NET_PATH: NET_PRIMITIVES, THREAD_PATH: THREAD_PRIMITIVES,
                  PRELUDE_PATH: PRELUDE_PRIMITIVES}

def make_global_env() -> Env:
    env = Env()
    for b in BUILTINS:
        env.vars[b.name] = b
    return env


# ---------------------------------------------------------------------------
# 評価
# ---------------------------------------------------------------------------


def bind(env: Env, pattern: Any, value: Any, part: str, fname: str, line: int) -> None:
    if isinstance(pattern, str):
        env.vars[pattern] = value
        return
    if not isinstance(value, tuple) or len(value) != len(pattern):
        got = f"{len(value)}個のリスト" if isinstance(value, tuple) else "1個の値"
        raise SuruError(
            f"「{fname}」の「{part}」には{len(pattern)}個の値が必要です(渡されたのは{got})", line
        )
    for name, v in zip(pattern, value):
        env.vars[name] = v


SHOWABLE = "表示可能"
TO_STRING = "文字列化する"
MAPPABLE = "写像可能"   # 関手: m を f で 写像する
MONAD = "連鎖可能"      # モナド: m を f で 連鎖する / x を 結果にする
MAP = "写像する"
BIND = "連鎖する"
UNIT = "結果にする"
F_PARAMS = [(WO, "m"), ("で", "f")]


def run_key(node: Run) -> str:
    return f"\0した結果{id(node)}"


SUCCESS_SHAPES = ("成功", "有")  # 「した 中身」で中の値を取り出す形
FAILURE_SHAPES = ("失敗", "無")  # 「した 中身」でそのまま返す形
UNWRAP_TYPES = ("成否", "有無")


def is_top_unwrap_do(s: Any) -> bool:
    """一番外に書いた手順で、「した 中身」を使うもの(その結果が失敗ならエラーで終わる)"""
    return isinstance(s, Do) and any(r.unwrap for st in s.statements for r in collect_runs(st, []))


def check_top_failure(v: Any) -> None:
    """一番外の手順の結果が失敗なら、その詳細のエラーで終わる(Rust の main が Err を返したとき)"""
    if is_failure(v):
        raise SuruError(failure_detail(v))


def is_failure(v: Any) -> bool:
    return isinstance(v, Record) and v.type_name == "成否" and v.ctor == "失敗"


def add_trace(v: Any, run: Run) -> Any:
    """「した 中身」で失敗を返した場所(行と関数の名前)を、失敗の値の見えない経路に足す"""
    if not is_failure(v):
        return v
    return Record(v.ctor, v.type_name, v.fields, v.values, v.trace + (f"{int(run.line)}行目 {run.fn}",), v.notes)


ERROR_SITE = "(ここで実行時エラー)"


def caught_failure(e: "SuruError") -> Record:
    """「試行する」(で を省く)・「試算する」で受け止めた実行時エラーを失敗にする。起きた場所を経路の先頭に入れる"""
    trace = (position_text(e.line) + ERROR_SITE,) if e.line else ()
    return Record("失敗", "成否", ("理由",), (e.message,), trace)


def failure_detail(v: Any) -> str:
    """失敗の詳細: 説明(外側から)、理由、経路(内側から)"""
    r = v.values[0]
    why = r if isinstance(r, str) else format_value(r)
    lines = [n + "のに失敗しました" for n in reversed(v.notes)] + [why]
    out = lines[0] + "".join("\n  原因: " + x for x in lines[1:])
    if v.trace:
        out += "\n  経路:" + "".join("\n    " + t for t in v.trace)
    return out


def explain_failure(it: Any, a: dict, line: int) -> Any:
    v, note = a[WO], need_str(a["で"], "「失敗説明する」の「で」", line)
    if not is_failure(v):
        return v
    return Record(v.ctor, v.type_name, v.fields, v.values, v.trace, v.notes + (note,))


def number_check(it: Any, a: dict, line: int) -> Any:
    """数にできれば 数 の 成功、できなければ エラーの文 の 失敗"""
    try:
        return Record("成功", "成否", ("値",), (to_number(it, a, line),))
    except SuruError as e:
        return Record("失敗", "成否", ("理由",), (e.message,))


def input_check(it: Any, a: dict, line: int) -> Any:
    """「入力確認する」: 1行読めれば 文字列 の 有、入力の終わり(Ctrl-D)なら 無 の動作"""
    prompt = it.format(a[WO]) if WO in a else ""

    def perform(it2: "Interpreter") -> Any:
        try:
            return Record("有", "有無", ("値",), (it2.read(prompt),))
        except EOFError:
            return Record("無", "有無", (), ())

    return Action("入力確認する", perform)


def calc_try(it: Any, a: dict, line: int) -> Any:
    """「f を 試算する」: 引数を全部渡した関数の値 f を呼び、成功なら 値 の 成功、実行時エラーなら エラーの文 の 失敗"""
    f = a[WO]
    if not isinstance(f, FUNCTION_TYPES):
        raise SuruError(f"「試算する」の「を」は関数の値でなければなりません(「{format_value(f)}」が渡されました)", line)
    try:
        return Record("成功", "成否", ("値",), (it.call(f, {}, line),))
    except SuruError as e:
        return caught_failure(e)
    except RecursionError:
        return Record("失敗", "成否", ("理由",), ("再帰が深すぎます",))


def failure_detail_of(it: Any, a: dict, line: int) -> str:
    v = a[WO]
    if not is_failure(v):
        raise SuruError(f"「失敗詳細にする」の「を」は失敗の値でなければなりません(「{format_value(v)}」が渡されました)", line)
    return failure_detail(v)


class EarlyExit(Exception):
    """「…した 中身」が失敗(無)だったので、一番内側の関数からその値を返す"""

    def __init__(self, value: Any, line: Any):
        super().__init__("早期脱出")
        self.value = value
        self.line = line


def call_name(call: Any) -> str:
    name = getattr(call, "name", "")
    return name[: -len(SURU)] if name.endswith(SURU) else name


def unwrap_value(v: Any, call: Any, line: Any) -> tuple[bool, Any]:
    """「した 中身」: 成功(有)なら (真, 中の値)、失敗(無)なら (偽, その値)。
    「xs の それぞれ を f した 中身」のリストは、全部が成功なら (真, 値のリスト)、そうでなければ (偽, 最初の失敗)"""
    if isinstance(v, tuple):
        out = []
        for e in v:
            ok, x = unwrap_value(e, call, line)
            if not ok:
                return False, x
            out.append(x)
        return True, tuple(out)
    if isinstance(v, Record) and v.type_name in UNWRAP_TYPES:
        if v.ctor in SUCCESS_SHAPES:
            return True, v.values[0]
        if v.ctor in FAILURE_SHAPES:
            return False, v
    raise SuruError(f"「{call_name(call)}した 中身」: 「{format_value(v)}」は成否でも有無でもありません", line)


TOP_FN = "一番外"  # 関数の外の「した 中身」の経路の名前
LAMBDA_FN = "無名関数"


def name_unwraps(node: Any, fn: str = TOP_FN) -> None:
    """「した 中身」に、それを書いた一番内側の関数の名前を付ける(失敗の経路に使う)"""
    if isinstance(node, Define):
        if node.is_function:
            fn = node.name.split("\0")[-1]
    elif isinstance(node, Lambda):
        fn = LAMBDA_FN
    elif isinstance(node, Run):
        node.fn = fn
    if isinstance(node, (list, tuple)):
        for x in node:
            name_unwraps(x, fn)
    elif isinstance(node, dict):
        for x in node.values():
            name_unwraps(x, fn)
    elif hasattr(node, "__dataclass_fields__") and not isinstance(node, (Module, Token)):
        for f in node.__dataclass_fields__:
            name_unwraps(getattr(node, f), fn)


def pattern_names(pat: Any, out: set) -> set:
    """パターン(引数の名前・名前のリスト・形のパターン)が付ける名前"""
    if isinstance(pat, str):
        out.add(pat)
    elif isinstance(pat, PBind):
        out.add(pat.name)
    elif isinstance(pat, (list, tuple)):
        for x in pat:
            pattern_names(x, out)
    elif isinstance(pat, (PSeq, PCtor)):
        pattern_names(pat.items, out)
    elif isinstance(pat, PNamed):
        for _, x in pat.fields:
            pattern_names(x, out)
    return out


def resolve_param_calls(node: Any, local: frozenset) -> None:
    """「累 を 行 で 処理する」: 関数を受け取った引数(や局所の名前)「処理」を、名前+「する」で呼ぶ。
    同じ名前の局所の関数「処理する」があればそちらを使い、引数の名前は関数の外の定義より先に見る"""
    if isinstance(node, (Call, Ref)):
        stem = node.name[:-len(SURU)] if node.name.endswith(SURU) else ""
        if stem and node.name not in local and stem in local:
            node.name = stem
    elif isinstance(node, Define):
        if node.params:
            local = local | pattern_names([p for _, p in node.params], set())
    elif isinstance(node, Lambda):
        local = local | pattern_names([p for _, p in node.params], set())
    elif isinstance(node, (Block, Do)):
        local = local | {d.name for d in node.statements if isinstance(d, Define)}
    elif isinstance(node, Match):
        resolve_param_calls(node.subject, local)
        for pat, cond, expr in node.cases:
            inner = local | pattern_names(pat, set())
            resolve_param_calls(cond, inner)
            resolve_param_calls(expr, inner)
        resolve_param_calls(node.default, local)
        return
    if isinstance(node, (list, tuple)):
        for x in node:
            resolve_param_calls(x, local)
    elif isinstance(node, dict):
        for x in node.values():
            resolve_param_calls(x, local)
    elif hasattr(node, "__dataclass_fields__") and not isinstance(node, (Module, Token)):
        for f in node.__dataclass_fields__:
            resolve_param_calls(getattr(node, f), local)
def _has_run(node: Any) -> bool:
    """手順の文として行うところ(条件分岐の枝も含む。無名関数・手順・関数の定義の中は除く)に「した 結果」があるか"""
    if isinstance(node, (Lambda, Do, Module, Token)):
        return False
    if isinstance(node, Define):
        return not node.is_function and _has_run(node.body)
    if isinstance(node, Run):
        return True
    if isinstance(node, (list, tuple)):
        return any(_has_run(x) for x in node)
    if isinstance(node, dict):
        return any(_has_run(x) for x in node.values())
    if hasattr(node, "__dataclass_fields__"):
        return any(_has_run(getattr(node, f)) for f in node.__dataclass_fields__)
    return False


def _branch_if(node: Any) -> Any:
    """文の中の、枝に「した 結果」がある「もし」(If か Match。先に行うところから探す。なければ None)"""
    if isinstance(node, (Lambda, Do, Module, Token)):
        return None
    if isinstance(node, Define):
        return None if node.is_function else _branch_if(node.body)
    if isinstance(node, If):
        found = _branch_if(node.cond)
        if found is not None:
            return found
        return node if _has_run(node.then) or _has_run(node.otherwise) else None
    if isinstance(node, Match):
        found = _branch_if(node.subject)
        if found is not None:
            return found
        return node if any(_has_run(e) for _, _, e in node.cases) or _has_run(node.default) else None
    if isinstance(node, (list, tuple)):
        items = list(node)
    elif isinstance(node, dict):
        items = list(node.values())
    elif hasattr(node, "__dataclass_fields__"):
        items = [getattr(node, f) for f in node.__dataclass_fields__]
    else:
        return None
    for x in items:
        found = _branch_if(x)
        if found is not None:
            return found
    return None


def _replace_node(node: Any, target: Any, repl: Any) -> Any:
    """node の中の target を repl にした木(変わったところだけ作り直す)"""
    if node is target:
        return repl
    if isinstance(node, (Lambda, Do, Module, Token)):
        return node
    if isinstance(node, list):
        out = [_replace_node(x, target, repl) for x in node]
        return node if all(a is b for a, b in zip(out, node)) else out
    if isinstance(node, tuple):
        out = tuple(_replace_node(x, target, repl) for x in node)
        return node if all(a is b for a, b in zip(out, node)) else out
    if isinstance(node, dict):
        out = {k: _replace_node(x, target, repl) for k, x in node.items()}
        return node if all(out[k] is node[k] for k in node) else out
    if hasattr(node, "__dataclass_fields__"):
        changes = {}
        for f in node.__dataclass_fields__:
            v = getattr(node, f)
            w = _replace_node(v, target, repl)
            if w is not v:
                changes[f] = w
        return dataclasses.replace(node, **changes) if changes else node
    return node


def split_branch_runs(node: Any) -> None:
    """手順の文の「もし」の枝に「した 結果」があれば、そこで手順を分ける:
    「…（もし c ならば A そうでなければ B）…」と残りの文は「もし c ならば 手順（…A…、残り） そうでなければ 手順（…B…、残り）」。
    選んだ枝の「した 結果」だけを行う"""
    if isinstance(node, Do):
        for i, s in enumerate(node.statements):
            t = _branch_if(s)
            if t is None:
                continue
            rest = node.statements[i + 1:]
            line = first_line_of(s) or node.line

            def branch(e: Any) -> Any:
                return Do([_replace_node(s, t, e)] + rest, line, io=node.io)

            if isinstance(t, If):
                split = If(t.cond, branch(t.then), branch(t.otherwise))
            else:
                split = dataclasses.replace(t, cases=[(p, g, branch(e)) for p, g, e in t.cases],
                                            default=None if t.default is None else branch(t.default))
            node.statements = node.statements[:i] + [split]
            break
    if isinstance(node, (list, tuple)):
        for x in node:
            split_branch_runs(x)
    elif isinstance(node, dict):
        for x in node.values():
            split_branch_runs(x)
    elif hasattr(node, "__dataclass_fields__") and not isinstance(node, (Module, Token)):
        for f in node.__dataclass_fields__:
            split_branch_runs(getattr(node, f))


def has_pure_unwrap(node: Any) -> bool:
    """関数の本体として計算するところ(無名関数・手順・関数の定義の中は除く)に「した 中身」があるか"""
    if isinstance(node, (Lambda, Do)):
        return False
    if isinstance(node, Define):
        return not node.is_function and has_pure_unwrap(node.body)
    if isinstance(node, Run):
        return node.unwrap or has_pure_unwrap(node.call)
    if isinstance(node, (list, tuple)):
        return any(has_pure_unwrap(x) for x in node)
    if isinstance(node, dict):
        return any(has_pure_unwrap(x) for x in node.values())
    if hasattr(node, "__dataclass_fields__"):
        return any(has_pure_unwrap(getattr(node, f)) for f in node.__dataclass_fields__)
    return False


def collect_runs(node: Any, out: list) -> list:
    """文の中の「した 結果」を、先に行うものから順に集める(関数の本体や条件分岐の枝の中は除く)"""
    if isinstance(node, (Lambda, Do)):
        return out
    if isinstance(node, Define):
        if not node.is_function:
            collect_runs(node.body, out)
        return out
    if isinstance(node, If):
        return collect_runs(node.cond, out)
    if isinstance(node, Match):
        return collect_runs(node.subject, out)
    if isinstance(node, Run):
        collect_runs(node.call, out)
        out.append(node)
        return out
    if isinstance(node, (list, tuple)):
        for x in node:
            collect_runs(x, out)
    elif isinstance(node, dict):
        for x in node.values():
            collect_runs(x, out)
    elif hasattr(node, "__dataclass_fields__"):
        for f in node.__dataclass_fields__:
            collect_runs(getattr(node, f), out)
    return out


class Interpreter:
    def __init__(self, out: Any = None, read: Any = None, write: Any = None) -> None:
        self.out = out or print  # 「表示する」の出力先
        self.write = write or write_stdout  # 「続表示する」の出力先(改行を付けない)
        self.read = read or input  # 「入力する」の入力元
        # shared は組み込み関数・形・性質の関数(どのファイルからも見える)。globals はこのプログラムの定義
        self.shared = make_global_env()
        self.globals = Env(self.shared)
        self.loaded: dict[str, Env] = {}  # 読み込んだファイル(絶対パス → その定義)
        self.ctx = ParseContext()
        self.traits: dict[str, dict] = {}  # 性質 → {関数名: (引数, 既定の実装 or None)}
        self.impls: dict[tuple[str, str], dict] = {}  # (性質, 型) → {関数名: Function}
        self.fixed: set[str] = set()  # 形の名前・性質の関数の名前(上書きできない)
        # 組み込みの性質「表示可能」: 実装しなくても全部の型が持つ。実装すると表示が変わる
        self.register_trait(TraitDecl(SHOWABLE, [(TO_STRING, [(WO, "x")])], [], 0))
        # 組み込みの性質「写像可能」「連鎖可能」。リストと動作が持つ
        self.register_trait(TraitDecl(MAPPABLE, [(MAP, F_PARAMS)], [], 0))
        self.register_trait(TraitDecl(MONAD, [(BIND, F_PARAMS), (UNIT, [(WO, "x")])], [], 0))
        unit = Builtin(UNIT, [(WO, True)], lambda it, a, line: Pure(a[WO]))
        self.traits[MONAD][UNIT] = ([(WO, "x")], unit)  # 結果にする は実装しなくてよい
        self.shared.vars[UNIT] = unit  # 「を」の型で選ばず、いつも中立の Pure を作る
        fmap = Builtin(MAP, [(WO, True), ("で", True)],
                       lambda it, a, line: it.fmap(a[WO], lambda v: it.apply(a["で"], [v], line), line))
        chain = Builtin(BIND, [(WO, True), ("で", True)],
                        lambda it, a, line: it.chain(a[WO], lambda v: it.apply(a["で"], [v], line), line))
        for tname in ("リスト", "動作"):
            self.impls[(MAPPABLE, tname)] = {MAP: fmap}
            self.impls[(MONAD, tname)] = {BIND: chain}

    def run(self, source: str, emit: Any = None) -> list[Any]:
        """プログラムを実行し、トップレベルの式の値のリストを返す。
        値が動作なら、その場で行う(結果はリストに入れない)。emit を渡すと値ができるたびに呼ぶ"""
        ctx = self.ctx.copy()
        program = parse_program(source, ctx)
        self.ctx = ctx
        return self.run_program(program, emit)

    def run_program(self, program: list, emit: Any = None, emit_stmt: Any = None) -> list[Any]:
        """解析済みのプログラムを実行する。emit_stmt を渡すと、値ができるたびに (値, 文) で呼ぶ"""
        FFI_BASE[0] = self.ctx.base_dir  # Cソース(kumu)を探すプロジェクト
        self.load_program(program, self.globals)
        results = []
        for s in program:
            if isinstance(s, (Define,) + TOP_LEVEL_ONLY):
                continue
            try:
                v = self.eval(s, self.globals)
            except EarlyExit as e:
                raise SuruError("「した 中身」の失敗を返す先がありません(関数か手順の中で使ってください)", e.line) from None
            if isinstance(v, ACTION_TYPES):
                r = self.perform(v)
                if is_top_unwrap_do(s):
                    check_top_failure(r)
                continue
            results.append(v)
            if emit is not None:
                emit(v)
            if emit_stmt is not None:
                emit_stmt(v, s)
        return results

    def load_program(self, program: list, env: Env) -> None:
        """定義を先にすべて登録する(定義の順番は自由。相互再帰もできる)"""
        for stmt in program:
            if isinstance(stmt, Import):
                mod = self.load_module(stmt.module)
                for name, v in mod.vars.items():
                    if MODULE_SEP not in name and name not in stmt.module.private:
                        env.vars[stmt.module.name + MODULE_SEP + name] = v
                        if stmt.open:
                            env.vars[name] = v
        for stmt in program:
            if isinstance(stmt, TypeDef):
                self.register_type(stmt)
        for stmt in program:
            if isinstance(stmt, TraitDecl):
                self.register_trait(stmt, env)
        for stmt in program:
            if isinstance(stmt, TraitImpl):
                self.register_impl(stmt, env)
        for stmt in program:
            if isinstance(stmt, Define):
                if stmt.name in self.fixed:
                    raise SuruError(f"「{stmt.name}」は形か性質の関数の名前なので、定義し直せません", stmt.line)
                self.define(stmt, env)

    def load_module(self, module: Module) -> Env:
        """読み込んだファイルの定義を登録する(同じファイルは一度だけ)。型と性質はどこからも見える"""
        env = self.loaded.get(module.path)
        if env is None:
            env = self.loaded[module.path] = Env(self.shared)
            env.vars.update((b.name, b) for b in LIB_PRIMITIVES.get(module.path, ()))
            self.load_program(module.program, env)
        return env

    # --- 動作 -------------------------------------------------------------

    def perform(self, v: Any) -> Any:
        """動作を行って結果を返す(動作でない値はそのまま)"""
        while True:
            if isinstance(v, Action):
                if v.upos:  # ライブラリの関数が作った動作: その関数を呼んだ場所
                    old, CALL_STATE.pos = call_pos(), v.upos
                    try:
                        v = v.perform(self)
                    finally:
                        CALL_STATE.pos = old
                else:
                    v = v.perform(self)
                if not isinstance(v, ACTION_TYPES):
                    return v
                continue  # 「してから」の続きが返した動作も続けて行う
            if isinstance(v, Pure):
                return v.value
            return v

    def monad_impl(self, m: Any) -> dict | None:
        if isinstance(m, Record):
            return self.impls.get((MONAD, m.type_name))
        return None

    def is_monadic(self, v: Any) -> bool:
        return isinstance(v, ACTION_TYPES + (tuple,)) or self.monad_impl(v) is not None

    def coerce(self, r: Any, like: Any, line: int) -> Any:
        """「結果にする」で作った中立の値を、連鎖している相手(like)の型に合わせる"""
        if not isinstance(r, Pure):
            return r
        if isinstance(like, tuple):
            return (r.value,)
        fns = self.monad_impl(like)
        if fns is not None and UNIT in fns:
            return self.call(fns[UNIT], {WO: r.value}, line)
        return r

    def chain(self, m: Any, f: Any, line: int) -> Any:
        """m を行い(取り出し)、その結果を f(Python の関数)に渡す。モナドのバインド"""
        if isinstance(m, Pure):
            return f(m.value)
        if isinstance(m, Action):
            # 続きが返した動作は perform のループが続けて行う(入れ子にしないので、終わらない手順でもスタックが伸びない)
            return Action(m.name, lambda it: f(it.perform(m)))
        if isinstance(m, tuple):
            out: tuple = ()
            for x in m:
                r = self.coerce(f(x), m, line)
                if not isinstance(r, tuple):
                    raise SuruError(f"リストを連鎖するときは、続きもリストを返す必要があります(「{self.format(r)}」が返りました)", line)
                out += r
            return out
        fns = self.monad_impl(m)
        if fns is None:
            raise SuruError(f"「{self.format(m)}」は動作ではありません(性質「{MONAD}」を持っていません)", line)
        k = Builtin("続き", [(WO, True)], lambda it, a, l: it.coerce(f(a[WO]), m, line))
        return self.call(self.shared.vars[BIND], {WO: m, "で": k}, line)

    def fmap(self, m: Any, f: Any, line: int) -> Any:
        """m の結果に f を適用したもの(写像)"""
        if isinstance(m, Pure):
            return Pure(f(m.value))
        if isinstance(m, Action):
            return Action(m.name, lambda it: f(it.perform(m)))
        if isinstance(m, tuple):
            return tuple(f(x) for x in m)
        if isinstance(m, Record) and (MAPPABLE, m.type_name) in self.impls:
            k = Builtin("関数", [(WO, True)], lambda it, a, l: f(a[WO]))
            return self.call(self.shared.vars[MAP], {WO: m, "で": k}, line)
        if self.monad_impl(m) is not None:
            return self.chain(m, lambda v: Pure(f(v)), line)
        raise SuruError(f"「{self.format(m)}」は性質「{MAPPABLE}」を持っていません(「の 結果」が使えません)", line)

    def run_do(self, stmts: list, i: int, env: Env, line: int) -> Any:
        """手順の i 番目からを行う。「した 結果」は連鎖に、途中の文は「それから」に置きかえる"""
        s = stmts[i]
        runs = [r for r in collect_runs(s, []) if not self._has(env, run_key(r))]
        if runs and runs[0].unwrap:
            r = runs[0]
            m = self.eval(r.call, env)

            def k_unwrap(v: Any) -> Any:
                ok, x = unwrap_value(v, r.call, r.line)
                if not ok:
                    return Pure(add_trace(x, r))  # 手順はここで終わり、失敗(無)を結果にする
                local = Env(env)
                local.vars[run_key(r)] = x
                return self.run_do(stmts, i, local, line)

            if isinstance(m, ACTION_TYPES):
                return self.chain(m, k_unwrap, r.line)
            return k_unwrap(m)
        if runs:
            r = runs[0]
            m = self.eval(r.call, env)
            if not self.is_monadic(m):
                raise SuruError(f"「{r.call.name[:-len(SURU)]}した 結果」: 「{self.format(m)}」は動作ではありません", r.line)

            def k(v: Any) -> Any:
                local = Env(env)
                local.vars[run_key(r)] = v
                return self.run_do(stmts, i, local, line)

            return self.chain(m, k, r.line)
        if isinstance(s, Define):
            local = Env(env)
            if s.is_function:
                self.define(s, local)
            else:
                local.vars[s.name] = self.eval(s.body, local)
            return self.run_do(stmts, i + 1, local, line)
        v = self.eval(s, env)
        if i == len(stmts) - 1:
            return v
        if not self.is_monadic(v):
            raise SuruError(f"手順の途中の文の値「{self.format(v)}」は動作ではありません", getattr(s, "line", line))
        return self.chain(v, lambda _: self.run_do(stmts, i + 1, env, line), line)

    @staticmethod
    def _has(env: Env, key: str) -> bool:
        e: Env | None = env
        while e is not None:
            if key in e.vars:
                return True
            e = e.parent
        return False

    def run_text(self, source: str) -> list[str]:
        """実行して、トップレベルの式の値を表示用の文字列で返す"""
        return [self.format(v) for v in self.run(source)]

    # --- 型と性質の登録 ---------------------------------------------------

    def register_type(self, td: TypeDef) -> None:
        for c, fields in td.ctors:
            if not fields:
                if c in self.shared.vars:
                    raise SuruError(f"形「{c}」は既に別の名前として使われています", td.line)
                self.shared.vars[c] = Record(c, td.name, (), ())
                self.fixed.add(c)

    def register_trait(self, decl: TraitDecl, env: Env | None = None) -> None:
        env = env or self.globals
        if decl.name in self.traits:
            raise SuruError(f"性質「{decl.name}」は既に定義されています", decl.line)
        methods: dict[str, tuple] = {}
        members = [(n, ps, None) for n, ps in decl.sigs] + [(d.name, d.params, d) for d in decl.defaults]
        for fname, params, d in members:
            if fname in methods:
                raise SuruError(f"性質「{decl.name}」の中で「{fname}」が2回書かれています", decl.line)
            if fname in self.shared.vars or fname in env.vars:
                raise SuruError(f"「{fname}」は既に使われている名前なので、性質の関数にできません", decl.line)
            default = Function(fname, d.params, d.body, env, in_library(d.line)) if d else None
            methods[fname] = (params, default)
        self.traits[decl.name] = methods
        for fname, (params, _) in methods.items():
            self.shared.vars[fname] = TraitMethod(fname, decl.name, params)
            self.fixed.add(fname)

    def register_impl(self, impl: TraitImpl, env: Env | None = None) -> None:
        env = env or self.globals
        trait = self.traits.get(impl.trait)
        if trait is None:
            raise SuruError(f"「{impl.trait}」という性質は定義されていません", impl.line)
        if impl.type_name not in self.ctx.types and impl.type_name not in BUILTIN_TYPES:
            raise SuruError(f"「{impl.type_name}」という型は定義されていません", impl.line)
        key = (impl.trait, impl.type_name)
        if key in self.impls:
            raise SuruError(f"「{impl.type_name} は {impl.trait}」が2回書かれています", impl.line)
        fns: dict[str, Function] = {}
        for d in impl.defs:
            if d.name not in trait:
                raise SuruError(f"「{d.name}」は性質「{impl.trait}」の関数ではありません", d.line)
            if d.name in fns:
                raise SuruError(f"「{d.name}」が2回定義されています", d.line)
            want = sorted(p for p, _ in trait[d.name][0])
            if sorted(p for p, _ in d.params) != want:
                raise SuruError(
                    f"「{d.name}」の助詞が性質「{impl.trait}」での宣言と違います(使う助詞: {'・'.join(want)})", d.line
                )
            fns[d.name] = Function(d.name, d.params, d.body, env, in_library(d.line))
        for fname, (_, default) in trait.items():
            if fname not in fns and default is None:
                raise SuruError(f"「{impl.type_name}」は性質「{impl.trait}」の「{fname}」を定義していません", impl.line)
        self.impls[key] = fns

    def dispatch(self, m: TraitMethod, args: dict, line: int) -> Any:
        """「を」の値(「を」を「a と b」で分解するなら最初の要素)の型で実装を選ぶ"""
        part, pat = next(((p, pat) for p, pat in m.params if p == WO), m.params[0])
        v = args[part]
        if not isinstance(pat, str) and isinstance(v, tuple) and v:
            v = v[0]
        tname = type_name_of(v)
        fns = self.impls.get((m.trait, tname))
        if fns is None:
            if m.trait == SHOWABLE:
                return self.format(args[part])
            raise SuruError(f"「{tname}」は性質「{m.trait}」を持っていません(「{m.name}」が使えません)", line)
        fn = fns.get(m.name) or self.traits[m.trait][m.name][1]
        return self.call(fn, args, line)

    def format(self, v: Any, nested: bool = False) -> str:
        """表示用の文字列。性質「表示可能」が実装されていれば「文字列化する」を使う"""
        fns = self.impls.get((SHOWABLE, type_name_of(v)))
        if fns is not None:
            s = self.call(fns[TO_STRING], {WO: v}, None)
            return s if isinstance(s, str) else format_value(s)
        return format_value(v, nested, lambda x: self.format(x, True))

    # --- パターンマッチ ---------------------------------------------------

    def match(self, pat: Any, v: Any, env: Env) -> bool:
        if isinstance(pat, PBind):
            env.vars[pat.name] = v
            return True
        if isinstance(pat, PValue):
            return self.eval(pat.expr, env) == v
        if isinstance(pat, PSeq):
            if not isinstance(v, tuple) or len(v) != len(pat.items):
                return False
            return all(self.match(p, x, env) for p, x in zip(pat.items, v))
        if isinstance(pat, PCtor):
            if not isinstance(v, Record) or v.ctor != pat.ctor:
                return False
            return all(self.match(p, x, env) for p, x in zip(pat.items, v.values))
        if isinstance(pat, PNamed):
            if pat.ctor is not None and (not isinstance(v, Record) or v.ctor != pat.ctor):
                return False
            for fname, p in pat.fields:
                if isinstance(v, Record) and fname in v.fields:
                    x = v.get(fname)
                elif isinstance(v, tuple) and v and fname in ("先頭", "残り"):
                    x = v[0] if fname == "先頭" else v[1:]
                else:
                    return False
                if not self.match(p, x, env):
                    return False
            return True
        raise SuruError(f"分からないパターン {pat!r}")

    def make_record(self, ctor: str, values: list, line: int) -> Record:
        type_name, fields = self.ctx.ctors[ctor]
        if len(values) == 1 and len(fields) >= 2 and isinstance(values[0], tuple) and len(values[0]) == len(fields):
            values = list(values[0])  # 「（3 と 4） の 点」
        if len(values) != len(fields):
            raise SuruError(f"「{ctor}」には{len(fields)}個の値が必要です(渡されたのは{len(values)}個)", line)
        return Record(ctor, type_name, tuple(fields), tuple(values))

    def truth(self, node: Any, env: Env, what: str) -> bool:
        v = self.eval(node, env)
        if not isinstance(v, bool):
            raise SuruError(f"「{what}」の条件は 真 か 偽 でなければなりません(「{self.format(v)}」でした)", getattr(node, "line", None))
        return v

    def define(self, d: Define, env: Env) -> None:
        if isinstance(d.body, Extern):
            env.vars[d.name] = extern_builtin(d)
        elif d.is_function:
            env.vars[d.name] = Function(d.name, d.params, d.body, env, in_library(d.line))
        else:
            env.vars[d.name] = Lazy(d.body, env)

    def force(self, v: Any) -> Any:
        """値の定義(Lazy)なら、初めて使うときに計算する。関数として呼ぶときも同じ(#141)"""
        if isinstance(v, Lazy):
            if not v.done:
                v.value, v.done = self.eval(v.expr, v.env), True
            return v.value
        return v

    def eval(self, node: Any, env: Env) -> Any:
        f = visit_method(type(self), "eval_", node)
        if f is None:
            raise SuruError(f"評価できない構文 {node!r}")
        return f(self, node, env)

    def eval_Num(self, node: Num, env: Env) -> Any:
        return node.value

    def eval_Str(self, node: Str, env: Env) -> Any:
        return node.value

    def eval_Var(self, node: Var, env: Env) -> Any:
        return self.force(env.lookup(node.name, node.line))

    def eval_ListLit(self, node: ListLit, env: Env) -> Any:
        return tuple(self.eval(i, env) for i in node.items)

    def eval_Prop(self, node: Prop, env: Env) -> Any:
        return get_prop(self.eval(node.target, env), node.name, node.line)

    def eval_Field(self, node: Field, env: Env) -> Any:
        target = self.eval(node.target, env)
        if node.name == RESULT and not isinstance(target, Record) and self.is_monadic(target):
            raise SuruError(
                "「の 結果」は「入力 の 結果 を 数値にする」のように呼び出しの引数に書いてください", node.line
            )
        return get_field(target, node.name, node.line)

    def eval_Chain(self, node: Chain, env: Env) -> Any:
        m = self.eval(node.call, env)
        if not self.is_monadic(m):
            raise SuruError(f"「してから」の前の「{self.format(m)}」は動作ではありません(純粋な値なら「して」を使います)", node.line)

        def k(v: Any) -> Any:
            local = Env(env)
            local.vars[HOLE] = v
            return self.eval(node.cont, local)

        return self.chain(m, k, node.line)

    def eval_Run(self, node: Run, env: Env) -> Any:
        key = run_key(node)
        e: Env | None = env
        while e is not None:
            if key in e.vars:
                return e.vars[key]
            e = e.parent
        if node.unwrap:
            ok, x = unwrap_value(self.eval(node.call, env), node.call, node.line)
            if not ok:
                raise EarlyExit(add_trace(x, node), node.line)
            return x
        raise SuruError(
            "「した 結果」は手順の文の中で使ってください(関数の本体や条件分岐の枝の中では、そこを「手順（…）」で囲みます)",
            node.line,
        )

    def eval_Do(self, node: Do, env: Env) -> Any:
        v = self.run_do(node.statements, 0, Env(env), node.line)
        return v if self.is_monadic(v) else Pure(v)

    def eval_Construct(self, node: Construct, env: Env) -> Any:
        return self.make_record(node.ctor, [self.eval(i, env) for i in node.items], node.line)

    def eval_NamedConstruct(self, node: NamedConstruct, env: Env) -> Any:
        fields = self.ctx.ctors[node.ctor][1]
        given = {f: e for f, e in node.fields}
        for f in given:
            if f not in fields:
                raise SuruError(f"「{node.ctor}」には「{f}」というフィールドがありません", node.line)
        for f in fields:
            if f not in given:
                raise SuruError(f"「{node.ctor}」の「{f}」が書かれていません", node.line)
        return self.make_record(node.ctor, [self.eval(given[f], env) for f in fields], node.line)

    def eval_Update(self, node: Update, env: Env) -> Any:
        target = self.eval(node.target, env)
        values = list(target.values) if isinstance(target, Record) else []
        for f, e in node.fields:
            if not isinstance(target, Record) or f not in target.fields:
                raise SuruError(f"「{format_value(target)}」には「{f}」というフィールドがありません", node.line)
            values[target.fields.index(f)] = self.eval(e, env)
        return Record(target.ctor, target.type_name, target.fields, tuple(values))

    def eval_Match(self, node: Match, env: Env) -> Any:
        v = self.eval(node.subject, env)
        for pat, guard, body in node.cases:
            local = Env(env)
            if self.match(pat, v, local) and (guard is None or self.truth(guard, local, KW_KATSU)):
                return self.eval(body, local)
        if node.default is not None:
            return self.eval(node.default, env)
        if node.fname:
            raise SuruError(f"「{self.format(v)}」は「{node.fname}」のどの定義にも当てはまりません", node.line)
        raise SuruError(f"「{self.format(v)}」はどの場合にも当てはまりません", node.line)

    def eval_Each(self, node: Each, env: Env) -> Any:
        return need_list(self.eval(node.target, env), "「の それぞれ」の前", node.line)

    def eval_Not(self, node: Not, env: Env) -> Any:
        return not self.truth(node.operand, env, DENAI)

    def eval_Neg(self, node: Neg, env: Env) -> Any:
        return -need_num(self.eval(node.operand, env), None)

    def eval_BinOp(self, node: BinOp, env: Env) -> Any:
        if node.op in (KW_KATSU, KW_MATAHA):
            left = self.truth(node.left, env, node.op)
            if left == (node.op == KW_MATAHA):
                return left
            return self.truth(node.right, env, node.op)
        return apply_op(node.op, self.eval(node.left, env), self.eval(node.right, env), node.line)

    def eval_If(self, node: If, env: Env) -> Any:
        cond = self.eval(node.cond, env)
        return self.eval(node.then if cond else node.otherwise, env)

    def eval_Call(self, node: Call, env: Env) -> Any:
        fn = self.force(env.lookup(node.name, node.line))
        args = {}
        lifted = []  # 「入力 の 結果 を …」: 動作の結果に関数を適用する(写像)
        for p, a in node.args.items():
            if isinstance(a, Field) and a.name == RESULT:
                t = self.eval(a.target, env)
                if not (isinstance(t, Record) and RESULT in t.fields):
                    args[p] = t
                    lifted.append(p)
                    continue
            args[p] = self.eval(a, env)
        each = [p for p, a in node.args.items() if isinstance(a, Each)]
        if lifted:
            if each:
                raise SuruError("「の 結果」と「の それぞれ」は1つの呼び出しに一緒に書けません", node.line)
            return self.lift_call(fn, args, lifted, node.line)
        if not each:
            return self.call(fn, args, node.line)
        # 「リスト の それぞれ を 三倍する」: 要素ごとに呼び出す
        lengths = {len(args[p]) for p in each}
        if len(lengths) > 1:
            raise SuruError("「それぞれ」のリストの長さがそろっていません", node.line)
        return tuple(
            self.call(fn, {**args, **{p: args[p][i] for p in each}}, node.line)
            for i in range(lengths.pop())
        )

    def eval_Ref(self, node: Ref, env: Env) -> Any:
        fn = self.force(env.lookup(node.name, node.line))
        if not isinstance(fn, FUNCTION_TYPES):
            raise SuruError(f"「{node.name}」は関数ではありません", node.line)
        if not node.args:
            return fn
        args = {p: self.eval(a, env) for p, a in node.args.items()}
        return self.partial(fn, args, node.line)

    def eval_Lambda(self, node: Lambda, env: Env) -> Any:
        return Function("無名関数", node.params, node.body, env, in_library(node.line))

    def eval_Block(self, node: Block, env: Env) -> Any:
        local = Env(env)
        for s in node.statements:
            if isinstance(s, Define):
                self.define(s, local)
        # 「した 中身」を使う値の定義は、使うときでなく、書いた順にここで計算する
        for s in node.statements:
            if isinstance(s, Define) and not s.is_function and has_pure_unwrap(s.body):
                local.vars[s.name] = self.eval(s.body, local)
        result = None
        for s in node.statements:
            if not isinstance(s, Define):
                result = self.eval(s, local)
        return result

    def lift_call(self, fn: Any, args: dict, lifted: list, line: int) -> Any:
        """「の 結果」の引数が1つなら写像、2つ以上なら前のものから順に連鎖して最後を写像する"""
        p, rest = lifted[0], lifted[1:]
        if not rest:
            return self.fmap(args[p], lambda v: self.call(fn, {**args, p: v}, line), line)
        return self.chain(args[p], lambda v: self.lift_call(fn, {**args, p: v}, rest, line), line)

    def slots_of(self, fn: Any, line: int) -> list[tuple[str, bool]]:
        if not isinstance(fn, FUNCTION_TYPES):
            raise SuruError(f"「{format_value(fn)}」は関数ではありません", line)
        return fn.slots()

    def partial(self, fn: Any, args: dict, line: int) -> Any:
        slots = dict(self.slots_of(fn, line))
        for p in args:
            if p not in slots:
                raise SuruError(f"「{fn.name}」は「{p}」の引数を受け取りません", line)
        if isinstance(fn, Partial):
            return Partial(fn.fn, {**fn.bound, **args})
        return Partial(fn, args)

    def apply(self, fn: Any, values: list, line: int) -> Any:
        """関数の値に、まだ渡していない引数を定義の順に埋めて呼び出す。足りなければ部分適用"""
        slots = self.slots_of(fn, line)
        if len(values) > len(slots):
            raise SuruError(f"「{fn.name}」に渡す値が多すぎます", line)
        args = {p: v for (p, _), v in zip(slots, values)}
        if any(req and p not in args for p, req in slots):
            return self.partial(fn, args, line)
        return self.call(fn, args, line)

    def call(self, fn: Any, args: dict, line: int) -> Any:
        if isinstance(fn, Partial):
            dup = set(fn.bound) & set(args)
            if dup:
                raise SuruError(f"「{fn.name}」の「{dup.pop()}」は既に渡されています", line)
            return self.call(fn.fn, {**fn.bound, **args}, line)
        if not isinstance(fn, (Function, Builtin, TraitMethod)):
            raise SuruError(f"「{format_value(fn)}」は関数ではありません", line)
        slots = fn.slots()
        names = {p for p, _ in slots}
        for p in args:
            if p not in names:
                raise SuruError(f"「{fn.name}」は「{p}」の引数を受け取りません", line)
        for p, req in slots:
            if req and p not in args:
                raise SuruError(f"「{fn.name}」には「{p}」の引数が必要です", line)
        if isinstance(fn, Builtin):
            return fn.fn(self, args, line)
        if isinstance(fn, TraitMethod):
            return self.dispatch(fn, args, line)
        if fn.lib and is_user_pos(line):
            # 自分のプログラムからライブラリの関数を呼ぶ: その中の実行時エラーは、ここの位置で出す(#154)
            old, CALL_STATE.pos = call_pos(), line
            try:
                return self.call_function(fn, args, line)
            finally:
                CALL_STATE.pos = old
        return self.call_function(fn, args, line)

    def call_function(self, fn: Function, args: dict, line: int) -> Any:
        local = Env(fn.closure)
        for p, pat in fn.params:
            bind(local, pat, args[p], p, fn.name, line)
        try:
            result = self.eval(fn.body, local)
        except EarlyExit as e:
            return e.value
        if is_predicate(fn.name) and not isinstance(result, bool):
            raise SuruError(f"述語「{fn.name}」は 真 か 偽 を返す必要があります(「{self.format(result)}」が返りました)", line)
        return result


def call_site() -> str:
    """「呼出場所取得する」: 自分のプログラムからライブラリの関数を呼んでいる場所(「「計算.suru」の6行目 3文字目」。なければ空)"""
    p = call_pos()
    return f"{file_of(p)}{position_text(p)}" if p else ""


def run(source: str) -> list[Any]:
    return Interpreter().run(source)
