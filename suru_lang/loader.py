# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""読み込み: ほかのファイル・kumu のパッケージ・基本を読み込み、準クォートと導出を展開する"""
from __future__ import annotations

import re
import os
from typing import TYPE_CHECKING, Any

from .lexer import T_CALL, T_DO, T_KW, T_LP, T_NUM, T_PART, T_PERIOD, T_RP, T_SEP, T_STR, T_WORD
from .paths import (
    LIB_DIR, PRELUDE_CALLS, PRELUDE_NAME, PRELUDE_NONE, PRELUDE_PATH, PRELUDE_TRY, PRELUDE_TYPES, PRELUDE_WORDS,
    SOURCE_SUFFIX,
)
from .errors import LIBRARY_SRCS, Pos, SOURCES, SuruError, module_error
from .lexer import (
    DERIVE_SUFFIX, KW_EXTERN, KW_IMPORT, KW_IMPORT_POLITE, KW_IMPORT_TE, KW_MAIN_THREAD, KW_PROVISO, KW_TO, KW_TOWA,
    KW_USE, KW_USE_POLITE, KW_WA, Line, MODULE_SEP, QUASI_MAX_DEPTH, QUASI_SUFFIX, Token, WO, is_all_hiragana,
    is_hiragana, is_kw, join_module_names, nosep, split_lines,
)
from .nodes import (
    Define, Export, Extern, ExternLib, FFI_TYPES, Import, Module, ParseContext, Str, TOP_LEVEL_ONLY, TypeDef,
    TypeFun, TypeName, TypeSig, TypeVarName,
)
from .layout import build_layout
from .externs import flatten
from .parser import drop_tests, parse_program, parse_type_all, private_names, try_parse_typedef
from . import errors as _errors
from . import nodes as _nodes

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from .layout import Node
    from .values import Record


def short_type_name(name: str) -> str:
    """表示する型と形の名前: 読み込んだファイルの前置き(「部品内の」)を除く"""
    return name.rpartition(MODULE_SEP)[2]


def _is_lib_path(path: str) -> bool:
    return os.path.dirname(os.path.abspath(path)) == os.path.abspath(LIB_DIR)


def qualify_type_names(nodes: list, ctx: ParseContext) -> None:
    """型と形の名前は、ファイルごとに分ける。読み込んだファイル(lib/ のものを除く)の型「点」は、中では「点」、
    外では「部品内の点」が本当の名前。外でも、ほかのファイルの型とぶつからなければ「点」と書ける。
    字句の名前を本当の名前に置きかえる(ぶつかる名前を前置きなしで書いたらエラー)"""
    own: dict[str, str] = {}
    for n in nodes:
        td = try_parse_typedef(n)
        if td is not None:
            for name in [td.name] + [c for c, _ in td.ctors]:
                own[name] = ctx.qualify + name
    candidates: dict[str, dict] = {}  # 前置きなしの名前 → {本当の名前: それを持つファイルの名前}
    full: dict[str, str] = {}  # 「部品内の点」 → 本当の名前
    for m in ctx.modules.values():
        if m is None:
            continue
        for s in m.program:
            if isinstance(s, TypeDef):
                for canon in [s.name] + [c for c, _ in s.ctors]:
                    name = short_type_name(canon)
                    full[m.name + MODULE_SEP + name] = canon
                    candidates.setdefault(name, {}).setdefault(canon, m.name)
    short = {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1}
    owners = {k: list(v.values()) for k, v in candidates.items() if len(v) > 1}
    if not own and not short and not full:
        return
    # 変数や引数の名前にした語は、2つのファイルにある型の名前でも変数の名前として読む(#105)
    local = _local_names(nodes)

    def fix(tokens: list) -> list:
        out = []
        for t in tokens:
            if t.kind == T_WORD:
                v = t.value
                canon = own.get(v)
                if canon is None and v in owners and v not in local:
                    names = "と".join(f"「{x}」" for x in owners[v])
                    raise SuruError(f"「{v}」は{names}の両方にある型か形の名前です。「{owners[v][0]}{MODULE_SEP}{v}」のように"
                                    "ファイルの名前を付けて書いてください", t.line)
                if canon is None:
                    canon = short.get(v) or full.get(v)
                if canon is not None and (canon != v or MODULE_SEP in canon):
                    t = Token(t.kind, canon, t.line, t.form, t.quoted, t.negated, MODULE_SEP in canon)
            out.append(t)
        return out

    def walk(ns: list) -> None:
        for n in ns:
            n.line.tokens = fix(n.line.tokens)
            walk(inner_nodes(n))

    walk(nodes)


def _local_names(nodes: list) -> set:
    """ファイルの中で変数や引数の名前にした語: 「x とは …」の x と、「s に x を 接続 で 案内する とは …」の
    助詞の前の名前(括弧の外のもの)"""
    names: set = set()

    def visit(ns: list) -> None:
        for n in ns:
            toks = [t for t in n.line.tokens if t.kind != T_SEP]
            if toks and is_kw(toks[0], KW_PROVISO):
                toks = toks[1:]
            depth = 0
            for k, t in enumerate(toks):
                if t.kind == T_LP:
                    depth += 1
                elif t.kind == T_RP:
                    depth -= 1
                elif depth == 0 and is_kw(t, KW_TOWA):
                    head = toks[:k]
                    if len(head) == 1 and head[0].kind == T_WORD:
                        names.add(head[0].value)
                    elif head and head[-1].kind == T_CALL:
                        d = 0
                        for j, h in enumerate(head):
                            d += (h.kind == T_LP) - (h.kind == T_RP)
                            if d == 0 and h.kind == T_WORD and j + 1 < len(head) and head[j + 1].kind == T_PART:
                                names.add(h.value)
                    break
            visit(inner_nodes(n))

    visit(nodes)
    return names


def prelude_line(nodes: list) -> int | None:
    """基本(成否・有無)の名前を書いた最初の行(なければ None。基本.suru そのものなら None)"""
    if any(td is not None and td.name in PRELUDE_TYPES for td in map(try_parse_typedef, nodes)):
        return None
    return _prelude_word_line(nodes)


def _prelude_word_line(nodes: list) -> int | None:
    for n in nodes:
        for k, t in enumerate(n.line.tokens):
            if t.kind in (T_WORD, T_CALL) and not t.quoted and (
                    t.value in PRELUDE_WORDS or t.value in PRELUDE_CALLS
                    or t.value.startswith(PRELUDE_NAME + MODULE_SEP)
                    # 「無」は「… は 無」なら外部の関数の型(C の void)
                    or t.value == PRELUDE_NONE and not (k > 0 and is_kw(n.line.tokens[k - 1], KW_WA))
                    # 「で」のない「試行する」は成否を返す
                    or t.kind == T_CALL and t.value == PRELUDE_TRY
                    and not any(u.kind == T_PART and u.value == "で" for u in n.line.tokens)):
                return n.line.number
        line = _prelude_word_line(inner_nodes(n))
        if line is not None:
            return line
    return None


def load_prelude(ctx: ParseContext, line: int) -> Module:
    """lib/基本.suru を読む(同じフォルダに 基本.suru があっても、いつも同梱のもの)"""
    if PRELUDE_PATH in ctx.modules and ctx.modules[PRELUDE_PATH] is not None:
        return ctx.modules[PRELUDE_PATH]
    LIBRARY_SRCS.add(PRELUDE_PATH)
    return _load_path(PRELUDE_PATH, PRELUDE_NAME, ctx, line, prelude=True)


def module_names(module: Module) -> set:
    """読み込んだファイルの一番外の名前(標準ライブラリなら組み込みも)"""
    names = {s.name for s in module.program if isinstance(s, Define)} - module.private
    names |= {b.name for b in _interp.LIB_PRIMITIVES.get(module.path, ())}
    return names


def check_open_imports(statements: list) -> None:
    """「読み込んで 使う」の2つのファイルに同じ名前があれば、自分で定義していない限りエラー"""
    own = {s.name for s in statements if isinstance(s, Define)}
    seen: dict[str, str] = {}
    for s in statements:
        if isinstance(s, Import) and s.open:
            for name in sorted(module_names(s.module) - own):
                if name in seen and seen[name] != s.module.name:
                    raise SuruError(
                        f"「{name}」は「{seen[name]}」と「{s.module.name}」の両方にあります。"
                        f"「{s.module.name}{MODULE_SEP}{name}」のように前置きを付けて使うか、片方を「{KW_IMPORT}」にしてください",
                        s.line)
                seen[name] = s.module.name


def join_in_nodes(nodes: list, modules: set) -> None:
    for n in nodes:
        n.line.tokens = join_module_names(n.line.tokens, modules)
        join_in_nodes(inner_nodes(n), modules)


def inner_nodes(n: Node) -> list:
    """行の深い行と、行の中の DO の字句の文(「もし … ならば 以下の手順です」+ 深い行 + 「以上」の後に
    「そうでなければ …」が続くとき、close_ijou が手順の文を DO の字句にして行に入れる(#190))"""
    dos = [c for t in n.line.tokens if t.kind == T_DO for c in t.value]
    return dos + n.children if dos else n.children


_QUASI_RECORD: tuple | None = None  # 「--展開」: (調べるファイルの ParseContext, [(頭の行, 以上の行, 展開したソース, 式なら字下げ)])


def expand_source(source: str, base_dir: str, path: str) -> str:
    """「suru --展開」: 準クォートを展開したソース(展開したコードの中の準クォートも展開したもの)"""
    global _QUASI_RECORD
    ctx = ParseContext(base_dir=base_dir, path=path)
    _QUASI_RECORD = (ctx, [])
    try:
        parse_program(source, ctx)
        record = list(_QUASI_RECORD[1])
    finally:
        _QUASI_RECORD = None
    raws = source.splitlines()
    out: list[str] = []
    k = 0
    for start, end, src, indent in sorted(record):
        out.extend(raws[k : start - 1])
        if indent is None:
            out.extend(src.splitlines())
        else:
            head = raws[start - 1]
            out.append(head[: head.find("とは") + 2] if "とは" in head else head)
            pad = " " * (indent + 2)
            out.extend(pad + x if x.strip() else x for x in src.splitlines())
        k = end
    out.extend(raws[k:])
    return "\n".join(out) + "\n"


def has_quasi(nodes: list) -> bool:
    return any(n.line.quasi is not None or n.line.derive is not None or has_quasi(inner_nodes(n)) for n in nodes)


def find_expander(name: str, modules: list, line: int, derive: bool = False) -> tuple:
    """【name】の展開の関数「name展開する」(derive なら導出の関数「name導出する」)を、読み込んだファイルから探す。
    (ファイル, 関数の名前)"""
    fname = name + (DERIVE_SUFFIX if derive else QUASI_SUFFIX)
    kind, arg = ("導出", "型記述") if derive else ("展開", "文字列")
    found = [m for m in modules
             if fname not in m.private and any(isinstance(d, Define) and d.name == fname for d in m.program)]
    if not found:
        raise SuruError(f"【{name}】の{kind}の関数「{fname}」が、読み込んだファイルにありません"
                        f"(「{arg} を {fname} は 文字列 の 成否」を定義したファイルを読み込んでください)", line)
    if len(found) > 1:
        names = "と".join(f"「{m.name}」" for m in found)
        raise SuruError(f"【{name}】の{kind}の関数「{fname}」が{names}の両方にあります", line)
    return found[0], fname


def run_expander(name: str, body: str, modules: list, line: int, cache: dict) -> str:
    """【name】の中身 body を展開の関数に渡し、返した する のソースを返す(インタプリタで動かす)"""
    module, fname = find_expander(name, modules, line)
    it = cache.get("interp")
    if it is None:
        it = cache["interp"] = _interp.Interpreter()
        if "ctx" in cache:
            it.ctx = cache["ctx"].copy()  # 読み込んだファイルの型(成否 など)
    try:
        env = it.load_module(module)
        v = it.perform(it.call(env.vars[fname], {WO: body}, line))
    except SuruError as e:
        raise SuruError(f"【{name}】の展開の関数「{fname}」が止まりました: {e.message}", line) from None
    return quasi_result(name, fname, v, line)


def run_deriver(tname: str, name: str, desc: Record, modules: list, line: int, cache: dict) -> str:
    """「tname は 【name】 を 導出する」: 型の記述 desc を導出の関数に渡し、返した する のソースを返す"""
    module, fname = find_expander(name, modules, line, derive=True)
    it = cache.get("interp")
    if it is None:
        it = cache["interp"] = _interp.Interpreter()
        if "ctx" in cache:
            it.ctx = cache["ctx"].copy()
    try:
        env = it.load_module(module)
        v = it.perform(it.call(env.vars[fname], {WO: desc}, line))
    except SuruError as e:
        raise SuruError(f"【{name}】の導出の関数「{fname}」が止まりました: {e.message}", line) from None
    if isinstance(v, _values.Record) and v.type_name == "成否" and len(v.values) == 1 and isinstance(v.values[0], str):
        if v.ctor == "成功":
            return v.values[0]
        if v.ctor == "失敗":
            raise SuruError(f"【{name}】で「{tname}」を導出できません: {v.values[0]}", line)
    raise SuruError(f"【{name}】の導出の関数「{fname}」は「文字列 の 成否」を返してください", line)


def _type_text(t: Any) -> str:
    """型の書き方(lib/導出.suru の 型式文にする と同じ)"""
    if isinstance(t, TypeVarName):
        return t.name
    if isinstance(t, TypeName):
        if not t.args:
            return t.name
        if len(t.args) == 1:
            a = t.args[0]
            inner = _type_text(a)
            return (f"（{inner}）" if isinstance(a, TypeName) and a.args else inner) + f" の {t.name}"
        return "（" + " と ".join(_type_text(a) for a in t.args) + f"） の {t.name}"
    ps = " ".join(f"{_type_text(pt)} {p}" for p, pt in t.params)
    return f"（{ps} 受け取って {_type_text(t.result)} を 返すこと）"


def _type_form(t: Any) -> Record:
    """型を 型式 の値にする(lib/導出.suru)"""
    if isinstance(t, TypeVarName):
        return _values.Record("名型", "型式", ("型式名", "型式引数"), (t.name, ()))
    if isinstance(t, TypeName):
        return _values.Record("名型", "型式", ("型式名", "型式引数"), (t.name, tuple(_type_form(a) for a in t.args)))
    return _values.Record("他型", "型式", ("型式文",), (_type_text(t),))


def _type_vars_of(t: Any, out: list) -> None:
    if isinstance(t, TypeVarName):
        if t.name not in out:
            out.append(t.name)
    elif isinstance(t, TypeName):
        for a in t.args:
            _type_vars_of(a, out)
    elif isinstance(t, TypeFun):
        for _, pt in t.params:
            _type_vars_of(pt, out)
        _type_vars_of(t.result, out)


def type_description(tname: str, scopes: list, line: int, ctx: "ParseContext | None" = None) -> Record:
    """「tname は 【X】 を 導出する」の tname の型の記述(型記述 の値)。型は同じファイルで定義したもの"""
    pass  # (ほかのモジュールの名前を書きかえる)
    tds = [d for nodes in scopes for n in nodes if n.line.quasi is None and n.line.derive is None
           for d in [try_parse_typedef(n)] if d is not None]
    td = next((d for d in tds if d.name == tname), None)
    if td is None:
        raise SuruError(f"「{tname}」の型の定義がこのファイルにありません(導出できるのは同じファイルで定義した型です)", line)
    if td.field_types is None and any(fs for _, fs in td.ctors):
        raise SuruError(f"「{tname}」のフィールドに型が書かれていないので導出できません"
                        f"(「{tname} とは 番号 は 数 で 名前 は 文字列 の 組」のように書きます)", line)
    # 型の名前を確かめるために、このファイルの型を(まだ集めていないので)ここで集める
    saved = _nodes._CTX
    _nodes._CTX = (ctx or ParseContext()).copy()
    for d in tds:
        _nodes._CTX.types.setdefault(d.name, [c for c, _ in d.ctors])
    try:
        types = {f: parse_type_all(toks, td.line) for f, toks in (td.field_types or {}).items()}
    finally:
        _nodes._CTX = saved
    tvars: list = []
    ctors = []
    for cname, fields in td.ctors:
        fs = []
        for f in fields:
            _type_vars_of(types[f], tvars)
            fs.append(_values.Record("欄記述", "欄記述", ("欄名", "欄型"), (f, _type_form(types[f]))))
        ctors.append(_values.Record("形記述", "形記述", ("形名", "欄群"), (cname, tuple(fs))))
    return _values.Record("型記述", "型記述", ("型名", "型引数", "形群"), (tname, tuple(tvars), tuple(ctors)))


def description_source(r: Any) -> str:
    """型の記述の値を、する の式のソースにする(Go 版が導出の関数を動かすプログラムに書く。ここでは試験で比べる)"""
    if isinstance(r, str):
        return "「" + r + "」"
    if isinstance(r, tuple):
        if not r:
            return "空"
        if len(r) == 1:
            return "（" + description_source(r[0]) + " を 空 に 挿入する）"
        return "（" + " と ".join(description_source(x) for x in r) + "）"
    return "（" + " で ".join(f"{f} は {description_source(v)}" for f, v in zip(r.fields, r.values)) + f" の {r.ctor}）"


def quasi_result(name: str, fname: str, v: Any, line: int) -> str:
    """展開の関数の値(文字列 の 成否)から、する のソースを取り出す。失敗ならエラー"""
    if isinstance(v, _values.Record) and v.type_name == "成否" and len(v.values) == 1:
        msg = v.values[0]
        if v.ctor == "成功" and isinstance(msg, str):
            return msg
        if v.ctor == "失敗" and isinstance(msg, str):
            m = re.match(r"^([0-9]+)行目[:：][ \t　]*(.*)$", msg, re.S)
            if m:  # 「2行目: …」は中身の2行目(頭の行の次から数える)
                raise SuruError(f"【{name}】の{m.group(1)}行目: {m.group(2)}", Pos(int(line) + int(m.group(1))))
            raise SuruError(f"【{name}】: {msg}", line)
    raise SuruError(f"【{name}】の展開の関数「{fname}」は「文字列 の 成否」を返してください", line)


# True なら準クォートと導出を展開しない(文書を作るとき、#252)。展開の関数を動かさない。一番外の「以下は【道】です」と
# 導出の行は除き、「x とは 以下の【SQL】です」は中身の文字列を x の本体にする(x は文書に出る)。
# 展開の中だけで定義される名前は出ない(Go 版の SkipQuasi と同じ)
QUASI_SKIP = False


def _skip_quasi(nodes: list) -> list:
    """QUASI_SKIP のときの expand_quasi"""
    out: list = []
    for n in nodes:
        if n.line.derive is not None:
            continue
        if n.line.quasi is None:
            n.children = _skip_quasi(n.children)
            for t in n.line.tokens:
                if t.kind == T_DO:
                    t.value = _skip_quasi(t.value)
            out.append(n)
            continue
        toks = n.line.tokens
        if len(toks) == 1:
            continue
        line = n.line.number
        n.line = Line(n.line.indent, toks[:-1] + [Token(T_STR, n.line.quasi, line)], line, n.line.closed)
        out.append(n)
    return out


def expand_quasi(nodes: list, modules: list, depth: int = 0, cache: dict | None = None, top: bool = True) -> list:
    """準クォートを、展開の関数が返した する のコードに置きかえる。一番外の「以下は【道】です」は文の並びに、
    「x とは 以下の【SQL】です」は x の式になる。展開したコードの中の準クォートも展開する"""
    if QUASI_SKIP:
        return _skip_quasi(nodes)
    cache = {} if cache is None else cache
    out: list = []
    for n in nodes:
        if n.line.derive is not None:
            out.extend(_expand_derive(n, nodes, modules, depth, cache, top))
            continue
        q = n.line.quasi
        if q is None:
            n.children = expand_quasi(n.children, modules, depth, cache, False)
            for t in n.line.tokens:
                if t.kind == T_DO:
                    t.value = expand_quasi(t.value, modules, depth, cache, False)
            out.append(n)
            continue
        toks = n.line.tokens
        name, line = toks[-1].value, n.line.number
        if depth >= QUASI_MAX_DEPTH:
            raise SuruError(f"【{name}】の展開が深すぎます(展開したコードの中の準クォートが{QUASI_MAX_DEPTH}回続きました)", line)
        if len(toks) == 1 and not top:
            raise SuruError(f"「以下は【{name}】です」は一番外(字下げなし)にだけ書けます", line)
        src = run_expander(name, q, modules, line, cache)
        if depth == 0 and _QUASI_RECORD is not None and cache.get("ctx") is not None and cache["ctx"] is _QUASI_RECORD[0]:
            _QUASI_RECORD[1].append((int(line), n.line.quasi_end, src, None if len(toks) == 1 else n.line.indent))
        made = build_layout(split_lines(src, int(line))) if src.strip() else []
        made = expand_quasi(made, modules, depth + 1, cache, len(toks) == 1)
        if len(toks) == 1:
            for m in made:
                if import_target(m) is not None:
                    raise SuruError(f"【{name}】の展開したコードには、読み込みの文を書けません", line)
            out.extend(made)
            continue
        # 「x とは 以下の【SQL】です」: 展開したものを式として x の定義の本体にする
        head = toks[:-1]
        if len(made) == 1 and not made[0].children:
            n.line = Line(n.line.indent, head + [Token(T_LP, "(", line)] + made[0].line.tokens + [Token(T_RP, ")", line)],
                          line, n.line.closed)
        elif made:
            n.line = Line(n.line.indent, head, line, n.line.closed)
            n.children = _reindent(made, n.line.indent + 2)
        else:
            raise SuruError(f"【{name}】の展開の関数が空のコードを返しました(式の場所には式が要ります)", line)
        out.append(n)
    return out


def _expand_derive(n: Node, scope: list, modules: list, depth: int, cache: dict, top: bool) -> list:
    """「会員 は 【JSON】 と 【表】 を 導出する」を、導出の関数が返した定義にする"""
    tname, line = n.line.tokens[0].value, n.line.number
    names = n.line.derive
    label = "】 と 【".join(names)
    if not top or n.line.indent:
        raise SuruError(f"「{tname} は 【{label}】 を 導出する」は一番外(字下げなし)にだけ書けます", line)
    if depth >= QUASI_MAX_DEPTH:
        raise SuruError(f"【{names[0]}】の展開が深すぎます(展開したコードの中の準クォートが{QUASI_MAX_DEPTH}回続きました)", line)
    desc = type_description(tname, [scope, cache.get("nodes", [])], line, cache.get("ctx"))
    srcs = [run_deriver(tname, x, desc, modules, line, cache) for x in names]
    src = "\n".join(x.rstrip("\n") for x in srcs if x.strip())
    if depth == 0 and _QUASI_RECORD is not None and cache.get("ctx") is not None and cache["ctx"] is _QUASI_RECORD[0]:
        _QUASI_RECORD[1].append((int(line), int(line), src, None))
    made = build_layout(split_lines(src, int(line))) if src.strip() else []
    made = expand_quasi(made, modules, depth + 1, cache, True)
    for m in made:
        if import_target(m) is not None:
            raise SuruError(f"【{names[0]}】の導出したコードには、読み込みの文を書けません", line)
    return made


def _reindent(nodes: list, base: int) -> list:
    """展開した行の字下げを base からにする(字下げの差はそのまま)"""
    if not nodes:
        return nodes
    shift = base - nodes[0].line.indent

    def walk(ns: list) -> None:
        for m in ns:
            m.line.indent += shift
            walk(m.children)

    walk(nodes)
    return nodes


def import_target(node: Node) -> tuple[str, bool] | None:
    """「「数学」 を 読み込む」なら読み込むファイルの名前(「数学」)と、「読み込んで 使う」か"""
    tokens = nosep(flatten(node))
    if tokens and tokens[-1].kind == T_PERIOD:
        tokens = tokens[:-1]
    if not any(is_kw(t, w) for t in tokens for w in (KW_IMPORT, KW_IMPORT_POLITE, KW_IMPORT_TE)):
        return None
    tail = [t.value if t.kind == T_KW else None for t in tokens[2:]]
    if (tail not in ([KW_IMPORT], [KW_IMPORT_POLITE], [KW_IMPORT_TE, KW_USE], [KW_IMPORT_TE, KW_USE_POLITE])
            or tokens[0].kind != T_STR or not (tokens[1].kind == T_PART and tokens[1].value == WO)
            or node.line.indent):
        raise SuruError(f"ファイルは一番外に「「数学」 を {KW_IMPORT}」か「「数学」 を {KW_IMPORT_TE} {KW_USE}」のように書いて読み込みます",
                        tokens[0].line)
    return tokens[0].value, len(tail) == 2


def extern_lib_target(node: Node, ctx: ParseContext) -> ExternLib | None:
    """「外部の「m」 を 読み込む」なら ExternLib"""
    tokens = nosep(flatten(node))
    if tokens and tokens[-1].kind == T_PERIOD:
        tokens = tokens[:-1]
    if not tokens or not (tokens[0].kind == T_WORD and tokens[0].value == KW_EXTERN and not tokens[0].quoted):
        return None
    main_thread = len(tokens) == 5 and tokens[3].kind == T_WORD and tokens[3].value == KW_MAIN_THREAD and not tokens[3].quoted
    if main_thread:
        tokens = tokens[:3] + tokens[4:]
    if (len(tokens) != 4 or tokens[1].kind != T_STR or not (tokens[2].kind == T_PART and tokens[2].value == WO)
            or not (is_kw(tokens[3], KW_IMPORT) or is_kw(tokens[3], KW_IMPORT_POLITE)) or node.line.indent):
        raise SuruError(f"外部のライブラリは一番外に「{KW_EXTERN}「m」 を {KW_IMPORT}」"
                        f"(主スレッドで呼ぶなら「{KW_EXTERN}「m」 を {KW_MAIN_THREAD} {KW_IMPORT}」)のように書いて読み込みます", tokens[0].line)
    name = tokens[1].value
    if not name:
        raise SuruError("外部のライブラリの名前が空です", tokens[0].line)
    path = name
    if "/" in name or name.endswith((".so", ".dylib")):
        path = os.path.abspath(os.path.join(ctx.base_dir, name))
    return ExternLib(name, path, tokens[0].line, main_thread)


C_STRUCT_FFI = "struct:"  # 外部の関数の引数・値の、値で渡す C構造体(「struct:時間」、#241)


def _ffi_type(te: Any, sig: TypeSig, what: str, ext: "Extern | None" = None) -> str:
    result = what == "値"
    names = [n for n, t in FFI_TYPES.items() if t != ("bytes" if result else "void")]
    if isinstance(te, TypeName) and not te.args and te.name in names:
        return FFI_TYPES[te.name]
    if isinstance(te, TypeName) and not te.args and te.name in _nodes._CTX.c_structs and ext is not None:
        _collect_c_struct(te.name, ext.structs)
        return C_STRUCT_FFI + te.name
    raise SuruError(f"外部の関数「{sig.name}」の{what}には {'・'.join(names)} のどれかの型か、C構造体の型を書いてください", sig.line)


def _collect_c_struct(name: str, out: dict) -> None:
    """C構造体 name と、その中の入れ子の C構造体の並びを out に入れる"""
    if name in out:
        return
    out[name] = list(_nodes._CTX.c_structs[name])
    for _, t in out[name]:
        if t in _nodes._CTX.c_structs:
            _collect_c_struct(t, out)


def parse_extern_args(inner: list, lp: Token) -> list:
    """「（a と 0 と b）」の中: 引数の名前か整数を「と」でつないだもの"""
    def bad(t: Token) -> SuruError:
        return SuruError("外部の関数の引数の並びには、引数の名前か整数を「と」でつないで書きます(「（a と 0 と b）」)", t.line)
    if not inner:
        raise bad(lp)
    out: list = []
    for i, t in enumerate(inner):
        if i % 2 == 1:
            if not (t.kind == T_KW and t.value == KW_TO) or i == len(inner) - 1:
                raise bad(t)
            continue
        if t.kind == T_WORD and not t.quoted and t.value != KW_EXTERN:
            out.append(("名前", t.value, t.line))
        elif t.kind == T_NUM and type(t.value) is int and _b_ffi.INT64_MIN <= t.value <= _b_ffi.INT64_MAX:
            out.append(("定数", t.value, t.line))
        else:
            raise bad(t)
    return out


def attach_externs(statements: list) -> None:
    """外部の関数の定義に、同じファイルのライブラリと型の宣言(C の型)を付ける"""
    libs = [s.path for s in statements if isinstance(s, ExternLib)]
    main_thread = any(s.main_thread for s in statements if isinstance(s, ExternLib))
    sigs = {s.name: s for s in statements if isinstance(s, TypeSig)}
    seen: dict[str, str] = {}
    for d in statements:
        if not (isinstance(d, Define) and isinstance(d.body, Extern)):
            continue
        ext = d.body
        sig = sigs.get(d.name)
        if not d.is_function or sig is None or sig.params is None:
            raise SuruError(f"外部の関数「{d.name}」には型の宣言が必要です(「小数 を 余弦にする は 小数」のように書きます)", d.line)
        types = dict(sig.params)
        if sorted(types) != sorted(p for p, _ in d.params):
            raise SuruError(f"「{d.name}」の型の宣言の助詞が定義の助詞と違います", d.line)
        for p, pat in d.params:
            if not isinstance(pat, str):
                raise SuruError(f"外部の関数「{d.name}」の引数は名前だけで書いてください", d.line)
        ext.params = [_ffi_type(types[p], sig, f"「{p}」", ext) for p, _ in d.params]
        if ext.cargs:
            names = [x for _, x in d.params]
            cargs = []
            for kind, v, line in ext.cargs:
                if kind == "名前":
                    if v not in names:
                        raise SuruError(f"「{v}」は「{d.name}」の引数ではありません", line)
                    cargs.append(("引数", names.index(v)))
                else:
                    cargs.append(("定数", v))
            for i, x in enumerate(names):
                if ("引数", i) not in cargs:
                    raise SuruError(f"外部の関数「{d.name}」の引数「{x}」を C に渡していません(「（…）」の中に書きます)", d.line)
            ext.cargs = cargs
        if ext.pointer:
            names = [x for _, x in d.params]
            if ext.pointer not in names:
                raise SuruError(f"「外部の（{ext.pointer}）」の「{ext.pointer}」は「{d.name}」の引数ではありません", ext.line)
            if ext.params[names.index(ext.pointer)] != "ptr":
                raise SuruError(f"「外部の（{ext.pointer}）」の「{ext.pointer}」は型の宣言で 番地 にしてください", ext.line)
        result = sig.result
        if isinstance(result, TypeName) and result.name == "動作":
            ext.action = True
            result = result.args[0]
        ext.result = _ffi_type(result, sig, "値", ext)
        ext.libs = libs
        ext.main_thread = main_thread
        if ext.pointer:
            continue
        if ext.symbol in seen:
            raise SuruError(f"外部の関数「{ext.symbol}」が2回定義されています(「{seen[ext.symbol]}」と「{d.name}」)", d.line)
        seen[ext.symbol] = d.name


# 外部に出す C の名前に使えない頭(実行時ライブラリと IR の名前)
EXPORT_RESERVED = ("rt_", "suru_", "gc_")
# 外部に出す関数で、C の値でそのまま渡せる型(無は値だけ)
EXPORT_TYPE_NAMES = ("数", "小数", "単精度", "整数", "真偽", "文字列", "番地", "バイト列", "無")
# 外部に出す関数に使えるリストの型(要素の型 → 型の名前、#208 段階3)。C では番地と長さの2つで渡す
EXPORT_LIST_TYPES = {"数": "list_i64", "小数": "list_f64", "文字列": "list_str"}


def _export_type(te: Any, e: Export, what: str) -> str:
    """出す関数の引数・値の型 → C での渡し方。数などはそのまま、数・小数・文字列のリストとバイト列は番地と長さ、
    ほかの型(組・ほかのリスト・関数など)は中を見ない手札(val)で渡す(#208 段階3)"""
    if isinstance(te, TypeName) and not te.args and te.name in EXPORT_TYPE_NAMES:
        if te.name == "無" and what != "値":
            raise SuruError(f"外部に出す関数「{e.name}」の{what}に 無 は使えません(無 は値だけに書けます)", e.line)
        return FFI_TYPES[te.name]
    if (isinstance(te, TypeName) and te.name == "リスト" and len(te.args) == 1 and isinstance(te.args[0], TypeName)
            and not te.args[0].args and te.args[0].name in EXPORT_LIST_TYPES):
        return EXPORT_LIST_TYPES[te.args[0].name]
    return "val"


def attach_exports(statements: list) -> None:
    """「以下は外部に出す関数です」の行に、同じファイルの型の宣言から C の型を付ける(#208、Go 版の attachExports と同じ)"""
    sigs = {s.name: s for s in statements if isinstance(s, TypeSig)}
    defs = {s.name: s for s in statements if isinstance(s, Define)}
    externs = {s.body.symbol for s in statements if isinstance(s, Define) and isinstance(s.body, Extern)}
    for e in statements:
        if not isinstance(e, Export):
            continue
        sym = e.symbol
        if not sym.isascii() or not (sym[:1].isalpha() or sym[:1] == "_") or not all(c.isalnum() or c == "_" for c in sym):
            raise SuruError(f"「{sym}」は C の名前にできません(英字か「_」で始まり、英字・数字・「_」だけで書きます)", e.line)
        for r in EXPORT_RESERVED:
            if sym.startswith(r):
                raise SuruError(f"C の名前「{sym}」は「{r}」で始まるので使えません(実行時ライブラリの名前とぶつかります)", e.line)
        if sym == "main":
            raise SuruError("C の名前「main」は使えません", e.line)
        if sym in externs:
            raise SuruError(f"C の名前「{sym}」は、このファイルで読み込む外部の関数と同じです", e.line)
        d = defs.get(e.name)
        if d is None:
            raise SuruError(f"「{e.name}」はこのファイルで定義していないので、外部に出せません", e.line)
        if isinstance(d.body, Extern):
            raise SuruError(f"「{e.name}」は外部の関数なので、外部に出せません", e.line)
        sig = sigs.get(e.name)
        if not d.is_function or sig is None or sig.params is None:
            raise SuruError(f"外部に出す関数「{e.name}」には型の宣言が必要です(「数 を 二倍する は 数 を 返す」のように書きます)", e.line)
        types = dict(sig.params)
        e.params = []
        for p, pat in d.params:
            if not isinstance(pat, str):
                raise SuruError(f"外部に出す関数「{e.name}」の引数は名前だけで書いてください", e.line)
            e.params.append(_export_type(types.get(p), e, f"「{p}」"))
        result = sig.result
        if isinstance(result, TypeName) and result.name == "動作":
            e.action = True
            result = result.args[0]
        e.result = _export_type(result, e, "値")


PROJECT_CONFIG = "組" + SOURCE_SUFFIX  # プロジェクトの設定(kumu)
PROJECT_LOCK = "組.lock"  # 依存を固めたファイル(kumu が書く)


def kumu_home() -> str:
    """kumu が取ってきたものを置くフォルダ($KUMU_HOME か ~/.kumu)"""
    return os.environ.get("KUMU_HOME") or os.path.join(os.path.expanduser("~"), ".kumu")


def package_dir(root: str, src: str, version: str) -> str:
    """依存の中身を置くフォルダ(compiler/packages.go の PackageDir と同じ)"""
    if src.startswith(".") or os.path.isabs(src):
        return os.path.normpath(os.path.join(root, src))
    key = src
    if "://" in key:
        scheme, rest = key.split("://", 1)
        key = scheme + "/" + rest.lstrip("/")
    key = key.replace(":", "_")
    if key.endswith(".git"):
        key = key[:-4]
    return os.path.join(kumu_home(), "依存", *key.split("/")[:-1], key.split("/")[-1] + "@" + version)


def find_packages(base_dir: str) -> dict[str, str]:
    """base_dir から上へ 組.suru を探し、隣の 組.lock に書いた依存を返す(名前 → フォルダ)"""
    d = os.path.abspath(base_dir)
    while True:
        if os.path.exists(os.path.join(d, PROJECT_CONFIG)):
            out = {}
            name = _project_name(os.path.join(d, PROJECT_CONFIG))
            if name:  # プロジェクト自身も、組.suru の名前で読み込める(試験/ のファイルから使う)
                out[name] = d
            try:
                with open(os.path.join(d, PROJECT_LOCK), encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except OSError:
                return out
            for line in lines:
                fields = line.split("\t")
                if line and not line.startswith("#") and len(fields) >= 3:
                    out[fields[0]] = package_dir(d, fields[1], fields[2])
            return out
        parent = os.path.dirname(d)
        if parent == d:
            return {}
        d = parent


def _project_name(path: str) -> str:
    """組.suru の「名前 とは 「…」」(読めなければ "")"""
    try:
        with open(path, encoding="utf-8") as f:
            program = parse_program(f.read(), ParseContext())
    except (OSError, SuruError):
        return ""
    for s in program:
        if isinstance(s, Define) and s.name == "名前" and isinstance(s.body, Str):
            return s.body.value
    return ""


def package_path(name: str, ctx: ParseContext, line: int) -> str | None:
    """読み込む名前「X」「X/部品」が依存のものなら、そのファイルのパス"""
    first, _, rest = name.removesuffix(SOURCE_SUFFIX).partition("/")
    folder = (ctx.packages or {}).get(first)
    if folder is None:
        return None
    if not os.path.isdir(folder):
        raise SuruError(f"依存の「{first}」がまだ取ってきてありません(kumu 作る か kumu 取得 で取ってきます)", line)
    return os.path.abspath(os.path.join(folder, *(rest or first).split("/")) + SOURCE_SUFFIX)


def load_module(name: str, ctx: ParseContext, line: int) -> Module:
    """ファイル「name.suru」を読んで解析する。同じファイルは一度だけ読む。
    探す順は、読み込むファイルのフォルダ → プロジェクトの依存 → 標準の lib"""
    if ctx.packages is None:
        ctx.packages = find_packages(ctx.base_dir)
    file = name if name.endswith(SOURCE_SUFFIX) else name + SOURCE_SUFFIX
    path = os.path.abspath(os.path.join(ctx.base_dir, file))
    if path == ctx.path:
        # 「試験/会話帳.suru」の「「会話帳」 を 読み込む」: 自分自身は飛ばして、依存・プロジェクトのフォルダ・標準の lib を探す
        lib = os.path.abspath(os.path.join(LIB_DIR, file))
        pkg = package_path(name, ctx, line)
        found = pkg or _project_file(file, ctx) or (lib if os.path.exists(lib) else None)
        if found is None:
            raise SuruError(f"「{file}」を読み込むと、自分自身を読み込むことになります"
                            "(同じ名前の別のファイルなら、置き場所かファイルの名前を変えてください)", line)
        _mark_library(found, ctx, found == pkg or found == lib)
        return _load_path(found, name, ctx, line)
    searched = not os.path.exists(path)
    if searched:
        path = package_path(name, ctx, line) or os.path.abspath(os.path.join(LIB_DIR, file))
    _mark_library(path, ctx, searched)
    return _load_path(path, name, ctx, line)


def _mark_library(path: str, ctx: ParseContext, searched: bool) -> None:
    """同梱の lib/ のファイル、依存(自分のプロジェクトの外)から見つけたファイル、ライブラリから読み込んだファイルを
    ライブラリとする(#154)。自分のプロジェクトのファイルは、組.suru の名前で読み込んでも自分のプログラム"""
    if _is_lib_path(path) or ctx.path in LIBRARY_SRCS or (searched and not _in_own_project(path, ctx.base_dir)):
        LIBRARY_SRCS.add(path)


def _in_own_project(path: str, base_dir: str) -> bool:
    """path が base_dir を含むプロジェクト(組.suru のあるフォルダ)の中か"""
    d = os.path.abspath(base_dir)
    while not os.path.exists(os.path.join(d, PROJECT_CONFIG)):
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent
    return os.path.abspath(path).startswith(os.path.join(d, ""))


def _project_file(file: str, ctx: ParseContext) -> str | None:
    """プロジェクト(組.suru のあるフォルダ)の一番上にある file。読み込むファイル自身のフォルダは除く"""
    d = os.path.abspath(ctx.base_dir)
    while True:
        if os.path.exists(os.path.join(d, PROJECT_CONFIG)):
            path = os.path.join(d, file)
            return path if d != os.path.abspath(ctx.base_dir) and os.path.exists(path) else None
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def _load_path(path: str, name: str, ctx: ParseContext, line: int, prelude: bool = False) -> Module:
    stem = os.path.splitext(os.path.basename(path))[0]
    if not stem or is_all_hiragana(stem) or any(is_hiragana(c) for c in stem) or any(c in stem for c in " 　「」『』（）()、。"):
        raise SuruError(f"「{stem}」はファイルの名前に使えません(名前と同じく漢字・カタカナ・英字で書いてください)", line)
    if path in ctx.modules:
        if ctx.modules[path] is None:
            raise SuruError(f"「{stem}{SOURCE_SUFFIX}」を読み込むと、自分自身を読み込むことになります", line)
        return ctx.modules[path]
    try:
        with open(path, encoding="utf-8") as f:
            source = f.read()
    except OSError:
        raise SuruError(f"ファイル「{name}{'' if name.endswith(SOURCE_SUFFIX) else SOURCE_SUFFIX}」が見つかりません", line) from None
    ctx.modules[path] = None
    sub = ParseContext(ctx.ctors, ctx.types, os.path.dirname(path), path=path)
    sub.field_types = dict(ctx.field_types)
    sub.c_structs = dict(ctx.c_structs)
    sub.modules = ctx.modules
    sub.packages = ctx.packages
    sub.in_prelude = prelude
    sub.qualify = "" if _is_lib_path(path) else stem + MODULE_SEP
    pass  # (ほかのモジュールの名前を書きかえる)
    saved_src, _errors._POS_SRC = _errors._POS_SRC, path
    SOURCES[path] = source
    try:
        program = drop_tests(parse_program(source, sub))  # 読み込んだファイルの試験と例は使わない(#193)
        for s in program:
            if not isinstance(s, (Define,) + TOP_LEVEL_ONLY):
                raise SuruError("読み込むファイルには定義だけを書いてください", first_line_of(s))
    except SuruError as e:
        raise module_error(e, stem, path, line) from None
    finally:
        _errors._POS_SRC = saved_src
    ctx.ctors.update(sub.ctors)
    ctx.types.update(sub.types)
    ctx.field_types.update(sub.field_types)
    ctx.c_structs.update(sub.c_structs)
    module = Module(stem, path, program, private_names(program), source)
    ctx.modules[path] = module
    return module


def first_line_of(node: Any) -> Any:
    line = getattr(node, "line", None)
    if line:
        return line
    if hasattr(node, "__dataclass_fields__"):
        for f in node.__dataclass_fields__:
            line = first_line_of(getattr(node, f))
            if line:
                return line
    return None


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from . import values as _values
from .builtins import ffi as _b_ffi
from . import interp as _interp
