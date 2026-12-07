# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""外部の関数(FFI): ctypes で C の関数を呼ぶ。C から呼び戻す番地も"""
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

from ..errors import SuruError
from ..lexer import KW_TO, WO
from ..nodes import Define, ListLit, ParseContext, Str
from ..parser import parse_program
from ..loader import C_STRUCT_FFI, PROJECT_CONFIG, find_packages, kumu_home
from ..values import ACTION_TYPES, Action, Address, Builtin, FUNCTION_TYPES, Record, format_value
from .std import C_SCALARS, STD_PRIMITIVES, _addr, _c_encode, _serialize, _signed_addr, _str
from .thread import THREAD_PRIMITIVES, _PipeChan, _need_chan

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from ..interp import Interpreter
    from ..nodes import Extern


# ---------------------------------------------------------------------------
# 外部の関数(FFI)。インタプリタは ctypes で C の呼び出し規約の関数を呼ぶ
# ---------------------------------------------------------------------------

INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1
MIN_COMPILED_INT, MAX_COMPILED_INT = -(1 << 62), (1 << 62) - 1  # コンパイルしたプログラムの整数の範囲
_FFI_LIBS: dict = {}


_NO_PKGCONFIG_LIBS = {"c", "m", "pthread", "dl", "rt"}  # どこにでもある C のライブラリ
_PKGCONFIG_CACHE: dict[str, str] = {}


def _pkgconfig_libdir(name: str) -> str:
    """短い名前のライブラリ(lib名前.so・.dylib)があるフォルダを、pkg-config の「lib名前」か「名前」の
    libdir から探す(Homebrew の /opt/homebrew/lib など)。見つからなければ ""。Go 版の PkgConfigLibDir と同じ"""
    import shutil
    import subprocess

    if name in _NO_PKGCONFIG_LIBS or "/" in name or "\\" in name:
        return ""
    if name in _PKGCONFIG_CACHE:
        return _PKGCONFIG_CACHE[name]
    found = ""
    pc = next((shutil.which(c) for c in (os.environ.get("PKG_CONFIG", ""), "pkg-config", "pkgconf") if c and shutil.which(c)), None)
    if pc:
        for module in (f"lib{name}", name):
            try:
                r = subprocess.run([pc, "--variable=libdir", module], capture_output=True, text=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                break
            d = r.stdout.strip()
            if r.returncode == 0 and d and any(os.path.exists(os.path.join(d, f"lib{name}{ext}")) for ext in (".so", ".dylib", ".a")):
                found = d
                break
    _PKGCONFIG_CACHE[name] = found
    return found


def _pkgconfig_lib_file(name: str) -> str | None:
    """pkg-config のフォルダにある lib名前 の共有ライブラリのファイル(なければ None)"""
    d = _pkgconfig_libdir(name)
    for ext in (".dylib", ".so") if sys.platform == "darwin" else (".so", ".dylib"):
        if d and os.path.exists(os.path.join(d, f"lib{name}{ext}")):
            return os.path.join(d, f"lib{name}{ext}")
    return None


def _default_lib_file(name: str) -> str:
    """見つからなかったライブラリの、OS ごとのふつうのファイル名"""
    if sys.platform == "win32":
        return f"{name}.dll"
    return f"lib{name}.so"


def _ffi_lib(path: str, line: int) -> Any:
    """ライブラリを開く(同じものは一度だけ)。短い名前(「m」)は OS の探し方で探し、なければ pkg-config で"""
    import ctypes
    import ctypes.util

    if path in _FFI_LIBS:
        return _FFI_LIBS[path]
    if sys.platform == "win32" and path in ("c", "m", "dl", "rt", "pthread"):
        path = "msvcrt"  # C の標準のライブラリは1つにまとまっている
    found = path if os.path.isabs(path) else ctypes.util.find_library(path) or _pkgconfig_lib_file(path) or _default_lib_file(path)
    try:
        lib = ctypes.CDLL(found, use_errno=True)
    except OSError as e:
        raise SuruError(f"外部のライブラリ「{path}」を開けません({e})", line) from None
    _FFI_LIBS[path] = lib
    return lib


# kumu の「Cソース」: プロジェクトと依存の C のソースを共有ライブラリにして、外部の関数を探すところに足す
# (cmd/kumu/csrc.go と同じ設定を読む。作ったものは kumu_home()/C/ に置き、中身が同じなら作り直さない)
_PROJECT_C: dict = {}  # プロジェクトのフォルダ → 開いたライブラリ(なければ None)
_FFI_BASE = [""]  # 動かしているプログラムのフォルダ(Interpreter.run が決める)


def _config_strings(path: str) -> dict:
    """組.suru の文字列か、それを と でつないだ項目(名前 → 文字列のリスト)"""
    try:
        with open(path, encoding="utf-8") as f:
            program = parse_program(f.read(), ParseContext())
    except (OSError, SuruError):
        return {}
    out = {}
    for s in program:
        if isinstance(s, Define) and isinstance(s.body, Str):
            out[s.name] = [s.body.value]
        elif isinstance(s, Define) and isinstance(s.body, ListLit) and all(isinstance(x, Str) for x in s.body.items):
            out[s.name] = [x.value for x in s.body.items]
    return out


def _expand_flags(items: list, key: str, project: str, line: int) -> list:
    """${名前} を環境変数にして、空白で分ける(Go の expandFlags と同じ)"""
    import re

    out = []
    for it in items:
        for name in re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", it):
            if name not in os.environ:
                raise SuruError(f"「{project}」の{key}「{it}」に使う環境変数「{name}」がありません", line)
        out.extend(re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.environ[m.group(1)], it).split())
    return out


def _project_root(base_dir: str) -> str | None:
    d = os.path.abspath(base_dir or ".")
    while True:
        if os.path.exists(os.path.join(d, PROJECT_CONFIG)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def _project_c_lib(base_dir: str, line: int) -> Any:
    """base_dir のプロジェクトと依存の Cソース から作った共有ライブラリ(なければ None)"""
    import ctypes
    import hashlib
    import glob
    import shutil
    import subprocess

    root = _project_root(base_dir)
    if root is None:
        return None
    if root in _PROJECT_C:
        return _PROJECT_C[root]
    _PROJECT_C[root] = None
    dirs = [root] + [d for d in find_packages(root).values() if os.path.abspath(d) != root]
    units = []
    for d in dirs:
        cfg = _config_strings(os.path.join(d, PROJECT_CONFIG))
        name = (cfg.get("名前") or [os.path.basename(d)])[0]
        if cfg.get("Cソース") or cfg.get("リンク引数"):
            units.append((name, d, cfg.get("Cソース", []), _expand_flags(cfg.get("C引数", []), "C引数", name, line),
                          _expand_flags(cfg.get("リンク引数", []), "リンク引数", name, line)))
    if not units:
        return None
    cc = next((c for c in (os.environ.get("CC", ""), "clang", "cc") if c and shutil.which(c)), None)
    if cc is None:
        raise SuruError("Cソースを使うには C コンパイラ(clang)が必要です", line)
    h = hashlib.sha256(cc.encode())
    for name, d, srcs, cflags, links in units:
        h.update(("\0".join([name] + cflags + links)).encode())
        for src in srcs:
            path = os.path.join(d, *src.split("/"))
            try:
                with open(path, "rb") as f:
                    h.update(path.encode() + b"\0" + f.read())
            except OSError:
                raise SuruError(f"「{name}」のCソース「{src}」が読めません", line) from None
            for hp in sorted(glob.glob(os.path.join(os.path.dirname(path), "*.h"))):
                with open(hp, "rb") as f:
                    h.update(os.path.basename(hp).encode() + b"\0" + f.read())
    out_dir = os.path.join(kumu_home(), "C", h.hexdigest()[:16])
    so = os.path.join(out_dir, "libkumu_c.so")
    if not os.path.exists(so):
        os.makedirs(out_dir, exist_ok=True)
        objs, links_all = [], []
        for name, d, srcs, cflags, links in units:
            links_all += links
            for i, src in enumerate(srcs):
                obj = os.path.join(out_dir, f"{len(objs)}.o")
                r = subprocess.run([cc, "-O2", "-fPIC", "-c", os.path.join(d, *src.split("/")), "-o", obj] + cflags,
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    raise SuruError(f"「{name}」のCソース「{src}」のコンパイルに失敗しました:\n{r.stdout}{r.stderr}", line)
                objs.append(obj)
        tmp = f"{so}.{os.getpid()}.tmp"
        r = subprocess.run([cc, "-shared", "-o", tmp] + objs + links_all, capture_output=True, text=True)
        if r.returncode != 0:
            raise SuruError(f"Cソースの共有ライブラリを作れませんでした:\n{r.stdout}{r.stderr}", line)
        os.replace(tmp, so)
    _PROJECT_C[root] = ctypes.CDLL(so, use_errno=True)
    return _PROJECT_C[root]


def _ffi_symbol(ext: Extern, line: int) -> Any:
    import ctypes

    for path in ext.libs:
        lib = _ffi_lib(path, line)
        if hasattr(lib, ext.symbol):
            return getattr(lib, ext.symbol)
    own = _project_c_lib(_FFI_BASE[0], line)
    if own is not None and hasattr(own, ext.symbol):
        return getattr(own, ext.symbol)
    if "\0プロセス" not in _FFI_LIBS:  # libc などリンク済みのもの(Windows では C の標準のライブラリ)
        _FFI_LIBS["\0プロセス"] = ctypes.CDLL("msvcrt" if sys.platform == "win32" else None, use_errno=True)
    proc = _FFI_LIBS["\0プロセス"]
    if hasattr(proc, ext.symbol):
        return getattr(proc, ext.symbol)
    where = "・".join(f"「{p}」" for p in ext.libs) or "読み込んだライブラリ"
    raise SuruError(f"外部の関数「{ext.symbol}」が{where}に見つかりません", line)


_C_STRUCT_CTYPES: dict = {}  # (型, 並び) → ctypes.Structure の型


def _c_struct_ctype(name: str, structs: dict) -> Any:
    """C構造体の並びから ctypes.Structure の型を作る(フィールドは f0, f1, … の名前)"""
    import ctypes

    def layout(n: str) -> tuple:
        return tuple((f, layout(t) if t in structs else t) for f, t in structs[n])

    key = (name, layout(name))
    if key not in _C_STRUCT_CTYPES:
        scalar = {"符号付き8": ctypes.c_int8, "符号付き16": ctypes.c_int16, "符号付き32": ctypes.c_int32, "符号付き64": ctypes.c_int64,
                  "符号なし8": ctypes.c_uint8, "符号なし16": ctypes.c_uint16, "符号なし32": ctypes.c_uint32,
                  "符号なし64": ctypes.c_uint64, "単精度": ctypes.c_float, "小数": ctypes.c_double,
                  "番地": ctypes.c_void_p, "真偽": ctypes.c_uint8}
        fields = [(f"f{i}", _c_struct_ctype(t, structs) if t in structs else scalar[t]) for i, (_, t) in enumerate(structs[name])]
        _C_STRUCT_CTYPES[key] = type("C構造体_" + name, (ctypes.Structure,), {"_fields_": fields})
    return _C_STRUCT_CTYPES[key]


def _c_struct_arg(name: str, structs: dict, v: Any, what: str, line: int) -> Any:
    """組の値を C構造体の ctypes の値にする。範囲を外れた値はフィールドの名前を出してエラー"""
    if not isinstance(v, Record) or v.type_name != name:
        raise SuruError(f"{what}には{name}が必要です(「{format_value(v)}」が渡されました)", line)
    out = _c_struct_ctype(name, structs)()
    for i, (f, t) in enumerate(structs[name]):
        x = v.get(f)
        w = f"{what}の「{f}」"
        if t in structs:
            setattr(out, f"f{i}", _c_struct_arg(t, structs, x, w, line))
            continue
        try:
            _c_encode(t, x, w, line)  # 型と範囲を確かめる
        except SuruError as e:
            if w not in e.message:
                e.message = f"{w}: {e.message}"
            raise
        kind = C_SCALARS[t][2]
        if kind == "p":
            x = x.value or None
        elif kind == "b":
            x = 1 if x else 0
        elif kind == "i" and isinstance(x, float):
            x = int(x)
        setattr(out, f"f{i}", x)
    return out


def _c_struct_value(name: str, structs: dict, c: Any, line: int) -> Record:
    """C構造体の ctypes の値を組の値にする"""
    fields, values = [], []
    for i, (f, t) in enumerate(structs[name]):
        x = getattr(c, f"f{i}")
        if t in structs:
            x = _c_struct_value(t, structs, x, line)
        else:
            kind = C_SCALARS[t][2]
            if kind == "p":
                x = Address(x or 0)
            elif kind == "b":
                x = x != 0
            elif kind == "f":
                x = float(x)
            elif not MIN_COMPILED_INT <= x <= MAX_COMPILED_INT:
                raise SuruError(f"C構造体「{name}」の「{f}」の値 {x} が大きすぎます(整数は ±{MAX_COMPILED_INT} までです)", line)
        fields.append(f)
        values.append(x)
    return Record(name, name, tuple(fields), tuple(values))


def _ffi_ctype(t: str, structs: dict | None = None) -> Any:
    import ctypes

    if t.startswith(C_STRUCT_FFI):
        return _c_struct_ctype(t[len(C_STRUCT_FFI):], structs or {})
    return {"i64": ctypes.c_int64, "f64": ctypes.c_double, "f32": ctypes.c_float, "i32": ctypes.c_int32, "bool": ctypes.c_int32,
            "str": ctypes.c_char_p, "ptr": ctypes.c_void_p, "bytes": ctypes.c_char_p, "void": None}[t]


def _ffi_arg(t: str, v: Any, name: str, part: str, line: int, structs: dict | None = None) -> Any:
    def bad(want: str) -> SuruError:
        return SuruError(f"外部の関数「{name}」の「{part}」には{want}が必要です(「{format_value(v)}」が渡されました)", line)

    if t.startswith(C_STRUCT_FFI):
        return _c_struct_arg(t[len(C_STRUCT_FFI):], structs or {}, v, f"外部の関数「{name}」の「{part}」", line)
    if t in ("i64", "i32"):
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if not isinstance(v, int) or isinstance(v, bool):
            raise bad("整数")
        lo, hi = (INT64_MIN, INT64_MAX) if t == "i64" else (-(1 << 31), (1 << 31) - 1)
        if not lo <= v <= hi:
            raise bad(f"{lo} から {hi} までの整数")
        return v
    if t in ("f64", "f32"):
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            raise bad("数")
        return float(v)
    if t == "bool":
        if not isinstance(v, bool):
            raise bad("真偽")
        return 1 if v else 0
    if t == "str":
        if not isinstance(v, str):
            raise bad("文字列")
        data = v.encode("utf-8")
        if b"\0" in data:
            raise bad("途中に文字コード 0 を含まない文字列")
        return data
    if t == "bytes":
        if not isinstance(v, bytes):
            raise bad("バイト列")
        return v
    if not isinstance(v, Address):
        raise bad("番地")
    return v.value or None


def _ffi_result(t: str, r: Any, name: str, line: int, structs: dict | None = None) -> Any:
    if t.startswith(C_STRUCT_FFI):
        return _c_struct_value(t[len(C_STRUCT_FFI):], structs or {}, r, line)
    if t == "void":
        return 0
    if t == "i64":
        if not MIN_COMPILED_INT <= r <= MAX_COMPILED_INT:
            raise SuruError(f"外部の関数「{name}」の値 {r} が大きすぎます(整数は ±{MAX_COMPILED_INT} までです)", line)
        return r
    if t == "i32":
        return int(r)
    if t in ("f64", "f32"):
        return float(r)
    if t == "bool":
        return r != 0
    if t == "str":
        return "" if r is None else r.decode("utf-8", "replace")
    return Address(r or 0)


def extern_builtin(d: Define) -> Builtin:
    """外部の関数の定義を、呼ぶと C の関数を呼ぶ組み込みにする(値が動作なら、行ったときに呼ぶ)"""
    ext: Extern = d.body
    parts = [p for p, _ in d.params]
    cfn: list = []

    names = [x for _, x in d.params]
    st = ext.structs

    def call(a: dict, line: int) -> Any:
        import ctypes
        import threading

        if ext.main_thread and threading.current_thread() is not threading.main_thread():
            # インタプリタはプログラムを最初のスレッドで動かすので、別のスレッドからは呼べない
            raise SuruError(f"外部の関数「{d.name}」は主スレッドで呼ぶ関数なので、並行して動かしている処理からは呼べません"
                            "(インタプリタの制限です。コンパイルしたものでは呼べます)", line)
        if ext.pointer:
            k = names.index(ext.pointer)
            fp = a[parts[k]]
            if not isinstance(fp, Address) or fp.value == 0:
                raise SuruError(f"外部の関数「{d.name}」の「{parts[k]}」には関数の番地が必要です(「{format_value(fp)}」が渡されました)", line)
            ts = [t for i, t in enumerate(ext.params) if i != k]
            f = ctypes.CFUNCTYPE(_ffi_ctype(ext.result, st), *[_ffi_ctype(t, st) for t in ts], use_errno=True)(fp.value)
            args = [_ffi_arg(t, a[p], d.name, p, line, st) for i, (t, p) in enumerate(zip(ext.params, parts)) if i != k]
            ctypes.set_errno(0)
            return _ffi_result(ext.result, _ffi_invoke(f, args), d.name, line, st)
        if not cfn:
            f = _ffi_symbol(ext, line)
            if ext.cargs:
                f.argtypes = [ctypes.c_int64 if k == "定数" else _ffi_ctype(ext.params[v], st) for k, v in ext.cargs]
            else:
                f.argtypes = [_ffi_ctype(t, st) for t in ext.params]
            f.restype = _ffi_ctype(ext.result, st)
            cfn.append(f)

        args = [_ffi_arg(t, a[p], d.name, p, line, st) for t, p in zip(ext.params, parts)]
        if ext.cargs:
            args = [v if k == "定数" else args[v] for k, v in ext.cargs]
        ctypes.set_errno(0)
        return _ffi_result(ext.result, _ffi_invoke(cfn[0], args), d.name, line, st)

    def act(a: dict, line: int) -> Any:
        # 動作の C の関数は、子のプロセスや C の stdio と表示の順が入れ替わらないよう、それまでの表示を出してから呼ぶ
        sys.stdout.flush()
        return call(a, line)

    if ext.action:
        return Builtin(d.name, [(p, True) for p in parts],
                       lambda it, a, line: Action(d.name, lambda it2: act(a, line)))
    return Builtin(d.name, [(p, True) for p in parts], lambda it, a, line: call(a, line))

# --- C から呼び戻す(「呼び戻し番地作成する」「通路送り番地作成する」。runtime/suru_rt.c の cb_* と同じ) ---
CB_SLOTS, CB_MAX_INT, CB_MAX_FLT = 32, 6, 8
CB_TYPES = {"数": "i64", "整数": "i32", "小数": "f64", "単精度": "f32", "真偽": "bool", "文字列": "str", "番地": "ptr"}
CB_RET_TYPES = {"数": "i64", "整数": "i32", "小数": "f64", "単精度": "f32", "真偽": "bool", "番地": "ptr", "無": "void"}
_CALLBACKS: dict = {}  # 番地 → (ctypes の関数, 値の返し方, 通路のパイプの口か None)
_CB_TLS = __import__("threading").local()  # depth: 外部の関数を呼んでいる途中か、error: 呼び戻しの中のエラー


def _cb_types(s: Any, fn: str, line: int) -> list:
    s = _str(s, f"「{fn}」の「で」", line)
    words = s.split()
    out = []
    for i, w in enumerate(words):
        if i % 2 == 1:
            if w != KW_TO or i == len(words) - 1:
                raise SuruError(f"「{s}」は「{fn}」の引数の型の並びではありません(数・整数・小数・単精度・真偽・文字列・番地を「と」でつなぎます)", line)
            continue
        if w not in CB_TYPES:
            raise SuruError(f"「{s}」は「{fn}」の引数の型の並びではありません(数・整数・小数・単精度・真偽・文字列・番地を「と」でつなぎます)", line)
        out.append(CB_TYPES[w])
        if sum(t not in ("f64", "f32") for t in out) > CB_MAX_INT or sum(t in ("f64", "f32") for t in out) > CB_MAX_FLT:
            raise SuruError(f"「{fn}」の引数の型が多すぎます(整数・番地などは {CB_MAX_INT} 個、小数・単精度は {CB_MAX_FLT} 個までです)", line)
    if not out:
        raise SuruError(f"「{fn}」の引数の型を1つ以上書いてください(「番地 と 数」)", line)
    return out


def _cb_family(ret: str) -> str:
    return ret if ret in ("f64", "f32") else "int"


def _cb_take(ret: str, line: int) -> None:
    fam = _cb_family(ret)
    if sum(1 for v in _CALLBACKS.values() if v[1] == fam) >= CB_SLOTS:
        raise SuruError(f"呼び戻しの番地が足りません(値の返し方ごとに {CB_SLOTS} 個までです。使わないものは「呼び戻し解放する」で放します)", line)


def _cb_die(msg: str) -> None:
    sys.stdout.flush()
    sys.stderr.write(f"エラー: {msg}\n")
    sys.stderr.flush()
    os._exit(1)


def _cb_value(t: str, x: Any) -> Any:
    if t in ("f64", "f32"):
        return float(x)
    if t == "bool":
        return x != 0
    if t == "str":
        return "" if x is None else x.decode("utf-8", "replace")
    if t == "ptr":
        return Address(x or 0)
    if not MIN_COMPILED_INT <= x <= MAX_COMPILED_INT:
        raise SuruError(f"整数が大きすぎます(コンパイルしたプログラムの整数は ±{MAX_COMPILED_INT} までです)", None)
    return x


def _ffi_invoke(f: Any, args: list) -> Any:
    """C の関数を呼ぶ。呼び戻しの中でエラーになったら、戻ってからそのエラーにする"""
    _CB_TLS.depth = getattr(_CB_TLS, "depth", 0) + 1
    try:
        r = f(*args)
    finally:
        _CB_TLS.depth -= 1
    err = getattr(_CB_TLS, "error", None)
    if err is not None and _CB_TLS.depth == 0:
        _CB_TLS.error = None
        raise err
    return r


def _cb_new(it: "Interpreter", f: Any, types: Any, ret: Any, line: int) -> Action:
    import ctypes

    if not isinstance(f, FUNCTION_TYPES):
        raise SuruError(f"「呼び戻し番地作成する」の「を」は関数でなければなりません(「{format_value(f)}」が渡されました)", line)
    ts = _cb_types(types, "呼び戻し番地作成する", line)
    r = _str(ret, "「呼び戻し番地作成する」の「に」", line)
    if r not in CB_RET_TYPES:
        raise SuruError(f"「{r}」は呼び戻しの値の型ではありません(数・整数・小数・単精度・真偽・番地・無のどれかです)", line)
    rt = CB_RET_TYPES[r]

    def callback(*cargs: Any) -> Any:
        if getattr(_CB_TLS, "depth", 0) <= 0:
            _cb_die("呼び戻しの番地が、外部の関数を呼んでいる途中ではないところ(ほかのスレッドなど)から呼ばれました"
                    "(ほかのスレッドからは「通路送り番地作成する」を使います)")
        if getattr(_CB_TLS, "error", None) is not None:
            return 0 if rt not in ("f64", "f32") else 0.0
        try:
            v = it.apply(f, [_cb_value(t, x) for t, x in zip(ts, cargs)], line)
            if isinstance(v, ACTION_TYPES):
                v = it.perform(v)
            if rt == "void":
                return None
            c = _ffi_arg(rt, v, "呼び戻し", WO, line)
            return c if rt != "ptr" else (c or 0)
        except SuruError as e:
            _CB_TLS.error = e
            return None if rt == "void" else 0.0 if rt in ("f64", "f32") else 0

    def perform(it2: "Interpreter") -> Address:
        _cb_take(rt, line)
        proto = ctypes.CFUNCTYPE(_ffi_ctype(rt), *[_ffi_ctype(t) for t in ts])
        cf = proto(callback)
        addr = ctypes.cast(cf, ctypes.c_void_p).value
        _CALLBACKS[addr] = (cf, _cb_family(rt), None)
        return Address(addr)
    return Action("呼び戻し番地作成する", perform)


def _cb_chan(sample: Any, chan: Any, types: Any, line: int) -> Action:
    import ctypes

    c = _need_chan(chan, "「通路送り番地作成する」の「へ」", line)
    ts = _cb_types(types, "通路送り番地作成する", line)
    if not isinstance(sample, Record) or len(sample.fields) != len(ts):
        raise SuruError(f"「通路送り番地作成する」の「を」は、フィールドが {len(ts)} 個の組でなければなりません(「{format_value(sample)}」が渡されました)", line)
    names = {v: k for k, v in CB_TYPES.items()}
    for i, (t, x) in enumerate(zip(ts, sample.values), 1):
        want = "真偽" if t == "bool" else "文字列" if t == "str" else "数"
        ok = isinstance(x, bool) if t == "bool" else isinstance(x, str) if t == "str" else (isinstance(x, (int, float)) and not isinstance(x, bool))
        if not ok:
            raise SuruError(f"見本の{i}番目のフィールド「{format_value(x)}」は{want}でなければなりません(型は「{names[t]}」。番地は番地数値にした数で届きます)", line)
    if not isinstance(c, _PipeChan) or c.path is not None or c.w < 0:
        raise SuruError("「通路送り番地作成する」の通路は、プロセス間通路作成する で作って、まだ受け取っていない通路にします", line)

    def perform(it2: "Interpreter") -> Address:
        _cb_take("void", line)
        fd = os.dup(c.w)

        def callback(*cargs: Any) -> None:
            vals = []
            for t, x in zip(ts, cargs):
                if t in ("f64", "f32"):
                    vals.append(float(x))
                elif t == "bool":
                    vals.append(x != 0)
                elif t == "str":
                    vals.append("" if x is None else x.decode("utf-8", "replace"))
                else:
                    vals.append(_signed_addr(x or 0) if t == "ptr" else x)
            d = _serialize(Record(sample.ctor, sample.type_name, sample.fields, tuple(vals)), line)
            data = len(d).to_bytes(4, "little") + d
            try:
                while data:
                    data = data[os.write(fd, data):]
            except OSError:
                pass  # 受け取る相手がいない: 捨てる

        cf = ctypes.CFUNCTYPE(None, *[_ffi_ctype(t) for t in ts])(callback)
        addr = ctypes.cast(cf, ctypes.c_void_p).value
        _CALLBACKS[addr] = (cf, "int", fd)
        return Address(addr)
    return Action("通路送り番地作成する", perform)


def _cb_free(p: Any, line: int) -> Action:
    a = _addr(p, "「呼び戻し解放する」の「を」", line)

    def perform(it: "Interpreter") -> int:
        if a.value not in _CALLBACKS:
            raise SuruError(f"「{format_value(a)}」は呼び戻しの番地ではありません(放したものか、作っていないもの)", line)
        _, _, fd = _CALLBACKS.pop(a.value)
        if fd is not None:
            os.close(fd)
        return 0
    return Action("呼び戻し解放する", perform)


STD_PRIMITIVES.extend([
    Builtin("呼び戻し番地作成する", [(WO, True), ("で", True), ("に", True)],
            lambda it, a, line: _cb_new(it, a[WO], a["で"], a["に"], line)),
    Builtin("呼び戻し解放する", [(WO, True)], lambda it, a, line: _cb_free(a[WO], line)),
])
THREAD_PRIMITIVES.append(Builtin("通路送り番地作成する", [(WO, True), ("へ", True), ("で", True)],
                                 lambda it, a, line: _cb_chan(a[WO], a["へ"], a["で"], line)))
