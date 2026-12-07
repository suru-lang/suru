# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""対話モード(REPL)"""
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

from . import __version__
from .paths import SOURCE_SUFFIX
from .errors import SuruError, format_error
from .lexer import (
    CLOSE_PARENS, COMMENT_STARTS, KW_ELSE, KW_GA, KW_IF, KW_IJOU, KW_IKA, KW_IMPORT, KW_KATSU, KW_LAMBDA, KW_MATAHA,
    KW_PROVISO, KW_RETURN, KW_SOREKARA, KW_THEN, KW_TO, KW_TOWA, NAME_CLOSE, NAME_OPEN, OPEN_PARENS, PERIOD,
    QUASI_UNCLOSED, find_string_close, is_punct_line, nosep, split_lines,
)
from .nodes import Define, ExternLib, Import, TOP_LEVEL_ONLY, TraitDecl, TraitImpl, TypeDef, TypeSig
from .layout import build_layout, is_ijou, opens_case, opens_ext_block, opens_ika
from .externs import opens_export_block
from .parser import drop_tests, parse_program, try_parse_typedef
from .interp import Interpreter

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from .lexer import Line
    from .nodes import ParseContext


# ---------------------------------------------------------------------------
# コマンドライン
# ---------------------------------------------------------------------------


# 行がこの言葉で終われば、字下げした続きの行があるとみなし、空行で確定する
REPL_BLOCK = (KW_TOWA, KW_GA, KW_THEN, KW_ELSE)
# 行がこの言葉で終われば、次の行に続く
REPL_CONTINUE = (KW_PROVISO, KW_SOREKARA, KW_TO, KW_KATSU, KW_MATAHA)
# 対話モードのコマンド(「:」か全角の「：」で始める)。名前 → (別の名前, 説明)
REPL_COMMANDS = {
    "助け": (("help", "?"), "使い方を表示する"),
    "型": (("type", "t"), "式の型を表示する(実行はしない)  例: :型 3 を 二乗する"),
    "読む": (("load", "l"), "ファイルを読んで、その定義を使えるようにする  例: :読む 例.suru"),
    "一覧": (("names",), "この対話で定義した名前と型を表示する"),
    "終わる": (("quit", "q", "exit"), "対話モードを終わる(Ctrl-D でも終わる)"),
}
REPL_KEEP = (Define, TypeDef, TraitDecl, TraitImpl, TypeSig, Import, ExternLib)  # 次の入力の型の検査に残す文


def history_path() -> str:
    """対話モードの履歴を置くファイル。SURU_HISTORY で変えられる"""
    if os.environ.get("SURU_HISTORY"):
        return os.environ["SURU_HISTORY"]
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "suru", "history")


def _paren_depth(text: str) -> int:
    """文字列・名前・コメントの外で、閉じていない括弧の数"""
    depth, i, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        if c in ("「", NAME_OPEN):
            j = find_string_close(text, i) if c == "「" else text.find(NAME_CLOSE, i + 1)
            if j < 0:
                return depth + 1  # 文字列が閉じていない
            i = j + 1
            continue
        if c in COMMENT_STARTS:
            j = text.find("\n", i)
            if j < 0:
                break
            i = j
        elif c in OPEN_PARENS:
            depth += 1
        elif c in CLOSE_PARENS:
            depth -= 1
        i += 1
    return depth


def _ika_open(lines: list[Line]) -> bool:
    """「以上」で閉じていない「以下の手順です」があるか(対話モードで入力を待つため)。
    場合分けがまだ開いていれば、その後の「以上」は場合分けを閉じる「以上」と見る"""
    stack: list[tuple[str, int]] = []  # ("手順" か "場合", 字下げ)
    for ln in lines:
        if not nosep(ln.tokens):
            continue
        while stack and stack[-1][0] == "場合" and stack[-1][1] >= ln.indent:
            stack.pop()  # 字下げで閉じた場合分け(場合分けを閉じる「以上」は場合と同じ深い行)
        if is_ijou(ln):
            if stack:
                stack.pop()
        elif opens_ika(ln) or opens_ext_block(ln) or opens_export_block(ln):
            stack.append(("手順", ln.indent))
        elif opens_case(ln):
            stack.append(("場合", ln.indent))
    return any(kind == "手順" for kind, _ in stack)


class Repl:
    """対話モード。1つの入力(1行か、空行までの複数行)ごとに、型を調べてから実行し、値と型を表示する"""

    def __init__(self, checking: bool = True, out: Any = None) -> None:
        self.interp = Interpreter()
        self.interp.ctx.base_dir = os.getcwd()
        self.checking = checking
        self.out = out or print
        self.kept: list = []  # これまでに通った定義(次の入力の型の検査に使う)
        self.defined: list[str] = []  # この対話で定義した名前(定義した順)

    # --- 入力のまとまり ------------------------------------------------

    @staticmethod
    def complete(buf: list[str]) -> bool:
        """ここまでの行で1つの入力として確定するか"""
        text = "\n".join(buf)
        if _paren_depth(text) > 0:
            return False
        try:
            lines = split_lines(text)
        except SuruError as e:
            if QUASI_UNCLOSED in e.message:
                return False  # 「以下は【道】です」の「以上です」がまだない
            lines = []
        if _ika_open(lines):
            return False  # 「以下の手順です」の「以上」がまだない
        if is_punct_line(text):
            # 句読点の書き方: 「。」で終わるまで読む
            return text.rstrip().endswith(PERIOD) or not text.strip()
        first = buf[0].split()
        if first and first[-1] in REPL_BLOCK:
            return len(buf) > 1 and not buf[-1].strip()  # 字下げした続きの行は空行で確定
        last = buf[-1].split()
        return not (last and last[-1] in REPL_CONTINUE)

    # --- 実行 ------------------------------------------------------------

    def feed(self, source: str, base_dir: str | None = None) -> bool:
        """1つの入力を実行して結果を表示する。うまくいけば True。
        base_dir を渡すとファイルの読み込み(読み込むファイルはそこから探し、定義の型は表示しない)"""
        if not source.strip():
            return True
        try:
            return self._feed(source, base_dir)
        except SuruError as e:
            self.out(format_error(e, source))
        except RecursionError:
            self.out("エラー: 再帰が深すぎます")
        except KeyboardInterrupt:
            self.out("中断しました")
        return False

    def _parse(self, source: str, base_dir: str | None) -> tuple:
        ctx = self.interp.ctx.copy()
        if base_dir is not None:
            ctx.base_dir = base_dir
        return drop_tests(parse_program(source, ctx)), ctx  # 対話モードでは試験のまとまりと例を使わない(#193)

    def _check(self, program: list, ctx: ParseContext) -> tuple[dict, list]:
        """型を調べて、(式の文の id → 型, 新しい定義の型の宣言) を返す"""
        if not self.checking:
            return {}, []
        from suru_check import session_types

        names = [s.name for s in program if isinstance(s, Define)]
        # 定義し直した名前は、前の定義を外して調べる(対話モードでは後の定義で置き換わる)
        old = [s for s in self.kept if not (isinstance(s, (Define, TypeSig)) and s.name in names)]
        values = [s for s in program if not isinstance(s, (Define,) + TOP_LEVEL_ONLY)]
        try:
            types, sigs = session_types(old + program, ctx, values, list(dict.fromkeys(names)))
        except Exception as e:  # suru_check は suru を別のモジュールとして読み込むので、名前で見分ける
            if type(e).__name__ != "SuruError":
                raise
            raise SuruError(e.message, e.line) from None
        return {id(s): t for s, t in zip(values, types)}, sigs

    def _feed(self, source: str, base_dir: str | None) -> bool:
        program, ctx = self._parse(source, base_dir)
        types, sigs = self._check(program, ctx)
        names = [s.name for s in program if isinstance(s, Define)]
        if base_dir is not None:
            ctx.base_dir = self.interp.ctx.base_dir
        self.interp.ctx = ctx
        self.kept = [s for s in self.kept if not (isinstance(s, (Define, TypeSig)) and s.name in names)]
        self.kept += [s for s in program if isinstance(s, REPL_KEEP)]
        self._remember(source, program)
        for n in names:
            if n in self.defined:
                self.defined.remove(n)
            self.defined.append(n)
        if base_dir is None:
            for sig in sigs:
                self.out(sig)

        def show(v: Any, s: Any) -> None:
            text = self.interp.format(v)
            t = types.get(id(s))
            self.out(f"{text} は {t}" if t else text)

        self.interp.run_program(program, emit_stmt=show)
        return True

    def _remember(self, source: str, program: list) -> None:
        """次の入力の準クォートと導出のために、読み込んだファイルと型の定義の行を覚える"""
        ctx = self.interp.ctx
        for s in program:
            if isinstance(s, Import) and all(m.path != s.module.path for m in ctx.session_modules):
                ctx.session_modules = ctx.session_modules + [s.module]
        tds = [n for n in build_layout(split_lines(source))
               if n.line.quasi is None and n.line.derive is None and try_parse_typedef(n) is not None]
        if tds:
            ctx.session_nodes = tds + ctx.session_nodes

    # --- コマンド --------------------------------------------------------

    def command(self, line: str) -> bool:
        """「:型 …」などを行う。終わるなら False"""
        parts = line.strip()[1:].replace("　", " ").strip().split(None, 1)
        name = parts[0] if parts else ""
        arg = line.strip()[1:].strip(" 　")[len(name):].strip(" 　") if parts else ""
        cmd = next((k for k, (alts, _) in REPL_COMMANDS.items() if name == k or name in alts), None)
        if cmd is None:
            self.out(f"エラー: 「:{name}」というコマンドはありません(:助け で一覧を表示します)")
        elif cmd == "終わる":
            return False
        elif cmd == "助け":
            self.out(self.help_text())
        elif cmd == "型":
            self.show_type(arg)
        elif cmd == "読む":
            self.load(arg)
        elif cmd == "一覧":
            self.show_names()
        return True

    @staticmethod
    def help_text() -> str:
        lines = ["式を入力すると、型を調べてから実行し、「値 は 型」を表示します。",
                 "「とは」などで終わる行は続きがあるとみなし、空行で確定します。句読点の書き方は「。」で確定します。",
                 "定義し直すと、前の定義と置き換わります。Ctrl-C で入力の取り消しや実行の中断ができます。",
                 "コマンド(「:」は全角の「：」でも可):"]
        for k, (alts, desc) in REPL_COMMANDS.items():
            lines.append(f"  :{k}(:{' :'.join(alts)})  {desc}")
        return "\n".join(lines)

    def show_type(self, source: str) -> None:
        if not source:
            self.out("使い方: :型 式")
            return
        try:
            program, ctx = self._parse(source, None)
            checking, self.checking = self.checking, True
            try:
                types, sigs = self._check(program, ctx)
            finally:
                self.checking = checking
        except SuruError as e:
            self.out(format_error(e, source))
            return
        for sig in sigs:
            self.out(sig)
        for t in types.values():
            self.out(t)

    def load(self, path: str) -> None:
        if not path:
            self.out("使い方: :読む ファイル.suru")
            return
        path = os.path.expanduser(path.strip("「」\"'"))
        if not os.path.exists(path) and os.path.exists(path + SOURCE_SUFFIX):
            path += SOURCE_SUFFIX
        try:
            with open(path, encoding="utf-8") as f:
                source = f.read()
        except FileNotFoundError:
            self.out(f"エラー: ファイル「{path}」が見つかりません")
            return
        except (OSError, UnicodeDecodeError):
            self.out(f"エラー: ファイル「{path}」を読めません")
            return
        before = len(self.defined)
        if self.feed(source, os.path.dirname(os.path.abspath(path))):
            self.out(f"「{path}」を読みました(:一覧 で定義した名前と型を表示します)" if len(self.defined) > before
                     else f"「{path}」を読みました")

    def show_names(self) -> None:
        if not self.defined:
            self.out("まだ何も定義していません")
            return
        if not self.checking:
            self.out("\n".join(self.defined))
            return
        from suru_check import session_types

        try:
            _, sigs = session_types(list(self.kept), self.interp.ctx.copy(), [], self.defined)
        except Exception as e:
            if type(e).__name__ != "SuruError":
                raise
            self.out("\n".join(self.defined))
            return
        self.out("\n".join(sigs))

    # --- 補完 ------------------------------------------------------------

    def candidates(self) -> list[str]:
        names = set()
        for env in (self.interp.shared, self.interp.globals):
            names.update(n for n in env.vars if not n.startswith("\0"))
        names.update(":" + k for k in REPL_COMMANDS)
        names.update((KW_TOWA, KW_IF, KW_THEN, KW_ELSE, KW_PROVISO, KW_SOREKARA, KW_RETURN, KW_LAMBDA, KW_IMPORT, KW_IKA, KW_IJOU))
        return sorted(names)


def _setup_readline(r: Repl) -> None:
    """行の編集・履歴・補完(Tab)を使えるようにする。readline がなければ何もしない"""
    try:
        import readline
    except ImportError:
        return
    import atexit

    path = history_path()
    try:
        readline.read_history_file(path)
    except OSError:
        pass
    readline.set_history_length(1000)

    def save() -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            readline.write_history_file(path)
        except OSError:
            pass

    atexit.register(save)
    matches: list[str] = []

    def completer(text: str, state: int) -> str | None:
        if state == 0:
            matches[:] = [n for n in r.candidates() if n.startswith(text)]
        return matches[state] if state < len(matches) else None

    readline.set_completer(completer)
    readline.set_completer_delims(" \t\n　()（）[]［］「」、。")
    if "libedit" in (readline.__doc__ or ""):
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("tab: complete")


def repl(files: list[str] | None = None, checking: bool = True) -> None:
    r = Repl(checking)
    if sys.stdin.isatty():
        _setup_readline(r)
    print(f"「する」{__version__} 対話モード。:助け で使い方を表示します。Ctrl-D か :終わる で終わります。")
    for path in files or ():
        r.load(path)
    buf: list[str] = []
    while True:
        try:
            line = input("... " if buf else "する> ")
        except EOFError:
            print()
            return
        except KeyboardInterrupt:  # 入力の途中なら取り消す
            print()
            buf = []
            continue
        if not buf and line.strip()[:1] in (":", "："):
            if not r.command(line):
                return
            continue
        buf.append(line)
        if not r.complete(buf):
            continue
        source = "\n".join(buf)
        buf = []
        r.feed(source)

CHECK_FLAGS = ("--検査", "--check")  # 型の検査だけを行う(実行はしない)
DOC_FLAGS = ("--文書", "--doc")  # 公開の名前の API ドキュメントを出す(#209)
EXPAND_FLAGS = ("--展開", "--expand")  # 準クォートを展開したソースを表示する
NO_CHECK_FLAGS = ("--検査なし", "--no-check")  # 型の検査をせずに実行する
COMPILE_FLAGS = ("--翻訳", "--compile")  # バイナリにコンパイルする(suru_compile.py)
INTERPRETER_FLAGS = ("--インタプリタ", "--interpreter")  # コンパイルせずにインタプリタで動かす(#229)
REPL_FLAGS = ("--対話", "-i")  # ファイルを読んでから対話モードを始める
LINT_FLAGS = ("--点検", "--lint")  # lib/点検.suru(する で書いた点検)でファイルを調べる
FORMAT_FLAGS = ("--整える", "--format")  # lib/整形.suru で空白を整える(点検と同じバイナリ。#250)
TEST_FLAGS = ("--試験", "--test")  # 試験のまとまり・例・「…試験する」を動かす(#193)
GUIDE_FLAGS = ("--手引き", "--guide")  # AI の手引き(docs/AIの手引き.md)を出す(#262)
GUIDE_URL = "https://github.com/suru-lang/suru/blob/main/docs/AIの手引き.md"
LINT_SOURCE = "「点検」 を 読み込む\n点検内の点検実行する\n"
