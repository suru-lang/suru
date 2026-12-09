# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""構文解析: 字句の並びから構文木を作る(式・文・パターン・型・型の定義・性質)"""
from __future__ import annotations

import os
from typing import Any

from .lexer import T_CALL, T_DO, T_KW, T_LP, T_NUM, T_OP, T_PART, T_PERIOD, T_RP, T_SEP, T_STR, T_WORD
from .paths import LIB_DIR, PRELUDE_NAME, PRELUDE_PATH, SOURCE_SUFFIX
from .errors import SuruError
from .lexer import (
    CONTENT, CONTINUATION_KEYWORDS, EACH_LAMBDA_MESSAGE, GA, HOLE, IKA_WORDS, KOTO, KW_DAKE, KW_ELSE, KW_EXAMPLE,
    KW_EXTERN, KW_GA, KW_HENSU, KW_HENSU_POLITE, KW_IF, KW_IJOU, KW_IKA_IO, KW_KA, KW_KATSU, KW_KUMI, KW_LAMBDA,
    KW_MATAHA, KW_NO, KW_PROVISO, KW_RETURN, KW_SEISHITSU, KW_SOREKARA, KW_THEN, KW_TO, KW_TOIU, KW_TOWA, KW_WA,
    Line, MATCH_CALL_MESSAGE, MODULE_SEP, PERIOD, PROPERTIES, PROVISO_INDENT_MESSAGE, RESULT, SHITA, SHITEKARA,
    SURU, TEJUN, TEJUN_IO, TEST_LIB, Token, WO, is_all_hiragana, hiragana_name_error, is_kw, is_part, is_predicate,
    is_test_head, nosep, split_lines, split_sentences, strip_seps, test_head_name,
)
from .nodes import (
    BUILTIN_TYPES, BinOp, Block, Call, Chain, Construct, Define, Do, Each, Export, Extern, ExternLib, Field, If,
    Import, Lambda, ListLit, Match, NamedConstruct, Neg, Not, Num, PBind, PCtor, PNamed, PSeq, PValue, ParseContext,
    Prop, Proviso, Ref, Run, Sequel, Str, TOP_LEVEL_ONLY, TYPE_VAR_NAMES, TraitDecl, TraitImpl, TypeDef, TypeFun,
    TypeName, TypeSig, TypeVarName, Update, VIS_PRIVATE, VIS_PUBLIC, Var, Visibility, is_ctor, is_nullary,
)
from .layout import Node, build_layout
from .externs import KW_EXPORT_MARK, flatten
from . import nodes as _nodes


def merge_piped(args: dict, piped: Any, key: str = WO) -> dict:
    """「して」の結果を「を」(述語なら「が」)に入れる。既にあれば、前に並べてリストにする"""
    args = dict(args)
    if key in args:
        given = args[key]
        items = given.items if isinstance(given, ListLit) else [given]
        args[key] = ListLit([piped] + items)
    else:
        args = {key: piped, **args}
    return args


def to_pattern(node: Any, line: int) -> str | list[str]:
    """引数の名前: 「a」または「a と b」(リストを分解して受け取る)"""
    for v in node.items if isinstance(node, ListLit) else [node]:
        if isinstance(v, Var) and not v.quoted and is_all_hiragana(v.name) and v.name != "それぞれ":
            raise hiragana_name_error(v.name, v.line)
    if isinstance(node, Var):
        return node.name
    if isinstance(node, ListLit) and all(isinstance(i, Var) for i in node.items):
        return [i.name for i in node.items]
    raise SuruError("引数の名前には名前か「名前 と 名前」しか書けません", line)


def check_params(params: list, line: int) -> None:
    seen: set[str] = set()
    for _, pat in params:
        for name in [pat] if isinstance(pat, str) else pat:
            if name in seen:
                raise SuruError(f"引数名「{name}」が重複しています", line)
            seen.add(name)


def pattern_binders(pat: Any) -> list[str]:
    if isinstance(pat, PBind):
        return [pat.name]
    if isinstance(pat, (PCtor, PSeq)):
        return [n for p in pat.items for n in pattern_binders(p)]
    if isinstance(pat, PNamed):
        return [n for _, p in pat.fields for n in pattern_binders(p)]
    return []


def check_pattern(pat: Any, line: int) -> None:
    """パターンの形の数・フィールド名・変数の重複を調べる"""
    names = pattern_binders(pat)
    for n in names:
        if names.count(n) > 1:
            raise SuruError(f"パターンの中で名前「{n}」が2回使われています", line)

    def walk(p: Any) -> None:
        if isinstance(p, PCtor):
            fields = _nodes._CTX.ctors[p.ctor][1]
            if len(p.items) != len(fields):
                raise SuruError(
                    f"「{p.ctor}」のパターンには{len(fields)}個の名前が必要です(書かれているのは{len(p.items)}個)", line
                )
            for q in p.items:
                walk(q)
        elif isinstance(p, PSeq):
            for q in p.items:
                walk(q)
        elif isinstance(p, PNamed):
            for f, q in p.fields:
                if p.ctor is not None and f not in _nodes._CTX.ctors[p.ctor][1]:
                    raise SuruError(f"「{p.ctor}」には「{f}」というフィールドがありません", line)
                walk(q)

    walk(pat)


def check_exhaustive(cases: list, line: int, fname: str = "") -> None:
    """選択肢の型の場合分けで、書かれていない形があればエラーにする"""
    names = set()
    for pat, guard, _ in cases:
        if guard is not None:
            continue  # 条件つきの場合は、形がそろっているかの数に入れない
        if isinstance(pat, PCtor):
            names.add(pat.ctor)
        elif isinstance(pat, PNamed) and pat.ctor:
            names.add(pat.ctor)
        elif isinstance(pat, PValue) and isinstance(pat.expr, Var) and is_nullary(pat.expr.name):
            names.add(pat.expr.name)
        else:
            return
    types = {_nodes._CTX.ctors[n][0] for n in names}
    if len(types) != 1:
        return
    missing = [c for c in _nodes._CTX.types[types.pop()] if c not in names]
    if missing and fname:
        raise SuruError(f"「{fname}」に「{'」「'.join(missing)}」の場合の定義がありません", line)
    if missing:
        raise SuruError(
            f"「{'」「'.join(missing)}」の場合がありません(すべての形を書くか、最後に「そうでなければ …」を書いてください)",
            line,
        )


class ExprParser:
    """1つの式(トークン列)を解析する"""

    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0
        # 場合分けの本体を読んでいる間は、区切り(「、」や行の切れ目)で値を終える
        self.stop_sep = False
        self.in_named = False  # 「横 は 値 …」の値を読んでいる
        self.no_logic = False  # パターンを読んでいる間は「かつ」を条件の始まりとして残す
        self.case_indents: list[list[int]] = []  # 読んでいる場合分けの、場合の行の字下げ(外側から。分からなければ -1)

    def _skip(self, i: int) -> int:
        while i < len(self.tokens) and self.tokens[i].kind == T_SEP:
            i += 1
        return i

    def peek(self, k: int = 0) -> Token | None:
        """区切り(SEP)を飛ばして k 個先のトークン"""
        i = self._skip(self.pos)
        for _ in range(k):
            i = self._skip(i + 1)
        return self.tokens[i] if i < len(self.tokens) else None

    def next(self) -> Token:
        i = self._skip(self.pos)
        if i >= len(self.tokens):
            last = self.tokens[-1].line if self.tokens else None
            raise SuruError("式が途中で終わっています", last)
        self.pos = i + 1
        return self.tokens[i]

    def sep_here(self) -> bool:
        """直前に読んだトークンの後に区切りがあるか"""
        return self.pos < len(self.tokens) and self.tokens[self.pos].kind == T_SEP

    def sep_stop(self) -> bool:
        return self.stop_sep and self.sep_here()

    def last_line(self) -> int | None:
        if not self.tokens:
            return None
        return self.tokens[min(self.pos, len(self.tokens) - 1)].line

    def parse_all(self) -> Any:
        expr = self.expr()
        tok = self.peek()
        if tok is not None:
            if tok.kind == T_RP:
                raise SuruError("対応する「(」のない「)」があります", tok.line)
            if is_kw(tok, KW_IJOU):
                raise SuruError(f"対応する「もし 値 が」の場合分けか「以下の手順です」のない「{KW_IJOU}」があります", tok.line)
            if is_kw(tok, KW_PROVISO) and self.sep_indent(self.pos) >= 0:
                raise SuruError(PROVISO_INDENT_MESSAGE, tok.line)  # 字下げした行の頭の「ただし」
            raise SuruError(f"余分な「{tok.value}」があります", tok.line)
        return expr

    # 式 := もし 式 ならば 式 そうでなければ 式 | パイプライン
    def expr(self) -> Any:
        if is_kw(self.peek(), KW_IF):
            if_tok = self.next()
            start = self.pos
            match = self.match_rest(if_tok.line)
            if match is not None:
                return match
            self.pos = start
            cond = self.expr()
            tok = self.next()
            if not is_kw(tok, KW_THEN):
                if is_kw(tok, KW_GA) and isinstance(cond, Call):
                    raise SuruError(MATCH_CALL_MESSAGE, tok.line)
                raise SuruError("「もし」の後に「ならば」が必要です", tok.line)
            then = self.expr()
            tok = self.next()
            if not is_kw(tok, KW_ELSE):
                raise SuruError("「ならば」の後に「そうでなければ」が必要です", tok.line)
            other = self.expr()
            return If(cond, then, other)
        return self.logic_chain()

    # 述語の呼び出しどうしを「かつ」「または」でつなぐ: n が 正である かつ n が 偶数でない
    def logic_chain(self) -> Any:
        left = self.and_chain()
        while is_kw(self.peek(), KW_MATAHA) and not self.sep_stop() and not self.no_logic:
            tok = self.next()
            left = BinOp(KW_MATAHA, left, self.and_chain(), tok.line)
        return left

    def and_chain(self) -> Any:
        left = self.pipeline()
        while is_kw(self.peek(), KW_KATSU) and not self.sep_stop() and not self.no_logic:
            tok = self.next()
            left = BinOp(KW_KATSU, left, self.pipeline(), tok.line)
        return left

    def call_ahead(self, k: int, stops: tuple) -> bool:
        """k 個先から、次の stops の言葉までに呼び出しがあるか(あれば「かつ」は呼び出しの外でつなぐ)"""
        i = self._skip(self.pos)
        for _ in range(k):
            i = self._skip(i + 1)
        depth = 0
        while i < len(self.tokens):
            t = self.tokens[i]
            if t.kind == T_LP:
                depth += 1
            elif t.kind == T_RP:
                depth -= 1
                if depth < 0:
                    return False
            elif depth == 0:
                if t.kind == T_PERIOD or (t.kind == T_KW and t.value in stops + (KW_THEN, KW_ELSE, KW_TOWA)):
                    return False
                if t.kind == T_SEP and self.stop_sep:
                    return False
                if t.kind == T_CALL:
                    return True
            i += 1
        return False

    # パイプライン := 区間 { 区間 }
    # 区間 := { 値 助詞 } 呼び出し(…して | …する | …すること)
    # 「…して」の結果は次の区間の「を」に入る。
    # 「…してから」の後ろは、前の動作の結果を受け取る続き(バインド)。
    # 「…した 結果」は、その呼び出しを手順の中で行った結果の値。
    def pipeline(self, piped: Any = None, has_piped: bool = False) -> Any:
        while True:
            args: dict = {}
            while True:
                tok = self.peek()
                if tok is None or tok.kind in (T_RP, T_PERIOD) or (tok.kind == T_KW and tok.value in CONTINUATION_KEYWORDS):
                    break
                if tok.kind == T_CALL and tok.form == SHITA:
                    self.next()
                    res = self.peek()
                    if res is None or res.kind != T_WORD or res.value not in (RESULT, CONTENT):
                        raise SuruError(f"「{tok.value[:-len(SURU)]}した」の後には「結果」か「中身」を書いてください", tok.line)
                    self.next()
                    if has_piped:
                        args = merge_piped(args, piped)
                    value: Any = Run(Call(tok.value, args, tok.line), tok.line, res.value == CONTENT)
                    args, piped, has_piped = {}, None, False
                elif tok.kind == T_CALL and tok.form != KOTO:
                    break
                elif tok.kind == T_CALL:  # …すること
                    self.next()
                    if not is_part(self.peek()):
                        # 区間の最後の「こと」は、前に並んだ引数を受け取る(部分適用)
                        if has_piped:
                            args = merge_piped(args, piped, GA if is_predicate(tok.value) else WO)
                        return Ref(tok.value, args, tok.line)
                    # 後ろに助詞が続く「こと」は外側の呼び出しの引数(関数そのもの)
                    value = Ref(tok.value, {}, tok.line)
                elif is_kw(tok, KW_LAMBDA):
                    self.next()
                    if has_piped:
                        raise SuruError("「して」の後に「受け取って」は書けません", tok.line)
                    value = self.lambda_rest(args, tok.line)
                    args = {}
                else:
                    value = self.list_expr()
                part = self.peek()
                if is_kw(part, KW_GA) and self.predicate_ahead(1):
                    # 「n が 偶数である」: 述語の前の「が」は主語の助詞
                    part = Token(T_PART, GA, part.line)
                if is_part(part):
                    if part.value == WO and is_kw(self.peek(1), KW_RETURN):
                        # 「… を 返すこと」: 無名関数の本体の終わり
                        if args or has_piped:
                            raise SuruError("「返すこと」の前には値を1つだけ書いてください", part.line)
                        return value
                    self.next()
                    if part.value in args:
                        raise SuruError(f"助詞「{part.value}」が1つの呼び出しで2回使われています", part.line)
                    args[part.value] = value
                    continue
                # 助詞の付かない値
                if args or has_piped:
                    line = part.line if part else self.last_line()
                    if isinstance(value, Lambda) and any(isinstance(v, Each) for v in args.values()):
                        raise SuruError(EACH_LAMBDA_MESSAGE, line)
                    raise SuruError("値の後に助詞(を・に・で・から・へ・より)か「…する」が必要です", line)
                return value
            tok = self.peek()
            if tok is None or tok.kind != T_CALL:
                line = tok.line if tok else self.last_line()
                if has_piped:
                    raise SuruError("「して」の後は「…する」で終わる必要があります", line)
                if args:
                    raise SuruError("助詞の後に「…する」が必要です", line)
                raise SuruError("式がありません", line)
            self.next()
            if has_piped:
                args = merge_piped(args, piped, GA if is_predicate(tok.value) else WO)
            piped = Call(tok.value, args, tok.line)
            has_piped = True
            if tok.form == SURU:
                return Not(piped, tok.line) if tok.negated else piped
            if tok.form == SHITEKARA:
                # 残りは前の動作の結果を「を」に受け取る続き
                cont = self.pipeline(Var(HOLE, tok.line), True)
                return Chain(piped, cont, tok.line)
            if tok.form == SHITA:
                raise SuruError("「した」の後には「結果」か「中身」を書いてください", tok.line)

    # --- パターンマッチ ---------------------------------------------------
    # もし 値 が パターン ならば 式 { 区切り パターン ならば 式 } [ そうでなければ 式 ]
    def sep_indent(self, i: int) -> int:
        """i から続く区切りのうち、行の切れ目の区切りの字下げ(なければ -1)"""
        d = -1
        while i < len(self.tokens) and self.tokens[i].kind == T_SEP:
            if isinstance(self.tokens[i].value, int):
                d = self.tokens[i].value
            i += 1
        return d

    def outer_case_here(self, mine: int) -> bool:
        """次が、外側の場合分けの場合と同じか浅い字下げの行か(この場合分けより浅いときだけ)"""
        d = self.sep_indent(self.pos)
        if d < 0 or mine < 0 or d >= mine:
            return False
        return any(0 <= o[0] and d <= o[0] for o in self.case_indents[:-1])

    def match_rest(self, line: int) -> Match | None:
        """「もし」の後が「値 が パターン ならば」なら場合分けとして読む。違えば None"""
        try:
            items = [self.additive()]
            while is_kw(self.peek(), KW_TO):
                self.next()
                items.append(self.additive())
            subject = items[0] if len(items) == 1 else ListLit(items)
            if is_kw(self.peek(), KW_NO) and is_ctor(self.peek(1)):
                no = self.next()
                subject = Construct(self.next().value, items, no.line)
            if not is_kw(self.peek(), KW_GA):
                return None
            self.next()
            first_pat = self.pos
            pat = self.pattern()
            guard = self.guard()
        except SuruError:
            return None
        if not is_kw(self.peek(), KW_THEN):
            return None
        cases: list = []
        default = None
        here = [self.sep_indent(first_pat)]
        self.case_indents.append(here)
        try:
            while True:
                check_pattern(pat, self.peek().line)
                self.next()  # ならば
                cases.append((pat, guard, self.case_body()))
                tok = self.peek()
                if is_kw(tok, KW_IJOU):
                    self.next()  # 「以上」: この場合分けを閉じる
                    break
                if self.outer_case_here(here[0]):
                    break  # 外側の場合分けの字下げの行: この場合分けはここまで
                if is_kw(tok, KW_ELSE):
                    self.next()
                    default = self.case_body()
                    if is_kw(self.peek(), KW_IJOU):
                        self.next()
                    break
                if tok is None or tok.kind in (T_RP, T_PERIOD) or not self.sep_here():
                    break
                if here[0] < 0:
                    here[0] = self.sep_indent(self.pos)
                pat = self.pattern()
                guard = self.guard()
                tok = self.peek()
                if not is_kw(tok, KW_THEN):
                    raise SuruError("場合の後に「ならば」が必要です", tok.line if tok else self.last_line())
        finally:
            self.case_indents.pop()
        if default is None:
            check_exhaustive(cases, line)
        return Match(subject, cases, default, line)

    def case_body(self) -> Any:
        save = self.stop_sep
        self.stop_sep = True
        try:
            return self.expr()
        finally:
            self.stop_sep = save

    def _compares_at(self, k: int) -> bool:
        t = self.peek(k)
        return is_kw(t, KW_GA) or (t is not None and t.kind == T_OP and t.value in ("==", "!=", "<", ">", "<=", ">="))

    def at_named(self) -> bool:
        t0, t1 = self.peek(), self.peek(1)
        return t0 is not None and t0.kind == T_WORD and is_kw(t1, KW_WA)

    def pattern(self) -> Any:
        if self.at_named():
            return self.named_pattern()
        p = self.try_ctor_pattern()
        if p is not None:
            return p
        save = self.no_logic
        self.no_logic = True
        try:
            return PValue(self.list_expr())
        finally:
            self.no_logic = save

    def guard(self) -> Any:
        """パターンの後の「かつ 条件」。なければ None"""
        if not is_kw(self.peek(), KW_KATSU):
            return None
        self.next()
        save = self.no_logic
        self.no_logic = False
        try:
            return self.logic_chain()
        finally:
            self.no_logic = save

    def param_pattern(self) -> Any:
        """場合ごとの関数定義の引数のパターン。名前だけなら新しい変数、「a と b」は要素ごと"""
        if self.at_named():
            return self.named_pattern()
        p = self.try_ctor_pattern()
        if p is not None:
            return p
        items = [self.pattern_item()]
        while is_kw(self.peek(), KW_TO):
            self.next()
            items.append(self.pattern_item())
        return items[0] if len(items) == 1 else PSeq(items)

    def try_ctor_pattern(self) -> Any:
        """「x と y の 点」「赤」。形の名前で終わらなければ None(位置は戻す)"""
        start = self.pos
        try:
            items = [self.pattern_item()]
            while is_kw(self.peek(), KW_TO):
                self.next()
                items.append(self.pattern_item())
        except SuruError:
            self.pos = start
            return None
        if (is_kw(self.peek(), KW_NO) or is_kw(self.peek(), KW_TOIU)) and is_ctor(self.peek(1)):
            # 「s の JSON文字列」「s という JSON文字列」(パターンでは「という」も書ける)
            no = self.next()
            return PCtor(self.next().value, items, no.line)
        if len(items) == 1 and isinstance(items[0], PCtor):
            return items[0]
        self.pos = start
        return None

    def pattern_item(self) -> Any:
        tok = self.next()
        if tok.kind == T_WORD:
            if is_nullary(tok.value):
                return PCtor(tok.value, [], tok.line)
            if not tok.quoted and is_all_hiragana(tok.value):
                raise hiragana_name_error(tok.value, tok.line)
            return PBind(tok.value)
        if tok.kind in (T_NUM, T_STR):
            return PValue(Num(tok.value) if tok.kind == T_NUM else Str(tok.value))
        if tok.kind == T_OP and tok.value == "-" and self.peek() is not None and self.peek().kind == T_NUM:
            return PValue(Num(-self.next().value))
        if tok.kind == T_LP:
            save = self.stop_sep
            self.stop_sep = False
            inner = self.pattern()
            self.stop_sep = save
            close = self.next()
            if close.kind != T_RP:
                raise SuruError("「)」が必要です", close.line)
            return inner
        raise SuruError(f"パターンに「{tok.value}」は書けません", tok.line)

    def named_pattern(self) -> PNamed:
        line = self.peek().line
        fields = []
        while True:
            name = self.next()
            self.next()  # は
            if any(f == name.value for f, _ in fields):
                raise SuruError(f"「{name.value}」が2回書かれています", name.line)
            fields.append((name.value, self.pattern_item()))
            if self.named_continues():
                self.next()
                continue
            break
        ctor = None
        if (is_kw(self.peek(), KW_NO) or is_kw(self.peek(), KW_TOIU)) and is_ctor(self.peek(1)):
            self.next()
            ctor = self.next().value
        return PNamed(fields, ctor, line)

    def named_continues(self) -> bool:
        """「横 は 3 で 縦 は …」の「で」の後に「名前 は」が続くか"""
        t2 = self.peek(2)
        return is_part(self.peek(), "で") and self.peek(1) is not None and self.peek(1).kind == T_WORD and is_kw(t2, KW_WA)

    # --- 組を作る ---------------------------------------------------------
    def named_construct(self) -> Any:
        """「横 は 3 で 縦 は 4 の 点」/「横 は 10 の p」(更新)"""
        line = self.peek().line
        fields: list = []
        while True:
            name = self.next()
            self.next()  # は
            if any(f == name.value for f, _ in fields):
                raise SuruError(f"「{name.value}」が2回書かれています", name.line)
            self.in_named = True
            try:
                value = self.comparison()
            finally:
                self.in_named = False
            if is_kw(self.peek(), KW_DAKE) and not self.sep_stop():
                self.next()
                value = ListLit([value])  # 「誤群 は 404 だけ で …」
            fields.append((name.value, value))
            if self.named_continues():
                self.next()
                continue
            break
        last_name, last = fields[-1]
        if not is_kw(self.peek(), KW_NO) and isinstance(last, Field):
            # 「横 は 10 の p」: 最後の「の p」は更新する組
            fields[-1] = (last_name, last.target)
            return Update(Var(last.name, last.line), fields, line)
        if not is_kw(self.peek(), KW_NO):
            raise SuruError("「名前 は 値」の後に「の 型名」が必要です(例: 横 は 3 で 縦 は 4 の 点)", line)
        self.next()
        tok = self.peek()
        if is_ctor(tok):
            self.next()
            return NamedConstruct(tok.value, fields, line)
        return Update(self.atom(), fields, line)

    def lambda_rest(self, args: dict, line: int) -> Lambda:
        """「x を 受け取って 本体 を 返すこと」の「受け取って」より後ろ"""
        params = [(p, to_pattern(node, line)) for p, node in args.items()]
        check_params(params, line)
        body = self.expr()
        tok = self.peek()
        if tok is None:
            raise SuruError("「受け取って」の後は「… を 返すこと」で終わる必要があります", self.last_line())
        self.next()
        if not is_part(tok, WO) or not is_kw(self.peek(), KW_RETURN):
            raise SuruError("「受け取って」の後は「… を 返すこと」で終わる必要があります", tok.line)
        self.next()
        return Lambda(params, body, line)

    # 値 := 比較 { と 比較 }  (2つ以上ならリスト)、比較 だけ(要素が1つのリスト)
    # 「… の 型名」は、と で並べた値の全体にかかる: 3 と 4 の 点 → （3 と 4） の 点
    def list_expr(self) -> Any:
        if self.at_named():
            return self.named_construct()
        items = [self.logic()]
        while is_kw(self.peek(), KW_TO) and not self.sep_stop():
            self.next()
            items.append(self.logic())
        if is_kw(self.peek(), KW_DAKE) and not self.sep_stop():
            tok = self.next()
            if len(items) > 1:
                raise SuruError("「だけ」は値1つの後に書きます(「404 だけ」は要素が1つのリスト)。2つ以上なら「と」で並べるだけで書けます", tok.line)
            return ListLit(items)
        if is_kw(self.peek(), KW_NO) and is_ctor(self.peek(1)) and not self.sep_stop():
            no = self.next()
            node = Construct(self.next().value, items, no.line)
            if is_kw(self.peek(), KW_TO):
                raise SuruError(
                    "組を「と」で並べるときは、（1 と 2 の 点） と （3 と 4 の 点） のように括弧で囲んでください",
                    no.line,
                )
            return node
        return items[0] if len(items) == 1 else ListLit(items)

    # 論理 := 論理積 { または 論理積 }、論理積 := 比較 { かつ 比較 }
    def logic(self) -> Any:
        left = self.conjunction()
        while is_kw(self.peek(), KW_MATAHA) and not self.sep_stop() and not self.no_logic \
                and not self.call_ahead(1, (KW_MATAHA,)):
            tok = self.next()
            left = BinOp(KW_MATAHA, left, self.conjunction(), tok.line)
        return left

    def conjunction(self) -> Any:
        left = self.comparison()
        while is_kw(self.peek(), KW_KATSU) and not self.sep_stop() and not self.no_logic \
                and not self.call_ahead(1, (KW_KATSU, KW_MATAHA)):
            tok = self.next()
            left = BinOp(KW_KATSU, left, self.comparison(), tok.line)
        return left

    def predicate_ahead(self, k: int) -> bool:
        """k 個先から読んで、この呼び出しの終わりが述語(…である/でない)か"""
        i = self._skip(self.pos)
        for _ in range(k):
            i = self._skip(i + 1)
        depth = 0
        while i < len(self.tokens):
            t = self.tokens[i]
            if t.kind == T_LP:
                depth += 1
            elif t.kind == T_RP:
                depth -= 1
                if depth < 0:
                    return False
            elif depth == 0:
                if t.kind == T_PERIOD or (t.kind == T_KW and t.value in (KW_THEN, KW_ELSE, KW_GA, KW_TOWA, KW_KATSU, KW_MATAHA)):
                    return False
                if t.kind == T_SEP and self.stop_sep:
                    return False
                if t.kind == T_CALL:
                    if t.form == KOTO and i + 1 < len(self.tokens) and self.tokens[i + 1].kind == T_PART:
                        i += 1  # 「偶数であること で 全部真である」: 引数に渡す関数の値は飛ばす
                        continue
                    return is_predicate(t.value) and t.form == SURU
            i += 1
        return False

    def comparison(self) -> Any:
        left = self.additive()
        if is_kw(self.peek(), KW_NO) and is_ctor(self.peek(1)) and self._compares_at(2):
            # 「（3 と 4） の 点 が …」
            no = self.next()
            left = Construct(self.next().value, [left], no.line)
        tok = self.peek()
        if self.sep_stop():
            return left
        if is_kw(tok, KW_GA) and not self.predicate_ahead(1):
            self.next()
            right = self.additive()
            if is_kw(self.peek(), KW_NO) and is_ctor(self.peek(1)):
                no = self.next()
                right = Construct(self.next().value, [right], no.line)
            return BinOp("==", left, right, tok.line)
        if tok is not None and tok.kind == T_OP and tok.value in ("==", "!=", "<", ">", "<=", ">="):
            self.next()
            right = self.additive()
            return BinOp(tok.value, left, right, tok.line)
        return left

    def additive(self) -> Any:
        left = self.term()
        while (tok := self.peek()) is not None and tok.kind == T_OP and tok.value in ("+", "-") and not self.sep_stop():
            self.next()
            left = BinOp(tok.value, left, self.term(), tok.line)
        return left

    def term(self) -> Any:
        left = self.unary()
        while (tok := self.peek()) is not None and tok.kind == T_OP and tok.value in ("*", "/", "%") and not self.sep_stop():
            self.next()
            left = BinOp(tok.value, left, self.unary(), tok.line)
        return left

    def unary(self) -> Any:
        tok = self.peek()
        if tok is not None and tok.kind == T_OP and tok.value == "-":
            self.next()
            return Neg(self.unary())
        return self.power()

    def power(self) -> Any:
        base = self.postfix()
        tok = self.peek()
        if tok is not None and tok.kind == T_OP and tok.value == "^" and not self.sep_stop():
            self.next()
            return BinOp("^", base, self.unary(), tok.line)  # 右結合
        return base

    # 「リスト の 残り の 先頭」
    def postfix(self) -> Any:
        node = self.atom()
        while is_kw(self.peek(), KW_NO) and not self.sep_stop():
            nxt = self.peek(1)
            if is_ctor(nxt) or (self.in_named and nxt is not None and nxt.kind == T_LP):
                break  # 「… の 型名」は list_expr で、「横 は 10 の （…）」は named_construct で読む
            no = self.next()
            name = self.next()
            if name.kind != T_WORD:
                raise SuruError(
                    f"「の」の後には {'・'.join(sorted(PROPERTIES))} かフィールドの名前を書いてください", no.line
                )
            if name.value == "それぞれ":
                node = Each(node, no.line)
            elif name.value in PROPERTIES:
                node = Prop(node, name.value, no.line)
            else:
                node = Field(node, name.value, no.line)
        return node

    def paren_block(self, open_tok: Token) -> Any:
        """括弧の中に「。」か「とは」があれば文の並び(ブロック)として読む: （合計とは、a+b。合計/2）"""
        depth, i, is_block = 0, self.pos, False
        while i < len(self.tokens):
            t = self.tokens[i]
            if t.kind == T_LP:
                depth += 1
            elif t.kind == T_RP:
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and (t.kind == T_PERIOD or is_kw(t, KW_TOWA)):
                is_block = True
            i += 1
        else:
            raise SuruError("「(」に対応する「)」がありません", open_tok.line)
        if not is_block:
            return None
        inner = self.tokens[self.pos : i]
        self.pos = i + 1
        sentences = split_sentences(inner + [Token(T_PERIOD, PERIOD, open_tok.line)])
        if not sentences:
            raise SuruError("括弧の中に式がありません", open_tok.line)
        nodes = [Node(Line(0, s, s[0].line, closed=True)) for s in sentences]
        return parse_block(nodes)

    def paren_do(self, open_tok: Token) -> Do:
        """「手順（文。文。…）」: 括弧の中の文を順に行う"""
        depth, i = 0, self.pos
        while i < len(self.tokens):
            t = self.tokens[i]
            if t.kind == T_LP:
                depth += 1
            elif t.kind == T_RP:
                if depth == 0:
                    break
                depth -= 1
            i += 1
        else:
            raise SuruError("「(」に対応する「)」がありません", open_tok.line)
        inner = self.tokens[self.pos : i]
        self.pos = i + 1
        sentences = [strip_seps(x) for x in split_sentences(inner + [Token(T_PERIOD, PERIOD, open_tok.line)])]
        sentences = [x for x in sentences if x]
        if not sentences:
            raise SuruError("手順の中に文がありません", open_tok.line)
        return parse_do([Node(Line(0, x, x[0].line, closed=True)) for x in sentences], open_tok.line)

    def atom(self) -> Any:
        tok = self.next()
        if tok.kind == T_NUM:
            return Num(tok.value, tok.line)
        if tok.kind == T_STR:
            return Str(tok.value, tok.line)
        if tok.kind == T_DO:
            # 「以下の手順です」+ 文 + 「以上」
            do = parse_do(tok.value, tok.line)
            do.io = tok.form == KW_IKA_IO
            return do
        if tok.kind == T_WORD:
            nxt = self.tokens[self.pos] if self.pos < len(self.tokens) else None
            if tok.value in (TEJUN, TEJUN_IO) and not tok.quoted and nxt is not None and nxt.kind == T_LP:
                self.next()
                do = self.paren_do(nxt)
                do.io = tok.value == TEJUN_IO
                return do
            return Var(tok.value, tok.line, tok.quoted)
        if tok.kind == T_LP:
            block = self.paren_block(tok)
            if block is not None:
                return block
            save = self.stop_sep
            self.stop_sep = False
            inner = self.expr()
            self.stop_sep = save
            close = self.next()
            if close.kind != T_RP:
                raise SuruError("「)」が必要です", close.line)
            return inner
        if tok.kind == T_CALL and tok.form == KOTO:
            return Ref(tok.value, {}, tok.line)
        raise SuruError(f"ここに「{tok.value}」は書けません", tok.line)


def parse_definition_head(tokens: list[Token], line: int) -> tuple[str, list, bool]:
    """「a を b で 除算する」→ ("除算する", [("を", "a"), ("で", "b")], True)、「x」→ ("x", [], False)"""
    tokens = nosep(tokens)
    if not tokens:
        raise SuruError("「とは」の前に定義する名前が必要です", line)
    last = tokens[-1]
    if last.kind == T_CALL and is_predicate(last.value):
        if last.negated:
            raise SuruError("述語は「…である」の形で定義してください(「…でない」は自動で使えます)", last.line)
        tokens = [Token(T_PART, GA, t.line) if is_kw(t, KW_GA) else t for t in tokens]
    for t in tokens:
        if t.kind == T_WORD and not t.quoted and is_all_hiragana(t.value) and t.value != "それぞれ":
            raise hiragana_name_error(t.value, t.line)
    if last.kind == T_WORD and len(tokens) == 1:
        return last.value, [], False  # 値の定義: 「税率 とは 0.1」
    if last.kind != T_CALL or last.form != SURU:
        raise not_suru_error(last)
    if any(_is_pattern_token(t) for t in tokens[:-1]):
        return last.value, parse_pattern_head(tokens[:-1], line), True
    params: list = []
    names: list[str] = []
    prev = tokens[0]  # 1つ前の字句(names が空でなければ必ずある)
    for t in tokens[:-1]:
        if t.kind == T_WORD:
            if names and not is_kw(prev, KW_TO):
                raise SuruError("引数名の後には助詞(を・に・で・から・へ・より)が必要です", t.line)
            names.append(t.value)
        elif is_kw(t, KW_TO):
            if not names or prev.kind != T_WORD:
                raise SuruError("「と」の前に引数名が必要です", t.line)
        elif t.kind == T_PART:
            if not names or prev.kind != T_WORD:
                raise SuruError(f"助詞「{t.value}」の前に引数名が必要です", t.line)
            if any(p == t.value for p, _ in params):
                raise SuruError(f"助詞「{t.value}」が2回使われています(1つの関数で各助詞は1回まで)", t.line)
            params.append((t.value, names[0] if len(names) == 1 else names))
            names = []
        else:
            raise SuruError(f"引数名に「{t.value}」は使えません", t.line)
        prev = t
    if names:
        raise SuruError("引数名の後には助詞(を・に・で・から・へ・より)が必要です", line)
    check_params(params, line)
    return last.value, params, True


def _is_pattern_token(t: Token) -> bool:
    """引数に値や形を書いた定義(場合ごとの関数定義)かどうか"""
    if t.kind in (T_NUM, T_STR, T_LP, T_RP, T_OP):
        return True
    if t.kind == T_KW and t.value in (KW_NO, KW_WA):
        return True
    return t.kind == T_WORD and is_nullary(t.value)


def parse_pattern_head(tokens: list[Token], line: int) -> list:
    """「0 を」「先頭 は x で 残り は 他 を」「（半径 の 円） を」のような引数を [(助詞, パターン)] にする"""
    segments: list = []
    cur: list[Token] = []
    depth = 0
    for k, t in enumerate(tokens):
        if t.kind == T_LP:
            depth += 1
        elif t.kind == T_RP:
            depth -= 1
        named_and = (
            is_part(t, "で") and k + 2 < len(tokens) and tokens[k + 1].kind == T_WORD and is_kw(tokens[k + 2], KW_WA)
        )
        if t.kind == T_PART and depth == 0 and not named_and:
            if not cur:
                raise SuruError(f"助詞「{t.value}」の前に引数が必要です", t.line)
            if any(p == t.value for p, _ in segments):
                raise SuruError(f"助詞「{t.value}」が2回使われています(1つの関数で各助詞は1回まで)", t.line)
            segments.append((t.value, cur))
            cur = []
        else:
            cur.append(t)
    if cur:
        raise SuruError("引数の後には助詞(を・に・で・から・へ・より)が必要です", cur[-1].line)
    params = []
    for part, seg in segments:
        parser = ExprParser(seg)
        pat = parser.param_pattern()
        rest = parser.peek()
        if rest is not None:
            raise SuruError(f"引数のパターンに「{rest.value}」は書けません", rest.line)
        params.append((part, pat))
    check_pattern(PSeq([p for _, p in params]), line)
    return params


def _is_simple_param(pat: Any) -> bool:
    return isinstance(pat, str) or (isinstance(pat, list) and all(isinstance(x, str) for x in pat))


def _param_to_pattern(pat: Any) -> Any:
    if isinstance(pat, str):
        return PBind(pat)
    if isinstance(pat, list):
        return PSeq([_param_to_pattern(x) for x in pat])
    return pat


def _matches_anything(pat: Any) -> bool:
    return isinstance(pat, PBind)


def combine_clauses(group: list) -> "Define":
    """同じ関数の場合ごとの定義を、引数のパターンマッチ1つにまとめる"""
    first = group[0]
    name = first.name
    order = [p for p, _ in first.params]
    for d in group[1:]:
        if sorted(p for p, _ in d.params) != sorted(order):
            raise SuruError(
                f"「{name}」の定義ごとに助詞が違います(場合ごとに定義するときは、どれも同じ助詞で書いてください。"
                f"{first.line}行目は「{'・'.join(order) or 'なし'}」)",
                d.line,
            )
    slot = {p: f"（{p}）" for p in order}
    cases = []
    for k, d in enumerate(group):
        pats = {p: _param_to_pattern(x) for p, x in d.params}
        items = [pats[p] for p in order]
        pat = items[0] if len(items) == 1 else PSeq(items)
        if k + 1 < len(group) and all(_matches_anything(x) for x in items):
            raise SuruError(
                f"「{name}」のこの定義はどんな値にも当てはまるので、{group[k + 1].line}行目からの定義が使われません"
                "(決まった値や形の場合を先に書いてください)",
                d.line,
            )
        cases.append((pat, None, d.body))
    if len(order) == 1:
        subject: Any = Var(slot[order[0]], first.line)
        check_exhaustive(cases, first.line, name)
    else:
        subject = ListLit([Var(slot[p], first.line) for p in order])
    body = Match(subject, cases, None, first.line, fname=name)
    return Define(name, [(p, slot[p]) for p in order], body, True, first.line)


def merge_clauses(statements: list) -> list:
    """続けて書いた同じ名前の関数定義をまとめる。離れた場所で同じ関数を定義し直すとエラー"""
    out: list = []
    seen: dict[str, int] = {}
    i = 0
    while i < len(statements):
        s = statements[i]
        if not (isinstance(s, Define) and s.is_function):
            out.append(s)
            i += 1
            continue
        j = i + 1
        while j < len(statements) and isinstance(statements[j], Define) and statements[j].is_function \
                and statements[j].name == s.name:
            j += 1
        group = statements[i:j]
        if s.name in seen:
            raise SuruError(
                f"「{s.name}」は{seen[s.name]}行目でも定義されています(場合ごとに定義するときは続けて書いてください)", s.line
            )
        seen[s.name] = s.line
        if len(group) == 1 and all(_is_simple_param(p) for _, p in s.params):
            out.append(s)
        else:
            out.append(combine_clauses(group))
        i = j
    return out


def find_top_level(tokens: list[Token], value: str) -> int | None:
    depth = 0
    for i, t in enumerate(tokens):
        if t.kind == T_LP:
            depth += 1
        elif t.kind == T_RP:
            depth -= 1
        elif depth == 0 and is_kw(t, value):
            return i
    return None


def _index_of(raw: list[Token], tok: Token) -> int:
    return next(i for i, t in enumerate(raw) if t is tok)


def with_children(tokens: list[Token], children: list[Node]) -> list[Token]:
    """行のトークンに深い行を続ける。「以下の手順です」で終わる行なら、深い行(手順の文)を1つの DO トークンにする"""
    toks = nosep(tokens)
    if children and toks and toks[-1].kind == T_KW and toks[-1].value in IKA_WORDS:
        k = len(tokens) - 1 - tokens[::-1].index(toks[-1])
        return list(tokens[:k]) + [Token(T_DO, children, toks[-1].line, toks[-1].value)] + list(tokens[k + 1 :])
    out = list(tokens)
    for c in children:
        out.append(Token(T_SEP, c.line.indent, c.line.number))
        out.extend(flatten(c))
    return out


def parse_statement(node: Node) -> Any:
    raw = node.line.tokens
    tokens = nosep(raw)
    if len(tokens) == 1 and is_kw(tokens[0], KW_IJOU):
        raise SuruError(f"対応する「以下の手順です」のない「{KW_IJOU}」があります", tokens[0].line)
    if any(is_test_head(t) for t in tokens):
        return parse_test_block(node, tokens)
    if tokens[0].kind == T_WORD and not tokens[0].quoted and tokens[0].value == KW_EXAMPLE:
        return parse_example(node)
    if is_kw(tokens[0], KW_SOREKARA):
        rest = raw[_index_of(raw, tokens[0]) + 1 :]
        inner_node = Node(Line(node.line.indent, rest, node.line.number, node.line.closed), node.children)
        if not nosep(flatten(inner_node)):
            raise SuruError("「それから」の後に文が必要です", tokens[0].line)
        stmt = parse_statement(inner_node)
        if isinstance(stmt, (Define, Proviso, Sequel) + TOP_LEVEL_ONLY):
            raise SuruError("「それから」の後には行うこと(式)を書いてください", tokens[0].line)
        return Sequel(stmt, tokens[0].line)
    if is_kw(tokens[0], KW_PROVISO):
        rest = raw[_index_of(raw, tokens[0]) + 1 :]
        if not nosep(rest):
            raise SuruError("「ただし」の後に定義が必要です", tokens[0].line)
        inner_node = Node(Line(node.line.indent, rest, node.line.number, node.line.closed), node.children)
        if find_top_level(nosep(rest), KW_TOWA) is None:
            # 性質の関数の宣言: 「ただし、x を 文字列化する。」
            head = nosep(flatten(inner_node))
            if head[-1].kind != T_CALL or head[-1].form != SURU:
                raise SuruError("「ただし」の後には「…とは」の定義を書いてください", tokens[0].line)
            name, params, _ = parse_definition_head(head, node.line.number)
            return Proviso(None, tokens[0].line, sig=(name, params))
        inner = parse_statement(inner_node)
        if not isinstance(inner, Define):
            raise SuruError("「ただし」の後には「…とは」の定義を書いてください", tokens[0].line)
        return Proviso(inner, tokens[0].line)
    vis = try_parse_visibility(nosep(flatten(node)))
    if vis is not None:
        return vis
    if is_kw(tokens[0], KW_EXPORT_MARK):
        return Export(tokens[1].value, tokens[2].value, tokens[0].line)
    typedef = try_parse_typedef(node)
    if typedef is not None:
        return typedef
    towa = find_top_level(tokens, KW_TOWA)
    if towa is None:
        sig = try_parse_type_sig(nosep(flatten(node)))
        if sig is not None:
            return sig
        if len(tokens) == 3 and tokens[0].kind == T_WORD and is_kw(tokens[1], KW_WA) and tokens[2].kind == T_WORD:
            return parse_trait_impl(node, tokens)
        return ExprParser(flatten(node)).parse_all()
    head = tokens[:towa]
    after = raw[_index_of(raw, tokens[towa]) + 1 :]
    if len(head) == 3 and head[0].kind == T_WORD and is_kw(head[1], KW_TOIU) and is_kw(head[2], KW_SEISHITSU):
        return parse_trait_decl(node, head[0], after)
    name, params, is_function = parse_definition_head(head, node.line.number)
    if MODULE_SEP in name and not head[0].qualified:
        raise SuruError(f"「{name}」: 読み込んだファイルの中の名前は定義できません", head[0].line)
    after_t = nosep(after)
    if len(after_t) == 1 and after_t[0].kind == T_KW and after_t[0].value in IKA_WORDS:
        # 「挨拶する とは 以下の手順です」+ 文 + 「以上」(文は close_ijou が深い行にまとめた)
        do = parse_do(node.children, node.line.number)
        do.io = after_t[0].value == KW_IKA_IO
        return Define(name, params, do, is_function, node.line.number)
    if (len(after_t) == 1 and after_t[0].kind == T_WORD and after_t[0].value in (TEJUN, TEJUN_IO)
            and not after_t[0].quoted and node.children):
        # 「挨拶する とは 手順」+ 深い行: 深い行を順に行う(「入出力手順」なら動作だけ)
        do = parse_do(node.children, node.line.number)
        do.io = after_t[0].value == TEJUN_IO
        return Define(name, params, do, is_function, node.line.number)
    if (len(after_t) == 2 and after_t[0].kind == T_WORD and after_t[0].value == KW_EXTERN and not after_t[0].quoted
            and after_t[1].kind == T_STR and not node.children):
        # 「x を 余弦にする とは 外部の「cos」」: C の関数を呼ぶ
        sym = after_t[1].value
        if not sym.isascii() or not (sym[:1].isalpha() or sym[:1] == "_") or not all(c.isalnum() or c == "_" for c in sym):
            raise SuruError(f"「{sym}」は C の関数の名前ではありません", after_t[1].line)
        if sym.startswith(("rt_", "suru_")):
            raise SuruError(f"「{sym}」は「する」の実行時が使う名前なので、外部の関数にできません", after_t[1].line)
        return Define(name, params, Extern(sym, after_t[1].line), is_function, node.line.number)
    if (len(after_t) >= 5 and after_t[0].kind == T_WORD and after_t[0].value == KW_EXTERN and not after_t[0].quoted
            and after_t[1].kind == T_STR and after_t[2].kind == T_LP and after_t[-1].kind == T_RP and not node.children):
        # 「… とは 外部の「pcre2_match_8」（c と s と n と o と 0 と md と 0）」: C に渡す引数を並べて書く
        sym = after_t[1].value
        if not sym.isascii() or not (sym[:1].isalpha() or sym[:1] == "_") or not all(c.isalnum() or c == "_" for c in sym):
            raise SuruError(f"「{sym}」は C の関数の名前ではありません", after_t[1].line)
        if sym.startswith(("rt_", "suru_")):
            raise SuruError(f"「{sym}」は「する」の実行時が使う名前なので、外部の関数にできません", after_t[1].line)
        return Define(name, params, Extern(sym, after_t[1].line, cargs=_loader.parse_extern_args(after_t[3:-1], after_t[2])),
                      is_function, node.line.number)
    if (len(after_t) == 4 and after_t[0].kind == T_WORD and after_t[0].value == KW_EXTERN and not after_t[0].quoted
            and after_t[1].kind == T_LP and after_t[2].kind == T_WORD and after_t[3].kind == T_RP and not node.children):
        # 「x を f で 呼ぶ とは 外部の（f）」: 引数 f の番地にある C の関数を呼ぶ
        return Define(name, params, Extern("", after_t[2].line, pointer=after_t[2].value), is_function, node.line.number)
    if nosep(after):
        # 同じ行に本体がある: 深い行はその続き
        body: Any = ExprParser(with_children(after, node.children)).parse_all()
    else:
        if not node.children:
            raise SuruError("「とは」の後に本体が必要です", node.line.number)
        body = parse_block(node.children)
    return Define(name, params, body, is_function, node.line.number)


TEST_PREFIX = "《試験》"  # 試験のまとまりの、中だけで使う名前の頭(書いて呼べない名前にする)
EXAMPLE_PREFIX = "《例》"


def parse_test_block(node: Node, tokens: list[Token]) -> Define:
    """「以下は「二倍」の試験です」+ 手順の文 + 「以上です」(#193)。引数のない手順の定義にする"""
    head = tokens[0]
    if len(tokens) != 1 or not is_test_head(head):
        t = next(t for t in tokens if is_test_head(t))
        raise SuruError(f"「{t.value}です」は1行に、それだけを書きます(手順の文は次の行から書き、最後に「{KW_IJOU}です」)", t.line)
    if node.line.indent:
        raise SuruError(f"「{head.value}です」は一番外(字下げなし)に書いてください", head.line)
    name = test_head_name(head)
    if not name.strip():
        raise SuruError("試験の名前を「」の中に書いてください(「以下は「二倍」の試験です」)", head.line)
    do = parse_do(node.children, node.line.number)
    return Define(TEST_PREFIX + name, [], do, True, node.line.number, test=name)


def parse_example(node: Node) -> Define:
    """「例えば （2 を 二倍する） は 4 です」(#193)。実際 = 期待 を確かめる、引数のない定義にする"""
    raw = flatten(node)
    tokens = nosep(raw)
    word = tokens[0]
    usage = f"「{KW_EXAMPLE} （2 を 二倍する） は 4 です」のように、「{KW_EXAMPLE} 式 は 期待する値」と書きます"
    if node.line.indent:
        raise SuruError(f"「{KW_EXAMPLE}」の例は一番外(字下げなし)に、定義のすぐ下に書いてください", word.line)
    rest = tokens[1:]
    wa = find_top_level(rest, KW_WA)
    if wa is None or wa == 0 or wa == len(rest) - 1:
        raise SuruError(usage, word.line)
    actual = ExprParser(rest[:wa]).parse_all()
    expected = ExprParser(rest[wa + 1:]).parse_all()
    body = BinOp("==", actual, expected, word.line)
    return Define(f"{EXAMPLE_PREFIX}{node.line.number}", [], body, True, node.line.number, test="例",
                  example=(actual, expected))


def is_test_define(s: Any) -> bool:
    return isinstance(s, Define) and bool(s.test)


def drop_tests(program: list) -> list:
    """試験のまとまりと例、それらのために読み込んだ「試験」を除く(通常のビルドと、読み込んだファイル)"""
    return [s for s in program if not is_test_define(s) and not (isinstance(s, Import) and s.test)]


def name_examples(statements: list) -> None:
    """例の名前を、すぐ上の定義の名前から決める(「二倍するの例」)。同じ名前の試験のまとまりが2つあればエラー"""
    prev = ""
    seen: dict[str, int] = {}
    for s in statements:
        if not isinstance(s, Define):
            continue
        if s.example is not None:
            s.test = f"{prev}の例" if prev else "例"
        elif s.test:
            if s.test in seen:
                raise SuruError(f"「{s.test}」の試験は{seen[s.test]}行目にもあります(試験の名前は1つずつ違うものにしてください)", s.line)
            seen[s.test] = s.line
        else:
            prev = s.name


def _is_type_word(tok: Token) -> bool:
    return tok.kind == T_WORD and (
        tok.value in BUILTIN_TYPES or tok.value in _nodes._CTX.types or (len(tok.value) == 1 and tok.value in TYPE_VAR_NAMES)
    )


RETURNS_ONLY_FUN = "「を 返す」は関数の型の宣言の終わりにだけ書けます(「数 を 階乗する は 数 を 返す」)"


def drop_returns(right: list[Token]) -> tuple[list[Token], bool]:
    """型の宣言の「は」より後ろの終わりの飾り「を 返す」「を 返します」を取り除く"""
    if len(right) >= 3 and right[-2].kind == T_PART and right[-2].value == WO and right[-1].kind == T_KW \
            and right[-1].value in (KW_HENSU, KW_HENSU_POLITE):
        return right[:-2], True
    return right, False


def action_returning(tokens: list[Token]) -> list[Token]:
    """型の宣言の中の「数 を 返す 動作」を「数 の 動作」にする(「入出力動作」も)"""
    out: list[Token] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if (t.kind == T_PART and t.value == WO and i + 2 < len(tokens) and is_kw(tokens[i + 1], KW_HENSU)
                and tokens[i + 2].kind == T_WORD and tokens[i + 2].value in (ACTION_TYPE, ACTION_ALIAS)
                and not tokens[i + 2].quoted):
            out.append(Token(T_KW, KW_NO, t.line))
            out.append(tokens[i + 2])
            i += 3
            continue
        out.append(t)
        i += 1
    return out


ACTION_TYPE = "動作"
ACTION_ALIAS = "入出力動作"


def try_parse_type_sig(tokens: list[Token]) -> TypeSig | None:
    """「数 を 階乗する は 数」「税率 は 数」なら型の宣言を返す(そうでなければ None)"""
    ha = find_top_level(tokens, KW_WA)
    if ha is None or ha == 0 or ha == len(tokens) - 1:
        return None
    left, right = tokens[:ha], tokens[ha + 1 :]
    line = tokens[0].line
    last = left[-1]
    right, returns = drop_returns(right)
    left, right = action_returning(left), action_returning(right)
    if last.kind == T_CALL and last.form == SURU and not last.negated:
        # 関数: 「型 助詞 型 助詞 … 名前する は 型」(後ろに「を 返す」を付けてもよい)
        params = []
        i = 0
        while i < len(left) - 1:
            t, i = parse_param_type(left, i, len(left) - 1)
            if i >= len(left) - 1 or not (left[i].kind == T_PART or is_kw(left[i], GA)):
                raise SuruError("型の宣言では、引数の型の後に助詞を書いてください(「数 を 階乗する は 数」)", line)
            params.append((left[i].value, t))
            i += 1
        name = last.value
        if any(p == q for k, (p, _) in enumerate(params) for q, _ in params[:k]):
            raise SuruError(f"「{name}」の型の宣言で同じ助詞が2回使われています", line)
        return TypeSig(name, params, parse_type_all(right, line), line)
    if (last.kind in (T_WORD, T_CALL) and len(left) >= 2 and (left[-2].kind == T_PART or is_kw(left[-2], GA))
            and _parses_as_type(right, line)):
        # 「数 で 流す は 数 を 返す 入出力動作」: 関数の型の宣言のつもりで、名前が「する」で終わっていない
        raise not_suru_error(last)
    if len(left) == 1 and left[0].kind == T_WORD and right and (_is_type_word(right[0]) or right[0].kind == T_LP):
        # 値: 「税率 は 数」(「点 は 比較可能」は性質の実装)
        if len(right) == 1 and not _is_type_word(right[0]):
            return None
        if returns:
            raise SuruError(RETURNS_ONLY_FUN, line)
        return TypeSig(_check_name(left[0]), None, parse_type_all(right, line), line)
    return None


TUPLE_TYPE = "と"  # 引数の「文字列 と JSON を」の型(長さと要素ごとの型が決まったリスト)


def parse_param_type(tokens: list[Token], i: int, end: int) -> tuple[Any, int]:
    """引数の型を1つ読む。「文字列 と JSON を」のように「と」でつなげば、定義の「名 と 値 を」に合わせて
    要素ごとに型の違うリスト(TypeName("と", [文字列, JSON]))"""
    t, i = parse_type(tokens, i)
    items = [t]
    while i < end - 1 and is_kw(tokens[i], KW_TO):
        t, i = parse_type(tokens, i + 1)
        items.append(t)
    return (t, i) if len(items) == 1 else (TypeName(TUPLE_TYPE, items), i)


def not_suru_error(last: Token) -> SuruError:
    """関数名が「する」で終わっていない(「x で 流す とは …」「数 で 流す は 数」)"""
    word = str(last.value)
    if last.kind == T_CALL and word.endswith(SURU):
        word = word[: -len(SURU)] + last.form
    return SuruError(f"関数名は「する」で終わる必要があります(「{word}」)", last.line)


def _parses_as_type(tokens: list[Token], line: int) -> bool:
    try:
        parse_type_all(tokens, line)
    except SuruError:
        return False
    return True


def parse_type_all(tokens: list[Token], line: int) -> Any:
    if not tokens:
        raise SuruError("「は」の後に型を書いてください", line)
    t, i = parse_type(tokens, 0)
    if i != len(tokens):
        raise SuruError(f"型の書き方が正しくありません(「{tokens[i].value}」)", tokens[i].line)
    return t


def _matching(tokens: list[Token], i: int) -> int:
    depth = 0
    for j in range(i, len(tokens)):
        if tokens[j].kind == T_LP:
            depth += 1
        elif tokens[j].kind == T_RP:
            depth -= 1
            if depth == 0:
                return j
    raise SuruError("「（」が閉じていません", tokens[i].line)


def parse_type(tokens: list[Token], i: int) -> tuple[Any, int]:
    """型を1つ読む: 「数」「甲」「数 の リスト」「（数 と 文字列） の 点」「（数 を 受け取って 数 を 返すこと）」"""
    if i >= len(tokens):
        raise SuruError("型が必要です", tokens[-1].line)
    tok = tokens[i]
    args: list | None = None
    if tok.kind == T_LP:
        j = _matching(tokens, i)
        inner = tokens[i + 1 : j]
        i = j + 1
        if find_top_level(inner, KW_RETURN) is not None:
            t: Any = parse_fun_type(inner, tok.line)
        elif find_top_level(inner, KW_TO) is not None:
            args = [parse_type_all(part, tok.line) for part in split_top_level(inner, KW_TO)]
            t = None
        else:
            t = parse_type_all(inner, tok.line)
    elif tok.kind == T_WORD:
        t = _type_word(tok, [])
        i += 1
    else:
        raise SuruError(f"「{tok.value}」は型ではありません", tok.line)
    while i + 1 < len(tokens) and is_kw(tokens[i], KW_NO) and tokens[i + 1].kind == T_WORD:
        t = _type_word(tokens[i + 1], args if args is not None else [t])
        args = None
        i += 2
    if args is not None:
        raise SuruError("「（甲 と 乙）」の後には「の 型名」が必要です", tok.line)
    return t, i


def _type_word(tok: Token, args: list) -> Any:
    name = tok.value
    if name == ACTION_ALIAS:
        name = ACTION_TYPE  # 「入出力動作」は「動作」の別名
    if len(name) == 1 and name in TYPE_VAR_NAMES and not tok.quoted:
        if args:
            raise SuruError(f"「{name}」は型の引数をとりません", tok.line)
        return TypeVarName(name)
    if name in ("数", "文字列", "真偽", "小数", "整数", "番地", "バイト列", "無", "単精度") and args:
        raise SuruError(f"「{name}」は型の引数をとりません", tok.line)
    if name in ("リスト", "動作", "C形") and len(args) != 1:
        raise SuruError(f"「{name}」の前には型を1つ書いてください(「数 の {name}」)", tok.line)
    if name not in BUILTIN_TYPES and name not in _nodes._CTX.types:
        raise SuruError(f"「{name}」という型はありません", tok.line)
    return TypeName(name, list(args))


def parse_fun_type(tokens: list[Token], line: int) -> TypeFun:
    """「数 を 数 で 受け取って 数 を 返すこと」「数 を 返すこと」"""
    k = find_top_level(tokens, KW_LAMBDA)
    params = []
    if k is not None:
        i = 0
        while i < k:
            t, i = parse_param_type(tokens[:k], i, k)
            if i >= k or not (tokens[i].kind == T_PART or is_kw(tokens[i], GA)):
                raise SuruError("関数の型では、引数の型の後に助詞を書いてください", line)
            params.append((tokens[i].value, t))
            i += 1
        rest = tokens[k + 1 :]
    else:
        rest = tokens
    if len(rest) < 3 or not (rest[-2].kind == T_PART and rest[-2].value == "を") or not is_kw(rest[-1], KW_RETURN):
        raise SuruError("関数の型は「（数 を 受け取って 数 を 返すこと）」のように書きます", line)
    return TypeFun(params, parse_type_all(rest[:-2], line))


def split_top_level(tokens: list[Token], value: str) -> list[list[Token]]:
    out, cur, depth = [], [], 0
    for t in tokens:
        if t.kind == T_LP:
            depth += 1
        elif t.kind == T_RP:
            depth -= 1
        if depth == 0 and is_kw(t, value):
            out.append(cur)
            cur = []
        else:
            cur.append(t)
    out.append(cur)
    return out


def _check_name(tok: Token) -> str:
    if tok.kind != T_WORD:
        raise SuruError(f"名前に「{tok.value}」は使えません", tok.line)
    if not tok.quoted and is_all_hiragana(tok.value):
        raise hiragana_name_error(tok.value, tok.line)
    if tok.qualified:
        return tok.value
    if MODULE_SEP in tok.value:
        raise SuruError(f"「{tok.value}」: 読み込んだファイルの中の名前は定義できません", tok.line)
    return tok.value


C_STRUCT = "C構造体"  # 「時間 とは 秒 は 符号付き64 で ナノ秒 は 符号付き64 の C構造体」(#241)
# C構造体のフィールドに書ける C の型 → する の中の値の型
C_STRUCT_VALUE_TYPES = {
    **{f"符号付き{b}": "数" for b in (8, 16, 32, 64)}, **{f"符号なし{b}": "数" for b in (8, 16, 32, 64)},
    "単精度": "小数", "小数": "小数", "番地": "番地", "真偽": "真偽",
}
C_STRUCT_TYPES_TEXT = "符号付き8・16・32・64、符号なし8・16・32・64、単精度・小数・番地・真偽か、別の C構造体の型"


def _is_c_struct_word(tok: Token) -> bool:
    return tok.kind == T_WORD and tok.value == C_STRUCT and not tok.quoted


def c_field_type(td: TypeDef, field: str, toks: list[Token], tds: list, ctx: "ParseContext") -> str:
    """C構造体のフィールドの型の字句を、C の型の名前(スカラーか C構造体の型)にする"""
    if len(toks) == 1 and toks[0].kind == T_WORD:
        name = toks[0].value
        if name in C_STRUCT_VALUE_TYPES:
            return name
        if name in ctx.c_structs or any(t.c_struct and t.name == name for t in tds):
            return name
    what = f"「{toks[0].value}」" if len(toks) == 1 and toks[0].kind == T_WORD else ""
    raise SuruError(f"C構造体「{td.name}」のフィールド「{field}」の型{what}は C の型ではありません"
                    f"(書けるのは {C_STRUCT_TYPES_TEXT})", toks[0].line if toks else td.line)


def check_c_struct_cycle(name: str, c_structs: dict, path: list, line: int) -> None:
    """C構造体が自分自身を(入れ子を通して)値で持つとエラー(大きさが決まらない)"""
    if name in path:
        raise SuruError(f"C構造体「{path[0]}」が自分自身をフィールドに持っています(番地 で指してください)", line)
    for _, t in c_structs.get(name, []):
        if t in c_structs:
            check_c_struct_cycle(t, c_structs, path + [name], line)


def try_parse_typedef(node: Node) -> TypeDef | None:
    """「点 とは 横 と 縦 の 組」「図形 とは 半径 の 円 か 幅 と 高 の 長方形」「信号 とは 赤 か 黄 か 青」"""
    tokens = nosep(flatten(node))
    towa = find_top_level(tokens, KW_TOWA)
    if towa != 1 or tokens[0].kind != T_WORD:
        return None
    body = _split_trailing_kumi(tokens[2:])
    has_ka = find_top_level(body, KW_KA) is not None
    is_c = bool(body) and _is_c_struct_word(body[-1])
    if not body or not (has_ka or is_kw(body[-1], KW_KUMI) or is_c):
        return None
    name = _check_name(tokens[0])
    line = tokens[0].line
    if is_c and has_ka:
        raise SuruError("「C構造体」は形が1つのときだけ使えます(「か」で並べられません)", body[-1].line)
    ctors = []
    typed: bool | None = None  # フィールドの型を書いたか(まだフィールドがなければ None)
    style: str | None = None  # 型の書き方(「は」か「かっこ」)。1つの型の中ではそろえる
    field_types: dict = {}

    def typed_field(name_tok: Token, type_toks: list[Token], fields: list[str], kind: str) -> None:
        nonlocal style
        if style is not None and style != kind:
            raise SuruError(TYPED_STYLE_MIXED, name_tok.line)
        style = kind
        f = _check_name(name_tok)
        if f in fields:
            raise SuruError(f"フィールド名「{f}」が2回書かれています", name_tok.line)
        fields.append(f)
        # 「数 を 返す 動作」は型の宣言と同じく「数 の 動作」と読む(#206)
        type_toks = action_returning(type_toks)
        prev = field_types.get(f)
        if prev is not None and [t.value for t in prev] != [t.value for t in type_toks]:
            raise SuruError(f"フィールド「{f}」の型が形ごとに違います(同じ名前のフィールドは同じ型にしてください)",
                            name_tok.line)
        field_types[f] = type_toks

    for alt in split_top_level(body, KW_KA):
        if not alt:
            raise SuruError("「か」の前後に形を書いてください", line)
        if len(alt) == 1 and alt[0].kind == T_WORD:
            ctors.append((_check_name(alt[0]), []))
            continue
        if len(alt) < 3 or not is_kw(alt[-2], KW_NO):
            raise SuruError(
                "型の形は「横 と 縦 の 点」のように「フィールド名 と … の 形の名前」で書いてください", alt[0].line
            )
        last = alt[-1]
        if is_kw(last, KW_KUMI) or (is_c and _is_c_struct_word(last)):
            if has_ka:
                raise SuruError("「組」は形が1つのときだけ使えます(「か」で並べるときは形に名前を付けてください)", last.line)
            cname = name
        else:
            cname = _check_name(last)
        fields: list[str] = []
        if find_top_level(alt[:-2], KW_WA) is not None:
            # 「番号 は 数 で 名前 は 文字列 の 会員」: フィールドごとに型を書く
            typed = True if typed is None else typed
            if not typed:
                raise SuruError("フィールドの型は、型のすべてのフィールドに書くか、どれにも書かないかにしてください", last.line)
            for part in _split_typed_fields(alt[:-2], last.line):
                if len(part) < 3 or not is_kw(part[1], KW_WA):
                    if any(t.kind == T_LP for t in part):
                        raise SuruError(TYPED_STYLE_MIXED, part[0].line)
                    raise SuruError("型を書くフィールドは「番号 は 数 で 名前 は 文字列 の 組」のように"
                                    "「フィールド名 は 型」を「で」で区切って書いてください", part[0].line if part else last.line)
                typed_field(part[0], part[2:], fields, "は")
            ctors.append((cname, fields))
            continue
        if any(t.kind == T_LP for t in alt[:-2]):
            # 「番号 （数） と 名前 （文字列） の 品」: フィールド名の後ろのかっこに型を書く
            typed = True if typed is None else typed
            if not typed:
                raise SuruError("フィールドの型は、型のすべてのフィールドに書くか、どれにも書かないかにしてください", last.line)
            for name_tok, type_toks in _split_paren_fields(alt[:-2], last.line):
                typed_field(name_tok, type_toks, fields, "かっこ")
            ctors.append((cname, fields))
            continue
        if alt[:-2]:
            typed = False if typed is None else typed
            if typed:
                raise SuruError("フィールドの型は、型のすべてのフィールドに書くか、どれにも書かないかにしてください", last.line)
        for i, t in enumerate(alt[:-2]):
            if i % 2 == 1:
                if not is_kw(t, KW_TO):
                    raise SuruError("フィールド名は「と」で区切ってください", t.line)
                continue
            f = _check_name(t)
            if f in fields:
                raise SuruError(f"フィールド名「{f}」が2回書かれています", t.line)
            fields.append(f)
        if len(alt[:-2]) % 2 == 0:
            raise SuruError("「と」の後にフィールド名が必要です", last.line)
        ctors.append((cname, fields))
    if is_c and not typed:
        raise SuruError("C構造体のフィールドには C の型を書いてください"
                        "(「時間 とは 秒 は 符号付き64 で ナノ秒 は 符号付き64 の C構造体」)", line)
    return TypeDef(name, ctors, line, field_types if typed else None, is_c)


TYPED_STYLE_MIXED = ("フィールドの型は、1つの型の中では「番号 は 数 で 名前 は 文字列 の 組」か"
                     "「番号 （数） と 名前 （文字列） の 組」のどちらかの書き方にそろえてください")


def _split_trailing_kumi(body: list[Token]) -> list[Token]:
    """空白の書き方で詰めて書いた最後の「の組」を「の 組」に分ける(「番号 と 名前 の組」)"""
    if len(body) >= 2 and body[-1].kind == T_WORD and body[-1].value == KW_NO + KW_KUMI and not body[-1].quoted \
            and not body[-1].qualified and body[-2].kind in (T_WORD, T_RP):
        last = body[-1]
        return body[:-1] + [Token(T_KW, KW_NO, last.line), Token(T_KW, KW_KUMI, last.line)]
    return body


def _split_paren_fields(tokens: list[Token], line: int) -> list[tuple[Token, list[Token]]]:
    """「番号 （数） と 名前 （文字列）」を、フィールド名とかっこの中の型の字句に分ける"""
    out: list[tuple[Token, list[Token]]] = []
    i = 0
    while True:
        if i >= len(tokens):
            raise SuruError("「と」の後にフィールド名が必要です", line)
        name_tok = tokens[i]
        if name_tok.kind == T_LP:
            raise SuruError("かっこの前にフィールド名を書いてください(「番号 （数）」)", name_tok.line)
        if is_kw(name_tok, KW_WA):
            raise SuruError(TYPED_STYLE_MIXED, name_tok.line)
        if i + 1 >= len(tokens) or tokens[i + 1].kind != T_LP:
            if i + 1 < len(tokens) and is_kw(tokens[i + 1], KW_WA):
                raise SuruError(TYPED_STYLE_MIXED, tokens[i + 1].line)
            if i + 1 < len(tokens) and not is_kw(tokens[i + 1], KW_TO):
                raise SuruError("フィールド名は「と」で区切ってください", tokens[i + 1].line)
            raise SuruError("フィールドの型は、型のすべてのフィールドに書くか、どれにも書かないかにしてください",
                            name_tok.line)
        j = _matching(tokens, i + 1)
        inner = tokens[i + 2 : j]
        if not inner:
            raise SuruError(f"「{name_tok.value}」のかっこの中に型を書いてください", tokens[i + 1].line)
        # 関数の型はかっこごと(「は」の書き方の「処理 は （数 を 受け取って 数 を 返すこと）」と同じ字句)
        out.append((name_tok, tokens[i + 1 : j + 1] if find_top_level(inner, KW_RETURN) is not None else inner))
        i = j + 1
        if i == len(tokens):
            return out
        if is_kw(tokens[i], KW_WA) or is_part(tokens[i], "で"):
            raise SuruError(TYPED_STYLE_MIXED, tokens[i].line)
        if not is_kw(tokens[i], KW_TO):
            raise SuruError("フィールドは「と」で区切ってください(「番号 （数） と 名前 （文字列）」)", tokens[i].line)
        i += 1


def _split_typed_fields(tokens: list[Token], line: int) -> list[list[Token]]:
    """「番号 は 数 で 名前 は 文字列」を「で」(括弧の外)で分ける"""
    out: list[list[Token]] = [[]]
    depth = 0
    for t in tokens:
        if t.kind == T_LP:
            depth += 1
        elif t.kind == T_RP:
            depth -= 1
        if depth == 0 and t.kind == T_PART and t.value == "で":
            if not out[-1]:
                raise SuruError("「で」の前にフィールドを書いてください", t.line)
            out.append([])
        else:
            out[-1].append(t)
    if not out[-1]:
        raise SuruError("「で」の後にフィールドを書いてください", line)
    return out


def _function_define(stmt: Any, what: str, line: int) -> Define:
    if not isinstance(stmt, Define) or not stmt.is_function:
        raise SuruError(f"{what}には「…する とは …」の関数の定義を書いてください", line)
    return stmt


def parse_trait_decl(node: Node, name_tok: Token, after: list[Token]) -> TraitDecl:
    """「比較可能 という 性質 とは」の後に、関数の宣言(本体なし)と既定の実装を並べる"""
    name = _check_name(name_tok)
    line = node.line.number
    if nosep(after):
        members = [Node(Line(node.line.indent, after, line, node.line.closed), node.children)]
    else:
        members = node.children
    decl = TraitDecl(name, [], [], line)
    for m in members:
        if find_top_level(nosep(m.line.tokens), KW_TOWA) is not None:
            decl.defaults.append(_function_define(parse_statement(m), "性質の中", m.line.number))
            continue
        head = nosep(flatten(m))
        if head[-1].kind != T_CALL or head[-1].form != SURU:
            raise SuruError("性質の中には「a と b を 比較する」のような関数の宣言か、関数の定義を書いてください", m.line.number)
        fname, params, _ = parse_definition_head(head, m.line.number)
        decl.sigs.append((fname, params))
    return decl


def parse_trait_impl(node: Node, tokens: list[Token]) -> TraitImpl:
    """「点 は 比較可能」の下の深い行に、その型での関数を定義する"""
    impl = TraitImpl(_check_name(tokens[0]), _check_name(tokens[2]), [], node.line.number)
    for c in node.children:
        impl.defs.append(_function_define(parse_statement(c), f"「{impl.type_name} は {impl.trait}」の下", c.line.number))
    return impl


def _then(first: Any, expr: Any) -> Do:
    """「first。それから、expr。」"""
    if isinstance(first, Do) and first.sequel:
        first.statements.append(expr)
        return first
    return Do([first, expr], getattr(first, "line", 0) or 0, sequel=True)


def attach_provisos(statements: list) -> list:
    """「ただし」の定義を、直前の(ただしでない)定義の局所定義にする。
    「それから」の文は、直前の文(定義なら本体)の後に続けて行う並びにする"""
    out: list = []
    target: Any = None
    extra: dict[int, list] = {}
    for s in statements:
        if isinstance(s, Sequel):
            prev = out[-1] if out else None
            if prev is None or isinstance(prev, TOP_LEVEL_ONLY):
                raise SuruError("「それから」の前に行うことを書いてください", s.line)
            if isinstance(prev, Define):
                prev.body = _then(prev.body, s.expr)
            else:
                out[-1] = _then(prev, s.expr)
            continue
        if isinstance(s, Proviso):
            if target is None:
                raise SuruError("「ただし」の前に「…とは」の定義が必要です", s.line)
            extra.setdefault(id(target), []).append(s)
        else:
            out.append(s)
            target = s if isinstance(s, (Define, TraitDecl, TraitImpl)) else None
    for s in out:
        provisos = extra.get(id(s))
        if not provisos:
            continue
        for p in provisos:
            if p.define is None and not isinstance(s, TraitDecl):
                raise SuruError("「ただし」の後には「…とは」の定義を書いてください", p.line)
        if isinstance(s, Define):
            s.body = Block(merge_clauses([p.define for p in provisos]) + [s.body])
        elif isinstance(s, TraitDecl):
            for p in provisos:
                if p.define is None:
                    s.sigs.append(p.sig)
                else:
                    s.defaults.append(_function_define(p.define, "性質の中", p.line))
        else:
            for p in provisos:
                s.defs.append(_function_define(p.define, f"「{s.type_name} は {s.trait}」の後", p.line))
    for s in out:
        if isinstance(s, TraitImpl):
            s.defs = merge_clauses(s.defs)
        elif isinstance(s, TraitDecl):
            s.defaults = merge_clauses(s.defaults)
    return merge_clauses(out)


def try_parse_visibility(tokens: list[Token]) -> Visibility | None:
    """「a と b は 非公開とする」「a は 公開とする」なら Visibility"""
    if tokens and tokens[-1].kind == T_PERIOD:
        tokens = tokens[:-1]
    if (len(tokens) < 3 or tokens[-1].kind != T_CALL or tokens[-1].value not in (VIS_PUBLIC, VIS_PRIVATE)
            or not is_kw(tokens[-2], KW_WA)):
        return None
    word = tokens[-1].value
    names = []
    for i, t in enumerate(tokens[:-2]):
        if i % 2 == 1:
            if not is_kw(t, KW_TO):
                raise SuruError(f"「{word}」の前には、名前を「と」で並べてください(「確保する と 解放する は {word}」)", t.line)
        elif t.kind in (T_WORD, T_CALL):
            names.append(t.value)
        else:
            raise SuruError(f"「{word}」の前には、このファイルで定義した名前を書いてください", t.line)
    if len(tokens[:-2]) % 2 == 0:
        raise SuruError(f"「{word}」の前には、名前を「と」で並べてください(「確保する と 解放する は {word}」)", tokens[-2].line)
    return Visibility(names, word == VIS_PUBLIC, tokens[0].line)


def private_names(statements: list) -> frozenset:
    """一番外の「… は 非公開とする」「… は 公開とする」から、外から見えない名前を決める"""
    vis = [s for s in statements if isinstance(s, Visibility)]
    if not vis:
        return frozenset()
    defined = {s.name for s in statements if isinstance(s, Define)}
    public: dict[str, int] = {}
    private: dict[str, int] = {}
    for v in vis:
        for n in v.names:
            if n not in defined:
                raise SuruError(f"「{n}」はこのファイルで定義していないので、{VIS_PUBLIC if v.public else VIS_PRIVATE}にできません", v.line)
            (public if v.public else private)[n] = v.line
            if n in public and n in private:
                raise SuruError(f"「{n}」が「{VIS_PUBLIC}」と「{VIS_PRIVATE}」の両方に書かれています", v.line)
    if public:
        return frozenset(defined - set(public))
    return frozenset(private)


def parse_block(nodes: list[Node]) -> Any:
    statements = attach_provisos([parse_statement(n) for n in nodes])
    for s, n in zip(statements, nodes):
        if isinstance(s, TOP_LEVEL_ONLY):
            raise SuruError("型や性質の定義は一番外側(字下げなし)に書いてください", s.line)
    if isinstance(statements[-1], Define):
        raise SuruError("ブロックの最後は式でなければなりません", nodes[-1].line.number)
    if len(statements) == 1:
        return statements[0]
    return Block(statements)


def parse_do(nodes: list[Node], line: int) -> Do:
    statements = attach_provisos([parse_statement(n) for n in nodes])
    for s in statements:
        if isinstance(s, TOP_LEVEL_ONLY):
            raise SuruError("型や性質の定義は一番外側(字下げなし)に書いてください", s.line)
    if isinstance(statements[-1], Define):
        raise SuruError("手順の最後は定義ではなく、行うこと(式)でなければなりません", statements[-1].line)
    return Do(statements, line)


def parse_program(source: str, ctx: ParseContext | None = None) -> list:
    """プログラムを解析する。ctx を渡すと、見つけた型をそこに登録する(対話モードで使う)"""
    pass  # (ほかのモジュールの名前を書きかえる)
    nodes = build_layout(split_lines(source))
    ctx = ctx if ctx is not None else ParseContext()
    # 読み込むファイルを先に読む(その中の型を使えるように)
    imports: dict = {}
    for n in nodes:
        lib = _loader.extern_lib_target(n, ctx)
        if lib is not None:
            imports[id(n)] = lib
            continue
        target = _loader.import_target(n)
        if target is not None:
            imports[id(n)] = Import(_loader.load_module(target[0], ctx, n.line.number), n.line.number, target[1])
    prelude = None
    if not ctx.in_prelude and not any(isinstance(i, Import) and i.module.path == PRELUDE_PATH for i in imports.values()):
        line = _loader.prelude_line(nodes)
        if line is not None:
            prelude = Import(_loader.load_prelude(ctx, line), line, True, auto=True)
    if _loader.has_quasi(nodes):
        found = [i.module for i in imports.values() if isinstance(i, Import)]
        found += [m for m in ctx.session_modules if all(m.path != f.path for f in found)]
        nodes = _loader.expand_quasi(nodes, found, cache={"ctx": ctx, "nodes": nodes + ctx.session_nodes})
    test_import = None
    first_test = next((n.line.number for n in nodes if n.line.tokens and is_test_head(nosep(n.line.tokens)[0])), None)
    if first_test is not None:
        # 試験のまとまりの中では「試験」の名前(一致確認する など)を前置きなしで使える(#193)
        lib = os.path.abspath(os.path.join(LIB_DIR, TEST_LIB + SOURCE_SUFFIX))
        opened = any(isinstance(i, Import) and i.open and i.module.path == lib for i in imports.values())
        if not opened and ctx.path != lib:
            test_import = Import(_loader.load_module(TEST_LIB, ctx, first_test), first_test, True, test=True)
    modules = ({i.module.name for i in imports.values() if isinstance(i, Import)} | ({PRELUDE_NAME} if prelude else set())
               | ({test_import.module.name} if test_import else set()))
    if modules:
        _loader.join_in_nodes(nodes, modules)
    _loader.qualify_type_names(nodes, ctx)
    # 「3 と 4 の 点」を読むために、型の定義を先に集める(定義の順番は自由)
    tds = []
    for n in nodes:
        td = try_parse_typedef(n)
        if td is not None:
            ctx.add(td)
            tds.append(td)
    saved, _nodes._CTX = _nodes._CTX, ctx
    try:
        ctx.resolve_field_types(tds)
        statements = [imports[id(n)] if id(n) in imports else parse_statement(n) for n in nodes]
        if prelude is not None:
            statements.insert(0, prelude)
        if test_import is not None:
            statements.insert(1 if prelude is not None else 0, test_import)
        name_examples(statements)
        _loader.check_open_imports(statements)
        _loader.attach_externs(statements)
        _loader.attach_exports(statements)
        statements = attach_provisos(statements)
        body = [s for s in statements if not isinstance(s, (Import, ExternLib))]
        _interp.name_unwraps(body)
        _interp.resolve_param_calls(body, frozenset())
        _interp.split_branch_runs(body)
        return statements
    finally:
        _nodes._CTX = saved


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from . import loader as _loader
from . import interp as _interp
