"""組み込み関数の一覧が合っているかの試験(#298 段階3)

組み込み関数は、インタプリタ(suru.py)・型の検査(suru_check.py)・実行時(runtime/suru_rt.c)に別々に書いてあります。
名前と助詞(と、省けるか)が3つで同じかを確かめます。Go 版(compiler/)は compiler/builtin_tables_test.go が同じ表と比べます。
"""

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import suru  # noqa: E402
import suru_check  # noqa: E402

PARTICLES = {"WO": "を", "NI": "に", "DE": "で", "KARA": "から", "HE": "へ", "YORI": "より", "GA": "が"}
# 性質(型クラス)の関数。型の検査は組み込みとして調べるが、実装は性質の実装を呼ぶ
TRAIT_CALLS = {suru.TO_STRING, suru.UNIT, suru.MAP, suru.BIND}


def c_tables() -> dict[str, dict[str, tuple]]:
    """runtime/suru_rt.c の BuiltinDef の表(BUILTINS・STD_PRIMITIVES)。名前 → ((助詞, 必須か), ...)"""
    src = (ROOT / "runtime" / "suru_rt.c").read_text(encoding="utf-8")
    parts = {m[1]: [PARTICLES[x.strip()[2:]] for x in m[2].split(",")]
             for m in re.finditer(r"\b(P\d_[A-Z_]+)\[\] = \{([^}]*)\}", src)}
    reqs = {m[1]: [x.strip() == "1" for x in m[2].split(",")] for m in re.finditer(r"\b(R_[A-Z0-9_]+)\[\] = \{([^}]*)\}", src)}
    out = {}
    for table in ("BUILTINS", "STD_PRIMITIVES"):
        body = src[src.index(f"static const BuiltinDef {table}[] = {{"):]
        body = body[:body.index("\n};")]
        rows = {}
        for m in re.finditer(r'\{"([^"]+)", (\d+), (\w+), (\w+), \w+\}', body):
            ps = [] if m[3] == "NULL" else parts[m[3]]
            req = [True] * len(ps) if m[4] == "NULL" else reqs[m[4]]
            assert len(ps) == int(m[2]), m[1]
            rows[m[1]] = tuple(sorted(zip(ps, req)))
        out[table] = rows
    return out


def interp_tables() -> dict[str, dict[str, tuple]]:
    prims = {}
    for builtins in suru.LIB_PRIMITIVES.values():
        for b in builtins:
            prims[b.name] = tuple(sorted(b.params))
    return {"BUILTINS": {b.name: tuple(sorted(b.params)) for b in suru.BUILTINS}, "STD_PRIMITIVES": prims}


def check_tables() -> dict[str, dict[str, tuple]]:
    calls = {n: tuple(sorted(p.items())) for n, p in suru_check.BUILTIN_PARTS.items() if n not in TRAIT_CALLS}
    return {"BUILTINS": calls, "STD_PRIMITIVES": {n: tuple(sorted(p.items())) for n, p in suru_check.PRIM_PARTS.items()}}


def differences(a: dict, b: dict) -> list[str]:
    out = [f"{n}: 片方だけ" for n in sorted(set(a) ^ set(b))]
    return out + [f"{n}: {a[n]} と {b[n]}" for n in sorted(set(a) & set(b)) if a[n] != b[n]]


def test_インタプリタと実行時の表が同じ():
    c, i = c_tables(), interp_tables()
    for table in c:
        assert differences(i[table], c[table]) == [], table


def test_型の検査と実行時の表が同じ():
    c, k = c_tables(), check_tables()
    for table in c:
        assert differences(k[table], c[table]) == [], table


def test_性質の関数は型の検査にある():
    assert TRAIT_CALLS <= set(suru_check.BUILTIN_PARTS)
