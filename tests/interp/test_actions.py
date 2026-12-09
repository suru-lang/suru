# する のインタプリタの試験: 動作(副作用)・連鎖・手順・エラー位置の列(#298 で test_suru.py から分けた)
import pathlib
import sys

import pytest  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suru import SuruError, format_error, run, Interpreter  # noqa: E402
from suru_programs import LOOP, MAYBE, TRIPLE2, _error, _io, _text  # noqa: E402

# --- 動作(副作用)・連鎖可能・手順 ---------------------------------------------
def test_表示するは動作を返しトップレベルで行う():
    out, values = _io("「a」 を 表示する\n1 + 1\n「b」 を 表示する")
    assert out == ["a", "b"] and values == [2]

def test_続表示するは改行を付けない():
    out = []
    it = Interpreter(out=lambda s: out.append(s + "\n"), write=out.append)
    it.run("「あなた> 」 を 続表示する\n「こん」 を 続表示する\n「にちは」 を 表示する\n「a」を続表示する。それから、「b」を表示する。")
    assert "".join(out) == "あなた> こんにちは\nab\n"

def test_作っただけの動作は行われない():
    out, values = _io("（「a」 を 表示する） と 1")
    assert out == [] and values[0][1] == 1

def test_手順と入力():
    src = "挨拶する とは 手順\n  名前 とは 「名前? 」 を 入力した 結果\n  「やあ、」 + 名前 を 表示する\n  名前 の 長さ を 結果にする\n"
    out, _ = _io(src + "挨拶してから 表示する", ["太郎"])
    assert out == ["名前? ", "やあ、太郎", "2"]

def test_手順の最後で自分を呼んでもスタックが尽きない():
    # 再帰の深さの上限(10000)を超えて繰り返す。サーバーの「待ち受け続ける」の形
    out, _ = _io(LOOP + "1 を 数え上げする")
    assert len(out) == 30001 and out[-2:] == ["30000", "終わり"]

def test_入力が終わるまで読み続ける():
    src = "読み続けする とは 手順\n  行 とは 入力した 結果\n  もし 行 が 「」 ならば 「終わり」 を 表示する そうでなければ 読み続けする\n"
    assert _io(src + "読み続けする", ["x"] * 20000 + [""])[0][-1] == "終わり"

def test_句読点の書き方の手順():
    src = "手順（xとは、「? 」を入力した結果を数値にする。x*2を表示する）。"
    assert _io(src, ["21"])[0] == ["? ", "42"]

def test_手順の開き括弧だけの行():
    src = "手順（\n  xとは、「? 」を入力した結果。\n  xを表示する）。"
    assert _io(src, ["q"])[0] == ["? ", "q"]

def test_してからはバインド():
    out, _ = _io("x を 三倍する とは x * 3\n入力してから 数値にして 三倍して 表示する", ["5"])
    assert out == ["", "15"]

def test_してからの前が動作でないとエラー():
    with pytest.raises(SuruError, match="動作ではありません"):
        _io("1 を 加算してから 表示する")

def test_の結果は写像():
    out, _ = _io("（入力する） の 結果 を 数値にしてから 表示する", ["7"])
    assert out == ["", "7"]
    assert run(TRIPLE2 + "（1 と 2） の 結果 を 三倍する") == [(3, 6)]  # リストにも使える

def test_結果は予約語ではない():
    assert run("結果 とは 3\n結果 * 2") == [6]
    pt = "点 とは 結果 と 他 の 組\n"
    assert run(pt + "（1 と 2 の 点） の 結果") == [1]

def test_それから():
    src = "二回 とは 「A」 を 表示する\nそれから 「B」 を 表示する\n二回\n二回"
    assert _io(src)[0] == ["A", "B", "A", "B"]
    assert _io("「a」を表示する。それから、「b」を表示する。")[0] == ["a", "b"]

def test_した結果は手順の外ではエラー():
    with pytest.raises(SuruError, match="手順の文の中で使ってください"):
        _io("x とは 入力した 結果\nx", ["a"])

def test_手順の途中の文が動作でないとエラー():
    with pytest.raises(SuruError, match="動作ではありません"):
        _io("手順（1+1。「a」を表示する）。")

def test_数値にする():
    assert run("「12」 を 数値にする\n「１．５」 を 数値にする") == [12, 1.5]
    with pytest.raises(SuruError, match="数値にできません"):
        run("「abc」 を 数値にする")

def test_動作で計算するとヒント():
    with pytest.raises(SuruError, match="してから"):
        run("（入力する） + 1")

def test_実行する():
    out, _ = _io("（1 と 2） の それぞれ を 表示して 実行する")
    assert out == ["1", "2"]

def test_リストの連鎖():
    assert run("（1 と 2） を （n を 受け取って n と n を 返すこと） で 連鎖する") == [(1, 1, 2, 2)]
    src = "手順（xとは、（1と2）を連鎖用にした結果。yとは、（10と20）を連鎖用にした結果。x+yを結果にする）。"
    assert run("xsを連鎖用にするとは、xs。" + src) == [(11, 21, 12, 22)]

def test_自分の型を連鎖可能にする():
    src = "手順（aとは、{}を半分にした結果。bとは、aを半分にした結果。a+bを結果にする）。"
    assert _text(MAYBE + src.format(8)) == ["（値 は 6 の 在）"]
    assert _text(MAYBE + src.format(6)) == ["不在"]
    assert _text(MAYBE + "（8を半分にする）の結果を三倍する。".replace("三倍", "倍化") + "\nxを倍化するとは、x*2。") == [
        "（値 は 8 の 在）"]

def test_動作の例が動く():
    src = (ROOT / "examples" / "io.suru").read_text(encoding="utf-8")
    out, values = _io(src, ["花子", "4", "5"])
    assert out[:4] == ["こんにちは", "はじめ", "おわり", "お名前は? "]
    assert "こんにちは、花子さん" in out and "12" in out and "15" in out
    assert values == [(1, 10, 2, 20, 3, 30), (3, 6)]

def test_対話版フィボナッチの例が動く():
    src = (ROOT / "examples" / "fib_input.suru").read_text(encoding="utf-8")
    out, _ = _io(src, ["6"])
    assert out[1:] == ["0", "1", "1", "2", "3", "5"]

# --- エラー位置の列表示 -----------------------------------------------------
def test_エラーに何文字目かが付く():
    e = _error("税率 とは 0.1\n10 を 存在しない数にする")
    assert (e.line, e.col) == (2, 6)
    assert str(e).startswith("2行目 6文字目: ")

def test_句読点の書き方でも何文字目かが分かる():
    e = _error("xを三倍するとは、x*3。5を三倍する。7を増加する。")
    assert e.line == 1 and e.col == 23

def test_実行時のエラーも位置が分かる():
    e = _error("n を 割った数にする とは 10 / n\n0 を 割った数にする")
    assert (e.line, e.col) == (1, 19)

def test_エラーの行と印を表示する():
    src = "x とは 1・2"
    text = format_error(_error(src), src)
    assert text.splitlines() == [
        "エラー: 1行目 7文字目: 中黒「・」は将来の書き方のために予約されています(文字列の中では使えます)",
        "  x とは 1・2",
        "          ^",
    ]

def test_全角の字下げでも印の位置が合う():
    src = "　　xを三倍するとは、x*3。"
    lines = format_error(_error(src), src).splitlines()
    assert lines[2].index("^") == 2 + 4
