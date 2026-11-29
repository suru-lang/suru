"""エラーと点検の知らせを JSON で出す(--json)のテスト。Python 版と Go 版(suruc)で同じ JSON か"""

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SURU = [sys.executable, str(ROOT / "suru.py")]

TYPE_ERR = "数 を 二乗する は 数\nx を 二乗する とは x * x\n「あ」 を 二乗して 表示する\n"
SYNTAX_ERR = "数 を 二乗する は 数\nx を 二乗する とは （x * x\n"
RUN_ERR = "数 を 半分にする は 数\nx を 半分にする とは x / 0\n4 を 半分にして 表示する\n"
USE_PART = "「部品」 を 読み込む\n3 を 部品内の二乗して 表示する\n"
PART_ERR = "数 を 二乗する は 数\nx を 二乗する とは x + 「a」\n"
GOOD = "数 を 二乗する は 数\nx を 二乗する とは x * x\n3 を 二乗して 表示する\n"
# 互いに関係しない間違いが3つ(#262): 定義の中、文の中の型、打ち間違い。間違いのあった「挨拶する」を使う文では重ねて出さない
MANY_ERR = """数 を 二乗する は 数
x を 二乗する とは x * x

文字列 を 挨拶する は 文字列
名前 を 挨拶する とは 「こんにちは」 + 名前 + 1

y とは 「a」 を 二乗する
（3 を 二乗する） + 1 を 表示する
5 を 三培して 表示する
「a」 を 挨拶して 表示する
"""
# 直し方の候補(#267): 読み込み忘れはファイルの先頭に1行、打ち間違いは活用したままの語幹を置きかえる
FIX_ERR = "x とは 3\n（x を 文字列化して 大文字にする） を 表示する\n「a」 を 表示しする\n"
FIX_WANT = [
    [{"line": 1, "column": 1, "end_line": 1, "end_column": 1, "text": "「標準」 を 読み込んで 使う\n"}],
    [{"line": 3, "column": 7, "end_line": 3, "end_column": 10, "text": "表示"}],
]
MANY_WANT = [
    (5, 27, "「+」の両側の型が違います(文字列 と 数)。数を文字列につなぐときは「x を 文字列化する」を使ってください"),
    (7, 12, "「二乗する」の「を」には数が必要ですが、文字列が渡されています"),
    (9, 5, "「三培する」は定義されていません"),
]


def run(args, cwd):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True)


def one(text: str) -> dict:
    lines = text.splitlines()
    assert len(lines) == 1, text
    return json.loads(lines[0])


@pytest.fixture
def files(tmp_path):
    for name, src in [("型.suru", TYPE_ERR), ("構文.suru", SYNTAX_ERR), ("実行.suru", RUN_ERR),
                      ("使う.suru", USE_PART), ("部品.suru", PART_ERR), ("良い.suru", GOOD), ("多い.suru", MANY_ERR), ("直し.suru", FIX_ERR)]:
        (tmp_path / name).write_text(src, encoding="utf-8")
    return tmp_path


def test_型のエラー(files):
    r = run(SURU + ["--検査", "--json", "型.suru"], files)
    assert r.returncode == 1 and r.stdout == ""
    assert one(r.stderr) == {"file": "型.suru", "line": 3, "column": 7, "kind": "型", "rule": None,
                             "message": "「二乗する」の「を」には数が必要ですが、文字列が渡されています"}


def test_関係しない型の間違いはまとめて出す(files):
    r = run(SURU + ["--検査", "--json", "多い.suru"], files)
    assert r.returncode == 1 and r.stdout == ""
    got = [json.loads(line) for line in r.stderr.splitlines()]
    assert [(g["line"], g["column"], g["message"]) for g in got] == MANY_WANT
    assert {g["kind"] for g in got} == {"型"}
    # JSON でないときも全部出す(動かす前の検査でも同じ)
    for args in (["--検査", "多い.suru"], ["--インタプリタ", "多い.suru"]):
        r = run(SURU + args, files)
        assert r.returncode == 1 and r.stderr.count("エラー: ") == 3, r.stderr


def apply_fixes(text: str, fixes: list) -> str:
    """fixes を後ろから当てる(前の置きかえで後ろの位置がずれないように)"""
    lines = text.split("\n")
    for f in sorted(fixes, key=lambda f: (f["line"], f["column"]), reverse=True):
        s = lines[f["line"] - 1]
        lines[f["line"] - 1] = s[: f["column"] - 1] + f["text"] + s[f["end_column"] - 1 :]
    return "\n".join(lines)


def test_直し方の候補(files):
    r = run(SURU + ["--検査", "--json", "直し.suru"], files)
    got = [json.loads(line) for line in r.stderr.splitlines()]
    assert [g.get("fixes") for g in got] == FIX_WANT
    # 候補を当てると、検査を通る
    fixed = apply_fixes(FIX_ERR, [f for g in got for f in g["fixes"]])
    (files / "直した.suru").write_text(fixed, encoding="utf-8")
    r = run(SURU + ["--検査", "--json", "直した.suru"], files)
    assert (r.returncode, r.stderr) == (0, ""), fixed
    # 候補のないエラーには fixes がない
    r = run(SURU + ["--検査", "--json", "型.suru"], files)
    assert "fixes" not in one(r.stderr)


def test_まとめて出すのは20まで(tmp_path):
    (tmp_path / "たくさん.suru").write_text("".join(f"{k} を 未定義{k}して 表示する\n" for k in range(25)), encoding="utf-8")
    r = run(SURU + ["--検査", "--json", "たくさん.suru"], tmp_path)
    assert r.returncode == 1 and len(r.stderr.splitlines()) == 20


def test_構文のエラー(files):
    r = run(SURU + ["--検査", "--json", "構文.suru"], files)
    assert r.returncode == 1
    assert one(r.stderr) == {"file": "構文.suru", "line": 2, "column": 13, "kind": "構文", "rule": None,
                             "message": "「(」に対応する「)」がありません"}


def test_jsonはファイルの後ろでもよい(files):
    r = run(SURU + ["--検査", "構文.suru", "--json"], files)
    assert one(r.stderr)["kind"] == "構文"


def test_実行時のエラー(files):
    r = run(SURU + ["--json", "実行.suru"], files)
    assert r.returncode == 1
    assert one(r.stderr) == {"file": "実行.suru", "line": 2, "column": 16, "kind": "実行", "rule": None,
                             "message": "0 で割ることはできません"}


def test_読み込んだファイルの中のエラーはそのファイルの位置(files):
    r = run(SURU + ["--検査", "--json", "使う.suru"], files)
    e = one(r.stderr)
    assert (pathlib.Path(e["file"]).name, e["line"], e["column"], e["kind"]) == ("部品.suru", 2, 15, "型")
    assert e["message"].startswith("「+」の両側の型が違います")


def test_問題がなければ何も出さない(files):
    r = run(SURU + ["--検査", "--json", "良い.suru"], files)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    r = run(SURU + ["--json", "良い.suru"], files)
    assert (r.returncode, r.stdout) == (0, "9\n")


def test_プログラムの引数の後ろのjsonはプログラムに渡す(files):
    (files / "引数.suru").write_text("「環境」 を 読み込む\n環境内の引数取得してから 表示する\n", encoding="utf-8")
    r = run(SURU + ["引数.suru", "--json"], files)
    assert (r.returncode, r.stdout) == (0, "（「--json」）\n")


def test_点検の知らせ(files):
    (files / "点検.suru").write_text("x とは 1 \n", encoding="utf-8")
    r = run(SURU + ["--点検", "--json", "点検.suru"], files)
    assert r.returncode == 1
    rows = [json.loads(s) for s in r.stdout.splitlines()]
    assert {"file": "点検.suru", "line": 1, "column": 7, "kind": "点検", "rule": "行末の空白",
            "message": "行の終わりに空白があります"} in rows
    assert all(set(x) == {"file", "line", "column", "kind", "rule", "message"} for x in rows)


@pytest.mark.skipif(shutil.which("go") is None, reason="go がありません")
def test_Go版も同じJSON(files, tmp_path_factory):
    exe = tmp_path_factory.mktemp("go") / "suruc"
    subprocess.run(["go", "build", "-o", str(exe), "./cmd/suruc"], cwd=ROOT, check=True)
    for name in ["型.suru", "構文.suru", "使う.suru", "良い.suru", "多い.suru", "直し.suru"]:
        py = run(SURU + ["--検査", "--json", name], files)
        go = run([str(exe), "--検査", "--json", name], files)
        assert (go.returncode, go.stdout, go.stderr) == (py.returncode, py.stdout, py.stderr), name
    # コンパイルするときも同じ形
    py = run(SURU + ["--翻訳", "--ll", "--json", "構文.suru"], files)
    go = run([str(exe), "--ll", "--json", "構文.suru"], files)
    assert go.stderr == py.stderr and one(go.stderr)["kind"] == "構文"
