"""処理系のソースの名前の試験(#298): 同じ名前の関数やクラスを2回定義していないか

同じファイルで同じ名前を2回定義すると、後のものが前のものを隠します。前のものを先に使っていると動いてしまい、
気づきにくいので(「結合する」と「合流する」の _join、#298)、ここで見つけます。
ruff の F811 は、前のものを使っているときは知らせません。
"""

import ast
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = ["suru.py", "suru_check.py", "suru_compile.py"] + sorted(
    p.relative_to(ROOT).as_posix() for p in (ROOT / "suru_lang").rglob("*.py"))


def defined_twice(body: list, where: str) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in seen:
                out.append(f"{where}{node.name}: {seen[node.name]} 行と {node.lineno} 行")
            seen[node.name] = node.lineno
            if isinstance(node, ast.ClassDef):
                out += defined_twice(node.body, f"{where}{node.name}.")
    return out


@pytest.mark.parametrize("name", SOURCES)
def test_同じ名前を2回定義しない(name):
    tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
    assert defined_twice(tree.body, "") == []
