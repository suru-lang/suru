# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""外部の関数を1行で書く書き方(#173)と、外部の関数のまとまり(#174)を、ふつうの行に直す"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from .layout import Node


from .lexer import T_CALL, T_KW, T_LP, T_PART, T_PERIOD, T_RP, T_STR, T_WORD
from .errors import SuruError
from .lexer import (
    EXT_IO_WORDS, KW_EXTERN, KW_HENSU, KW_HENSU_POLITE, KW_IJOU, KW_IKA_EXPORT, KW_LAMBDA, KW_TOWA, KW_WA, Line,
    Token, is_kw, nosep,
)
from .layout import is_ijou, opens_ext_block


# ---------------------------------------------------------------------------
# 外部の関数を1行で書く(#173)・外部の関数のまとまり(#174)
# 字下げの木にする前に、型の宣言の行と定義の行の2行(今までの書き方)に直す
# ---------------------------------------------------------------------------

EXT_ONE_LINE_EXAMPLE = "「n を 確保する とは 外部の「SDL_malloc」 で 数 を 受け取って 番地 を 返す 入出力動作です」"
EXT_BLOCK_LINE_HELP = ("1行に1つ、「数 を 確保する は 「SDL_malloc」 で 番地 を 返します」か、"
                       "名前を付けて「r を 読取する とは 「SDL_RenderReadPixels」（r と 0） で 番地 を 受け取って 番地 を 返します」の形で書きます")


def _top_level_indexes(tokens: list[Token], pred) -> list[int]:
    """括弧の外で pred に合う字句の位置"""
    depth = 0
    out = []
    for i, t in enumerate(tokens):
        if t.kind == T_LP:
            depth += 1
        elif t.kind == T_RP:
            depth -= 1
        elif depth == 0 and pred(t):
            out.append(i)
    return out


def _top_particles(tokens: list[Token]) -> list[Token]:
    return [tokens[i] for i in _top_level_indexes(tokens, lambda t: t.kind == T_PART)]


def _close_paren(tokens: list[Token], k: int) -> int:
    """tokens[k] の「（」に対応する「）」の次の位置(なければ -1)"""
    depth = 0
    for i in range(k, len(tokens)):
        if tokens[i].kind == T_LP:
            depth += 1
        elif tokens[i].kind == T_RP:
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _ext_name(head: list[Token]) -> Token | None:
    calls = [head[i] for i in _top_level_indexes(head, lambda t: t.kind == T_CALL)]
    return calls[-1] if calls else None


def _io_result(res: list[Token], word: str) -> list[Token]:
    """まとまり「以下は外部の入出力動作です」の値の型「番地 を 返します」を「番地 を 返す 入出力動作」にする"""
    line = res[0].line
    if len(res) >= 2 and res[-2].kind == T_PART and res[-2].value == "を" and is_kw(res[-1], KW_HENSU) or (
            len(res) >= 2 and res[-2].kind == T_PART and res[-2].value == "を" and is_kw(res[-1], KW_HENSU_POLITE)):
        res = res[:-2]
    if not res:
        raise SuruError("値の型がありません(「番地 を 返します」のように書きます)", line)
    if res[-1].kind == T_WORD and not res[-1].quoted and res[-1].value in ("動作", "入出力動作"):
        raise SuruError(f"「{word}です」の中では、値の型に「{res[-1].value}」を書きません(「番地 を 返します」のように書きます)",
                        res[-1].line)
    return res + [Token(T_PART, "を", line), Token(T_KW, KW_HENSU, line), Token(T_WORD, "入出力動作", line)]


def _typed_extern(ln: Line, head: list[Token], towa: Token, ext: list[Token], typ: list[Token],
                  word: str | None) -> list[Line]:
    """「頭 とは 外部の「f」 で 型」を、型の宣言の行と定義の行にする。word はまとまりの言葉(まとまりの外なら None)"""
    name = _ext_name(head)
    if name is None:
        raise SuruError(f"型を後ろに書けるのは関数の定義だけです({EXT_ONE_LINE_EXAMPLE})", head[0].line if head else towa.line)
    if not typ:
        raise SuruError(f"「で」の後に型を書きます({EXT_ONE_LINE_EXAMPLE})", towa.line)
    lam = _top_level_indexes(typ, lambda t: is_kw(t, KW_LAMBDA))
    args, res = (typ[:lam[0]], typ[lam[0] + 1:]) if lam else ([], typ)
    want = [t.value for t in _top_particles(head)]
    got = [t.value for t in _top_particles(args)]
    if want != got or (args and args[-1].kind != T_PART):
        order = "・".join(want) if want else "なし"
        raise SuruError(f"「{name.value}」の型の引数は、定義と同じ助詞を同じ順に書き、最後に「受け取って」を書きます"
                        f"(定義の助詞: {order})", (typ[0] if typ else towa).line)
    if not res:
        raise SuruError(f"「受け取って」の後に値の型を書きます({EXT_ONE_LINE_EXAMPLE})", typ[-1].line)
    if word in EXT_IO_WORDS:
        res = _io_result(res, word)
    sig = args + [name, Token(T_KW, KW_WA, name.line)] + res
    return [Line(0, sig, ln.number, ln.closed), Line(0, head + [towa] + ext, ln.number, ln.closed)]


def _ext_split(after: list[Token]) -> tuple[list[Token], list[Token]] | None:
    """「「f」（…） で 型」を「「f」（…）」と型に分ける(合わなければ None)。番地で呼ぶ「（f）」も(#189)"""
    k = 1
    if len(after) >= 4 and after[0].kind == T_LP and after[1].kind == T_WORD and after[2].kind == T_RP:
        k = 3
    elif len(after) < 2 or after[0].kind != T_STR:
        return None
    elif after[k].kind == T_LP:
        k = _close_paren(after, k)
        if k < 0:
            return None
    if k >= len(after) or not (after[k].kind == T_PART and after[k].value == "で"):
        return None
    return after[:k], after[k + 1:]


def _extern_one_line(ln: Line) -> list[Line] | None:
    """「n を 確保する とは 外部の「SDL_malloc」 で 数 を 受け取って 番地 を 返す 入出力動作です」(#173)"""
    toks = nosep(ln.tokens)
    towa = _parser.find_top_level(toks, KW_TOWA)
    if towa is None:
        return None
    after = toks[towa + 1:]
    if not (after and after[0].kind == T_WORD and after[0].value == KW_EXTERN and not after[0].quoted):
        return None
    parts = _ext_split(after[1:])
    if parts is None:
        return None
    return _typed_extern(ln, toks[:towa], toks[towa], [after[0]] + parts[0], parts[1], None)


def _extern_block_line(ln: Line, word: str) -> list[Line]:
    """まとまりの中の1行を、型の宣言の行と定義の行にする"""
    toks = nosep(ln.tokens)
    towa = _parser.find_top_level(toks, KW_TOWA)
    if towa is not None:
        # 名前を付けた定義の形: 「r を 読取する とは 「f」（r と 0） で 番地 を 受け取って 番地 を 返します」
        after = toks[towa + 1:]
        ext = Token(T_WORD, KW_EXTERN, toks[towa].line)
        if after and after[0].kind == T_WORD and after[0].value == KW_EXTERN and not after[0].quoted:
            ext, after = after[0], after[1:]
        parts = _ext_split(after)
        if parts is None:
            raise SuruError(f"「{word}です」の中には、{EXT_BLOCK_LINE_HELP}", ln.number)
        return _typed_extern(ln, toks[:towa], toks[towa], [ext] + parts[0], parts[1], word)
    wa = _top_level_indexes(toks, lambda t: is_kw(t, KW_WA))
    if not wa:
        raise SuruError(f"「{word}です」の中には、{EXT_BLOCK_LINE_HELP}", ln.number)
    before, after = toks[:wa[0]], toks[wa[0] + 1:]
    name = _ext_name(before)
    if name is None or len(after) < 3 or after[0].kind != T_STR or not (after[1].kind == T_PART and after[1].value == "で"):
        if name is not None and len(after) >= 3 and after[0].kind == T_LP and after[1].kind == T_WORD and after[2].kind == T_RP:
            raise SuruError(f"番地で呼ぶ「（{after[1].value}）」は、名前を付けた定義の形で書きます"
                            f"(「p を f で 呼出する とは （f） で 番地 を 番地 で 受け取って 無 を 返します」)", after[0].line)
        if name is not None and len(after) >= 2 and after[0].kind == T_STR and after[1].kind == T_LP:
            raise SuruError("C に渡す引数を並べて書くときは、名前を付けた定義の形で書きます"
                            "(「r を 読取する とは 「SDL_RenderReadPixels」（r と 0） で 番地 を 受け取って 番地 を 返します」)",
                            after[1].line)
        raise SuruError(f"「{word}です」の中には、{EXT_BLOCK_LINE_HELP}", ln.number)
    res = after[2:]
    if word in EXT_IO_WORDS:
        res = _io_result(res, word)
    # 定義の引数の名前は使わないので、「引数1」「引数2」… にする
    head: list[Token] = []
    for k, p in enumerate(_top_particles(before[:before.index(name)])):
        head += [Token(T_WORD, f"引数{k + 1}", p.line), p]
    head.append(name)
    sig = before + [toks[wa[0]]] + res
    define = head + [Token(T_KW, KW_TOWA, name.line), Token(T_WORD, KW_EXTERN, after[0].line), after[0]]
    return [Line(0, sig, ln.number, ln.closed), Line(0, define, ln.number, ln.closed)]


# 「以下は外部に出す関数です」の中の1行を直した文の頭の印(書けない字を含むので、書いたものとはぶつからない)
KW_EXPORT_MARK = "\x00外部に出す"
EXPORT_LINE_HELP = "1行に1つ、「二倍する は 「nibai」」のように、このファイルの関数の名前と C の名前を書きます"


def opens_export_block(ln: Line) -> bool:
    """「以下は外部に出す関数です」だけの行か(#208)"""
    toks = nosep(ln.tokens)
    return len(toks) == 1 and is_kw(toks[0], KW_IKA_EXPORT)


def _export_block(lines: list[Line], i: int) -> tuple[list[Line], int]:
    """「以下は外部に出す関数です」から「以上です」までを、1行ずつ「印 名前 「C の名前」」の文にする(#208)。
    i は頭の行の位置。直した行と、「以上」の次の位置を返す(Go 版の exportBlock と同じ)"""
    ln = lines[i]
    word = KW_IKA_EXPORT
    if ln.indent:
        raise SuruError(f"「{word}です」は一番外(字下げなし)に書きます", ln.number)
    i += 1
    out: list[Line] = []
    names: dict[str, int] = {}
    syms: dict[str, int] = {}
    deep = i < len(lines) and lines[i].indent > 0
    while i < len(lines) and not is_ijou(lines[i]):
        b = lines[i]
        if deep and b.indent == 0:
            break
        ts = nosep(b.tokens)
        if ts and ts[-1].kind == T_PERIOD:
            ts = ts[:-1]
        if len(ts) != 3 or not is_kw(ts[1], KW_WA) or ts[2].kind != T_STR:
            raise SuruError(f"「{word}です」の中には、{EXPORT_LINE_HELP}", b.number)
        if ts[0].kind != T_CALL:
            raise SuruError(f"「{ts[0].value}」は関数ではないので、外部に出せません(出せるのは「…する」の関数です)", ts[0].line)
        name, sym = ts[0].value, ts[2].value
        if name in names:
            raise SuruError(f"「{name}」がまとまりの中で2回書かれています({names[name]}行目と{b.number}行目)", b.number)
        if sym in syms:
            raise SuruError(f"C の名前「{sym}」がまとまりの中で2回書かれています({syms[sym]}行目と{b.number}行目)", b.number)
        names[name] = b.number
        syms[sym] = b.number
        out.append(Line(0, [Token(T_KW, KW_EXPORT_MARK, ts[0].line), ts[0], ts[2]], b.number, b.closed))
        i += 1
    if i >= len(lines) or not is_ijou(lines[i]):
        raise SuruError(f"「{word}です」を閉じる「{KW_IJOU}」がありません(最後の関数の行の後に「{KW_IJOU}」だけの行を書きます)",
                        ln.number)
    if not out:
        raise SuruError(f"「{word}です」と「{KW_IJOU}」の間に関数がありません", ln.number)
    return out, i + 1


def expand_externs(lines: list[Line]) -> list[Line]:
    """外部の関数の1行の書き方とまとまりを、型の宣言と定義の2行ずつにする(一番外だけ)。
    他の言語に出す関数のまとまり(#208)は、1行ずつの文にする"""
    out: list[Line] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        toks = nosep(ln.tokens)
        if opens_export_block(ln):
            got, i = _export_block(lines, i)
            out.extend(got)
            continue
        if opens_ext_block(ln):
            word = toks[0].value
            if ln.indent:
                raise SuruError(f"「{word}です」は一番外(字下げなし)に書きます", ln.number)
            i += 1
            names: dict[str, int] = {}
            count = 0
            deep = i < len(lines) and lines[i].indent > 0
            while i < len(lines) and not is_ijou(lines[i]):
                b = lines[i]
                if deep and b.indent == 0:
                    break  # 深い行のまとまりの後に、頭と同じ字下げの行: 「以上」を書き忘れた
                pair = _extern_block_line(b, word)
                d = nosep(pair[1].tokens)
                name = d[_parser.find_top_level(d, KW_TOWA) - 1].value
                if name in names:
                    raise SuruError(f"「{name}」がまとまりの中で2回書かれています({names[name]}行目と{b.number}行目)", b.number)
                names[name] = b.number
                out.extend(pair)
                count += 1
                i += 1
            if i >= len(lines) or not is_ijou(lines[i]):
                raise SuruError(f"「{word}です」を閉じる「{KW_IJOU}」がありません(最後の関数の行の後に「{KW_IJOU}」だけの行を書きます)",
                                ln.number)
            if count == 0:
                raise SuruError(f"「{word}です」と「{KW_IJOU}」の間に関数がありません", ln.number)
            i += 1
            continue
        if ln.indent == 0:
            pair = _extern_one_line(ln)
            if pair is not None:
                out.extend(pair)
                i += 1
                continue
        out.append(ln)
        i += 1
    return out


def flatten(node: Node) -> list[Token]:
    """行とその深い行を1つのトークン列にする。行の切れ目には区切り(SEP)を入れる(場合分けで使う)"""
    return _parser.with_children(node.line.tokens, node.children)


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from . import parser as _parser
