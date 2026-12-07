# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""コマンドライン: suru コマンドの引数(実行・検査・点検・試験・翻訳・文書 など)"""
from __future__ import annotations

import contextlib
import os
import sys

from . import __version__
from .paths import LIB_DIR, SOURCE_SUFFIX
from .errors import JSON_FLAGS, SOURCES, SuruError, error_json, format_error
from .lexer import KW_EXAMPLE, MODULE_SEP
from .nodes import Define
from .parser import parse_program
from .doc import doc_command
from .loader import expand_source
from .values import apply_op
from .builtins.std import PROGRAM_ARGS
from .builtins.ffi import _FFI_BASE
from .interp import Interpreter, LIB_PRIMITIVES
from .repl import (
    CHECK_FLAGS, COMPILE_FLAGS, DOC_FLAGS, EXPAND_FLAGS, FORMAT_FLAGS, GUIDE_FLAGS, GUIDE_URL, INTERPRETER_FLAGS,
    LINT_FLAGS, LINT_SOURCE, NO_CHECK_FLAGS, REPL_FLAGS, TEST_FLAGS, repl,
)


def lint_lib_files() -> list[str]:
    """点検が使う lib のファイルの名前(点検.suru から「「X」 を 読み込む」をたどったものと 基本.suru)。
    キャッシュの名前はこのファイルだけで決めるので、ほかの lib のファイルを変えても作り直さない"""
    import re

    pattern = re.compile(r"^[ \t　]*「([^「」]+)」[ \t　]*を[ \t　]*読み込", re.M)
    found: set[str] = set()
    todo = ["点検", "基本"]
    while todo:
        name = todo.pop()
        path = os.path.join(LIB_DIR, name + SOURCE_SUFFIX)
        if name in found or not os.path.exists(path):
            continue
        found.add(name)
        with open(path, encoding="utf-8") as f:
            todo += pattern.findall(f.read())
    return sorted(n + SOURCE_SUFFIX for n in found)


def lint_binary() -> str | None:
    """点検をバイナリにしたもの。clang があれば初めに一度だけ作って、キャッシュに置く(点検が使う lib のファイルが変われば作り直す)。
    作れなければ None(インタプリタで動かす)"""
    import hashlib

    from . import compile as suru_compile

    cc = suru_compile.find_cc()
    if cc is None or os.environ.get("SURU_LINT_INTERP"):
        return None
    h = hashlib.sha256((__version__ + cc + "-O0").encode())
    for name in lint_lib_files():
        with open(os.path.join(LIB_DIR, name), "rb") as f:
            h.update(name.encode() + b"\0" + f.read())
    with open(suru_compile.RUNTIME, "rb") as f:
        h.update(f.read())
    cache = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"), "suru")
    # 点検は手元で動かすものなので、SURU_TARGET で別の OS 向けにしていても手元向けに作る(Go 版の lintbin と同じ)
    saved_target = os.environ.pop("SURU_TARGET", None)
    try:
        name = os.path.join(cache, f"点検-{h.hexdigest()[:16]}")
        exe = suru_compile.exe_path(name)
        if os.path.exists(exe):
            return exe
        try:
            os.makedirs(cache, exist_ok=True)
            ir = suru_compile.compile_source(LINT_SOURCE, LIB_DIR, os.path.join(LIB_DIR, "点検実行.suru"), True)
            ll = f"{name}.{os.getpid()}.ll"
            with open(ll, "w", encoding="utf-8") as f:
                f.write(ir)
            tmp = f"{name}.{os.getpid()}.tmp"
            # -O0 で作る: -O2 より早くでき、点検の速さはほとんど変わらない(Go 版の lintbin と同じ。#250)
            suru_compile.build(ll, tmp, "-O0")
            os.remove(ll)
            os.replace(suru_compile.exe_path(tmp), exe)
        except Exception as e:  # suru_compile は suru を別のモジュールとして読み込むので、名前で見分ける
            if type(e).__name__ != "SuruError" and not isinstance(e, OSError):
                raise
            return None
        return exe if os.path.exists(exe) else None
    finally:
        if saved_target is not None:
            os.environ["SURU_TARGET"] = saved_target


def lint(paths: list[str]) -> int:
    """「suru --点検 a.suru b.suru」: 知らせを「道:行:桁: 規則: 説明」で表示する。知らせがあれば 1"""
    import subprocess

    os.environ.setdefault("SURU_LIB", LIB_DIR)  # 「読み込んで 使う」ファイルの中の名前を調べるのに使う
    suruc = None if os.environ.get("SURU_LINT_INTERP") else bundled_suruc()
    if suruc:  # 同梱の Go 版で点検を作るほうが速い(最初の1回が約 18 秒 → 約 3 秒。#250)
        return subprocess.call([suruc, "--点検", *paths])
    exe = lint_binary()
    if exe is not None:
        return subprocess.call([exe, *paths])
    PROGRAM_ARGS[:] = paths
    interp = Interpreter()
    interp.ctx.base_dir = LIB_DIR
    try:
        interp.run(LINT_SOURCE, emit=lambda v: None)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    except SuruError as e:
        print(format_error(e, LINT_SOURCE), file=sys.stderr)
        return 1
    return 0


TEST_SUFFIX = "試験する"  # 試験/ のファイルの「…試験する」(引数なし)も試験(kumu 試験 と同じ)
SKIP_DIRS = ("出力",)


def test_files(path: str) -> list[str]:
    """道がファイルならそれ、フォルダなら下の .suru(出力/ と . で始まるフォルダは除く)"""
    if not os.path.isdir(path):
        return [path]
    found = []
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        found += [os.path.join(root, f) for f in sorted(files) if f.endswith(SOURCE_SUFFIX)]
    return found


def collect_tests(program: list) -> list[Define]:
    """ファイルの試験: 試験のまとまり・例・一番外の「…試験する」(引数なし)を書いた順に"""
    out = []
    for s in program:
        if isinstance(s, Define) and (s.test or s.is_function and not s.params and s.name.endswith(TEST_SUFFIX)
                                      and MODULE_SEP not in s.name):
            out.append(s)
    return out


def test_label(d: Define) -> str:
    """試験の表示の名前: 試験のまとまりは「二倍」、例は「二倍するの例(4行)」、ほかは定義の名前"""
    if d.example is not None:
        return f"{d.test}({d.line}行)"
    return d.test or d.name


def run_one_test(interp: "Interpreter", d: Define, path: str) -> str | None:
    """試験を1つ行う。合格なら None、不合格なら理由(試験が書いた出力は呼ぶ側が集める)"""
    try:
        if d.example is not None:
            actual = interp.eval(d.example[0], interp.globals)
            expected = interp.eval(d.example[1], interp.globals)
            if apply_op("==", actual, expected, d.line):
                return None
            return (f"{path}:{d.line}: 等しくありません: 期待は {interp.format(expected)} / 実際は {interp.format(actual)}")
        fn = interp.force(interp.globals.lookup(d.name, d.line))
        interp.perform(interp.call(fn, {}, d.line))
        return None
    except SystemExit as e:
        return "" if e.code else None
    except SuruError as e:
        return format_error(e, SOURCES.get(path))
    except RecursionError:
        return DEEP_RECURSION_MESSAGE


def run_tests(args: list[str]) -> int:
    """「suru --試験 ファイルかフォルダ … [名前 …]」: 試験のまとまり・例・「…試験する」を動かす。
    道でない引数は名前の一部で、どれかを含む試験(か、それを含む道のファイル)だけを動かす。不合格があれば 1"""
    import io

    paths = [a for a in args if os.path.exists(a)]
    filters = [a for a in args if not os.path.exists(a)]
    if not paths:
        print("使い方: suru --試験 ファイルかフォルダ … [名前 …]", file=sys.stderr)
        return 2
    files = [f for p in paths for f in test_files(p)]
    passed = failed = 0
    for file in files:
        with open(file, encoding="utf-8") as f:
            source = f.read()
        base_dir = os.path.dirname(os.path.abspath(file))
        buf = io.StringIO()
        try:
            with contextlib.redirect_stderr(buf):
                ok = type_check(source, base_dir, file)
            interp = Interpreter()
            interp.ctx.base_dir = base_dir
            interp.ctx.path = os.path.abspath(file)
            program = parse_program(source, interp.ctx) if ok else []
        except SuruError as e:
            buf.write(format_error(e, source) + "\n")
            ok = False
        if not ok:
            print(f"✗ {file}(読めません)")
            print(indent_text(buf.getvalue().rstrip("\n")))
            failed += 1
            continue
        tests = [d for d in collect_tests(program)
                 if not filters or any(x in test_label(d) or x in file for x in filters)]
        if not tests:
            continue
        _FFI_BASE[0] = base_dir
        # lib/標準.suru などそのものの試験では、そのファイルの組み込みも使う(読み込んだときと同じ)
        interp.globals.vars.update((b.name, b) for b in LIB_PRIMITIVES.get(os.path.abspath(file), ()))
        interp.load_program(program, interp.globals)
        for d in tests:
            with captured_output() as out:
                reason = run_one_test(interp, d, file)
            if reason is None:
                print(f"✓ {file} {test_label(d)}")
                passed += 1
                continue
            print(f"✗ {file} {test_label(d)}")
            text = (out[0] + (reason + "\n" if reason else "")).rstrip("\n")
            if text:
                print(indent_text(text))
            failed += 1
    if passed == 0 and failed == 0:
        print(f"試験が見つかりません(「以下は「名前」の試験です」・「{KW_EXAMPLE} … は … です」・「…{TEST_SUFFIX}」を書きます)",
              file=sys.stderr)
        return 0
    print(f"\n合格 {passed}・不合格 {failed}")
    return 1 if failed else 0


@contextlib.contextmanager
def captured_output():
    """試験が書いた標準出力と標準エラーを集める(「低水準書込する」で直接書いたものも)。out[0] に入れる"""
    import tempfile

    out = [""]
    sys.stdout.flush()
    sys.stderr.flush()
    saved = os.dup(1), os.dup(2)
    with tempfile.TemporaryFile() as tmp:
        os.dup2(tmp.fileno(), 1)
        os.dup2(tmp.fileno(), 2)
        try:
            yield out
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            os.close(saved[0])
            os.close(saved[1])
            tmp.seek(0)
            out[0] = tmp.read().decode("utf-8", "replace")


def indent_text(s: str) -> str:
    return "    " + s.replace("\n", "\n    ")


def type_check(source: str, base_dir: str = ".", path: str = "", as_json: bool = False) -> bool:
    """型を調べる。間違いがあれば表示して False(as_json なら1行の JSON で)"""
    from .check import check

    try:
        check(source, base_dir, path)
    except Exception as e:  # suru_check は suru を別のモジュールとして読み込むので、名前で見分ける
        if type(e).__name__ != "SuruError":
            raise
        print(error_json(e, "型", path) if as_json else format_error(e, source), file=sys.stderr)
        return False
    return True


def bundled_suruc() -> str | None:
    """pip の OS ごとの wheel で suru と一緒に入った Go 版の suruc の道(#229)。なければ None。
    suru と同じフォルダ(venv の bin/ など)にあるものだけを使い、PATH のほかの版は使わない。
    `python3 suru.py` で動かしたとき(リポジトリのまま)は使わない。
    SURU_SURUC で道を決められ(空なら使わない)、SURU_INTERPRETER=1 なら使わない"""
    if os.environ.get("SURU_INTERPRETER") == "1":
        return None
    given = os.environ.get("SURU_SURUC")
    if given is not None:
        return given or None
    launcher = sys.argv[0] if sys.argv else ""
    name = os.path.basename(launcher).lower()
    if name not in ("suru", "suru.exe", "suru-script.py"):
        return None
    exe = os.path.join(os.path.dirname(os.path.abspath(launcher)), "suruc.exe" if os.name == "nt" else "suruc")
    return exe if os.path.isfile(exe) else None


# suruc --実行準備 の「ここではコンパイルできないので、インタプリタで動かす」の終了コード(cmd/suruc/run.go と同じ)
EXIT_NEED_INTERPRETER = 3


def run_compiled(suruc: str, path: str, args: list[str], checking: bool, as_json: bool) -> int | None:
    """suruc でキャッシュにバイナリを用意して、それに置き換わる(Windows では終わるまで待つ)。
    インタプリタで動かすべきときは None。検査やコンパイルのエラーなら、その終了コード"""
    import subprocess

    cmd = [suruc, "--実行準備"] + ([] if checking else ["--検査なし"]) + (["--json"] if as_json else []) + [path]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    if r.returncode == EXIT_NEED_INTERPRETER:
        return None
    if r.returncode != 0:
        return r.returncode
    exe = r.stdout.strip()
    sys.stdout.flush()
    sys.stderr.flush()
    if as_json:  # 実行時のエラーも、インタプリタと同じ1行の JSON で(runtime/suru_rt.c の fail_msg)
        os.environ["SURU_ERROR_JSON"] = path
    if os.name == "nt":
        return subprocess.call([exe] + args)
    os.execv(exe, [exe] + args)
    return 1  # 戻ってこない


def subprocess_call(cmd: list[str]) -> int:
    import subprocess

    return subprocess.call(cmd)


def suruc_check(suruc: str, path: str, as_json: bool) -> bool:
    """同梱の suruc で型を調べる(エラーの文と JSON は Python 版と同じ。tests/test_go_compiler.py が確かめる)"""
    import subprocess

    cmd = [suruc, "--検査"] + (["--json"] if as_json else []) + [path]
    return subprocess.run(cmd, stdout=subprocess.DEVNULL).returncode == 0


def _take_json_flag(argv: list[str]) -> tuple[list[str], bool]:
    """プログラムのファイルの前にある --json を取り除く(後ろの引数はプログラムに渡すので、そのまま)"""
    out, found, k = argv[:1], False, 1
    while k < len(argv) and argv[k].startswith("-"):
        if argv[k] in JSON_FLAGS:
            found = True
        else:
            out.append(argv[k])
        k += 1
    return out + argv[k:], found


# 再帰の深さの上限(#152)。Python 3.12 からは Python の関数を呼ぶたびに C のスタックを使わないので、
# 大きくしても止まらない(する の 1 段はおよそ Python の 3〜4 段で、20万段ほど。1 段におよそ 4KB のメモリを使う)。それより前は C のスタックがあふれないように小さくしておく
RECURSION_LIMIT = 1_000_000 if sys.version_info >= (3, 12) else 10000
DEEP_RECURSION_MESSAGE = "再帰が深すぎます(もっと深い再帰は、suruc か suru --翻訳 でコンパイルすると動きます)"


def print_guide() -> int:
    """AI の手引きを出す。リポジトリでは docs/ の、pip で入れたときは suru_data/docs/ のもの。
    なければ同梱の suruc(手引きを埋め込んでいる)に任せる"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # suru_lang/ の1つ上
    for base in (here, os.path.join(here, "suru_data")):
        path = os.path.join(base, "docs", "AIの手引き.md")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                sys.stdout.write(f.read())
            return 0
    suruc = bundled_suruc()
    if suruc:
        return subprocess_call([suruc, "--手引き"])
    print(f"AI の手引きが見つかりません({GUIDE_URL} にあります)", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    sys.setrecursionlimit(RECURSION_LIMIT)
    if len(argv) >= 2 and argv[1] in ("--version", "--版"):
        print(f"する {__version__}")
        return 0
    if len(argv) >= 2 and argv[1] in GUIDE_FLAGS:
        return print_guide()
    if len(argv) >= 2 and argv[1] in COMPILE_FLAGS:
        suruc = bundled_suruc()
        if suruc:  # 同じ IR を出す Go 版のほうが速い
            return subprocess_call([suruc] + argv[2:])
        from . import compile as suru_compile

        return suru_compile.main(argv[:1] + argv[2:])
    if len(argv) >= 2 and argv[1] in LINT_FLAGS:
        paths = [a if a not in JSON_FLAGS else "--json" for a in argv[2:]]
        if not [a for a in paths if a != "--json"]:
            print("使い方: suru --点検 [--json] ファイル.suru …", file=sys.stderr)
            return 2
        return lint(paths)
    if len(argv) >= 2 and argv[1] in FORMAT_FLAGS:
        if not [a for a in argv[2:] if not a.startswith("--")]:
            print("使い方: suru --整える [--確認] [--出力] ファイル.suru …", file=sys.stderr)
            return 2
        return lint(["--整える", *argv[2:]])
    if len(argv) >= 2 and argv[1] in TEST_FLAGS:
        return run_tests(argv[2:])
    if len(argv) >= 2 and argv[1] in DOC_FLAGS:
        return doc_command(argv[2:])
    argv, as_json = _take_json_flag(argv)
    if len(argv) >= 2 and argv[1] in EXPAND_FLAGS:
        if len(argv) != 3:
            print("使い方: suru --展開 ファイル.suru", file=sys.stderr)
            return 2
        with open(argv[2], encoding="utf-8") as f:
            source = f.read()
        try:
            sys.stdout.write(expand_source(source, os.path.dirname(os.path.abspath(argv[2])), argv[2]))
        except SuruError as e:
            print(error_json(e, "構文", argv[2]) if as_json else format_error(e, source), file=sys.stderr)
            return 1
        return 0
    if len(argv) >= 2 and argv[1] in CHECK_FLAGS:
        rest = [a for a in argv[2:] if a not in JSON_FLAGS]
        as_json = as_json or len(rest) < len(argv) - 2
        if len(rest) != 1:
            print("使い方: suru --検査 [--json] ファイル.suru", file=sys.stderr)
            return 2
        suruc = bundled_suruc()
        if suruc:
            return subprocess_call([suruc, "--検査"] + (["--json"] if as_json else []) + rest)
        with open(rest[0], encoding="utf-8") as f:
            source = f.read()
        try:
            if not type_check(source, os.path.dirname(os.path.abspath(rest[0])), rest[0], as_json):
                return 1
        except RecursionError:
            e = SuruError(DEEP_RECURSION_MESSAGE, None)
            print(error_json(e, "型", rest[0]) if as_json else format_error(e, source), file=sys.stderr)
            return 1
        if not as_json:
            print("型の検査で問題は見つかりませんでした")
        return 0
    checking = True
    interpreter = False  # --インタプリタ: コンパイルせずに Python のインタプリタで動かす(#229)
    while len(argv) >= 2 and argv[1] in NO_CHECK_FLAGS + INTERPRETER_FLAGS:
        if argv[1] in NO_CHECK_FLAGS:
            checking = False
        else:
            interpreter = True
        argv = argv[:1] + argv[2:]
    if len(argv) >= 2 and argv[1] in REPL_FLAGS:
        repl(argv[2:], checking)  # ファイルを読んでから対話モードを始める
        return 0
    if len(argv) < 2:
        repl(checking=checking)
        return 0
    # 同梱の suruc があれば、コンパイルして動かす(2回目からはキャッシュのバイナリ)。
    # C コンパイラがない・kumu の Cソース を使うときは、このままインタプリタで動かす
    suruc = None if interpreter else bundled_suruc()
    if suruc:
        code = run_compiled(suruc, argv[1], argv[2:], checking, as_json)
        if code is not None:
            return code
    with open(argv[1], encoding="utf-8") as f:
        source = f.read()
    PROGRAM_ARGS[:] = argv[2:]
    base_dir = os.path.dirname(os.path.abspath(argv[1]))

    def report(e: Exception, kind: str) -> int:
        print(error_json(e, kind, argv[1]) if as_json else format_error(e, source), file=sys.stderr)
        return 1

    # 実行の前に必ず型を調べる(間違いがあれば実行しない)。同梱の suruc があれば、そちらで速く調べる
    suruc = bundled_suruc() if checking else None
    if suruc:
        if not suruc_check(suruc, argv[1], as_json):
            return 1
        checking = False
    try:
        if checking and not type_check(source, base_dir, argv[1], as_json):
            return 1
    except SuruError as e:  # 構文のエラー
        return report(e, "構文")
    except RecursionError:
        return report(SuruError(DEEP_RECURSION_MESSAGE, None), "型")
    interp = Interpreter()
    interp.ctx.base_dir = base_dir
    interp.ctx.path = os.path.abspath(argv[1])
    try:
        interp.run(source, emit=lambda v: print(interp.format(v)))
    except SuruError as e:
        return report(e, "実行")
    except RecursionError:
        # Python のトレースバックではなく、する のエラーとして知らせる
        return report(SuruError(DEEP_RECURSION_MESSAGE, None), "実行")
    return 0


def cli() -> None:
    """pip で入れたときの「suru」コマンド"""
    if os.name == "nt":
        # Windows でパイプやファイルに出すと cp1252 などになり、日本語を書けない。
        # コンパイルしたプログラム(UTF-8 のマニフェスト)と同じく UTF-8 で読み書きする
        for f in (sys.stdin, sys.stdout, sys.stderr):
            if f is not None and hasattr(f, "reconfigure") and (f.encoding or "").lower() not in ("utf-8", "utf8"):
                f.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv))
