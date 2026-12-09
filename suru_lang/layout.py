# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""レイアウト(オフサイドルール): 字下げで行をまとめ、「以下…以上」を閉じる"""
from __future__ import annotations

from dataclasses import dataclass, field

from .lexer import T_DO, T_KW
from .errors import SuruError
from .lexer import (
    CONTINUATION_KEYWORDS, EXT_BLOCK_WORDS, IKA_WORDS, KW_GA, KW_IF, KW_IJOU, Line, Token, is_kw, is_test_head,
    nosep,
)


# ---------------------------------------------------------------------------
# レイアウト(オフサイドルール)
# ---------------------------------------------------------------------------


@dataclass
class Node:
    line: Line
    children: list["Node"] = field(default_factory=list)


def build_layout(lines: list[Line]) -> list[Node]:
    """インデントに従って行を木構造にまとめる"""
    lines = _externs.expand_externs(lines)
    pos = 0

    def block(min_indent: int) -> list[Node]:
        nonlocal pos
        nodes: list[Node] = []
        if pos >= len(lines):
            return nodes
        indent = lines[pos].indent
        while pos < len(lines):
            ln = lines[pos]
            if ln.indent < indent:
                if ln.indent >= min_indent:
                    raise SuruError("インデントがそろっていません", ln.number)
                break
            if ln.indent > indent:
                raise SuruError("予期しないインデントです", ln.number)
            pos += 1
            node = Node(ln)
            if (not ln.closed or opens_ika(ln)) and pos < len(lines) and lines[pos].indent > indent:
                node.children = block(indent + 1)
            # 行頭が ならば/そうでなければ の行は前の文の続き。
            # 「… ならば 以下の手順です」の後は、深い行の「以上」で閉じていれば続ける(#190)
            first = ln.tokens[0]
            if (nodes and not ln.closed and not nodes[-1].line.closed and first.kind == T_KW and first.value in CONTINUATION_KEYWORDS
                    and (not opens_ika(nodes[-1].line) or ika_closed_deep(nodes[-1]))):
                prev = nodes[-1]
                prev.children.append(node)
            else:
                nodes.append(node)
        return nodes

    top = block(0)
    if lines and lines[0].indent != 0:
        raise SuruError("最初の行はインデントできません", lines[0].number)
    return close_ijou(top)


def opens_ika(ln: Line) -> bool:
    """「… とは 以下の手順です」で終わる行か(「以下は「二倍」の試験です」だけの行も)"""
    toks = nosep(ln.tokens)
    return bool(toks) and toks[-1].kind == T_KW and (toks[-1].value in IKA_WORDS or is_test_head(toks[-1]) and len(toks) == 1)


def opens_ext_block(ln: Line) -> bool:
    """「以下は外部の入出力動作です」「以下は外部の関数です」(「以下の外部の…」も)だけの行か"""
    toks = nosep(ln.tokens)
    return len(toks) == 1 and toks[0].kind == T_KW and toks[0].value in EXT_BLOCK_WORDS


def ika_closed_deep(n: Node) -> bool:
    """「以下の手順です」の行で、深い行の「以上」で既に閉じているか(その後の続きの行は式の続き)"""
    return any(is_ijou(c.line) for c in n.children)


def is_ijou(ln: Line) -> bool:
    """「以上」だけの行(文)か"""
    toks = nosep(ln.tokens)
    return len(toks) == 1 and is_kw(toks[0], KW_IJOU)


def opens_case(ln: Line) -> bool:
    """「もし 値 が」で終わる行か(次の深い行が場合)"""
    toks = nosep(ln.tokens)
    return len(toks) > 1 and is_kw(toks[-1], KW_GA) and any(is_kw(t, KW_IF) for t in toks)


def _ijou_then_more(n: Node) -> None:
    """「以上」の後に同じ深さで文が続くなら、そう知らせる(場合分けを閉じる「以上」は場合と同じ深い行にあるので、ここには来ない)"""
    kids = n.children
    for k in range(len(kids) - 1):
        if is_ijou(kids[k].line):
            raise SuruError(f"「{KW_IJOU}」の後に文があります(手順の文は「{KW_IJOU}」の前に書きます)",
                            kids[k + 1].line.number)


def _ika_missing(n: Node) -> SuruError:
    word = nosep(n.line.tokens)[-1].value
    return SuruError(f"「{word}です」を閉じる「{KW_IJOU}」がありません(手順の最後の文の後に「{KW_IJOU}」だけの行を書きます)",
                     n.line.number)


def close_ijou(nodes: list[Node]) -> list[Node]:
    """「以下の手順です」の行に、「以上」までの文を深い行としてまとめる(「以上」の行は取り除く)。
    文は深い行か、同じ字下げで続く行(句読点の書き方では続く文)。「以上」は最後の深い行か、頭と同じ字下げの行"""
    out: list[Node] = []
    i = 0
    while i < len(nodes):
        n, i = _close_one(nodes, i)
        out.append(n)
    return out


def _close_one(nodes: list[Node], i: int) -> tuple[Node, int]:
    n = nodes[i]
    i += 1
    n.children = close_ijou(n.children)
    if not opens_ika(n.line):
        return n, i
    j = next((k for k, c in enumerate(n.children) if is_ijou(c.line)), None)
    if j is not None and j < len(n.children) - 1 and not is_test_head(nosep(n.line.tokens)[-1]) and all(
            nosep(c.line.tokens)[0].kind == T_KW and nosep(c.line.tokens)[0].value in CONTINUATION_KEYWORDS
            for c in n.children[j + 1:]):
        # 「もし … ならば 以下の手順です」+ 深い行 + 「以上」の後に「そうでなければ …」(#190):
        # 手順の文を DO の字句にして行に入れ、続きの行を深い行として残す
        body, rest = n.children[:j], n.children[j + 1:]
        if not body:
            word = nosep(n.line.tokens)[-1].value
            raise SuruError(f"「{word}です」と「{KW_IJOU}」の間に文がありません", n.line.number)
        toks = n.line.tokens
        k = max(x for x, t in enumerate(toks) if t.kind == T_KW and t.value in IKA_WORDS)
        do = Token(T_DO, body, toks[k].line, toks[k].value)
        n.line = Line(n.line.indent, list(toks[:k]) + [do] + list(toks[k + 1:]), n.line.number, n.line.closed)
        n.children = rest
        return n, i
    if n.children:
        if is_ijou(n.children[-1].line):
            n.children.pop()
        elif i < len(nodes) and is_ijou(nodes[i].line):
            i += 1
        else:
            _ijou_then_more(n)
            raise _ika_missing(n)
    else:
        body: list[Node] = []
        while i < len(nodes) and not is_ijou(nodes[i].line):
            m, i = _close_one(nodes, i)
            body.append(m)
        if i >= len(nodes):
            raise _ika_missing(n)
        i += 1
        n.children = body
    if not n.children:
        word = nosep(n.line.tokens)[-1].value
        raise SuruError(f"「{word}です」と「{KW_IJOU}」の間に文がありません", n.line.number)
    return n, i


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from . import externs as _externs
