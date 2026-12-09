# する のインタプリタの試験: ガード・場合ごとの定義・述語・丁寧語の文末(#298 で test_suru.py から分けた)
import pathlib
import sys

import pytest  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suru import SuruError, run  # noqa: E402
from suru_programs import ADD, EVEN, POINT, SHAPES, TRIPLE, _text  # noqa: E402

# --- パターンの条件(ガード)と「かつ」「または」 --------------------------------
def test_パターンの条件():
    src = SHAPES + (
        "形 を 分類する とは\n"
        "  もし 形 が\n"
        "    半径 の 円 かつ 半径 > 10 ならば 「大きい円」\n"
        "    半径 の 円 ならば 「円」\n"
        "    幅 と 高 の 長方形 ならば 「四角」\n"
        "20 の 円 を 分類する\n3 の 円 を 分類する\n1 と 2 の 長方形 を 分類する"
    )
    assert run(src) == ["大きい円", "円", "四角"]

def test_条件つきの場合は形がそろった数に入れない():
    src = SHAPES + (
        "形 を 分類する とは\n"
        "  もし 形 が\n"
        "    半径 の 円 かつ 半径 > 10 ならば 1\n"
        "    幅 と 高 の 長方形 ならば 2\n"
    )
    with pytest.raises(SuruError, match="「円」の場合がありません"):
        run(src)

def test_値のパターンにも条件を付けられる():
    assert run("nを判定するとは、もしnが0かつ真ならば「零」、そうでなければ「他」。0を判定する。1を判定する。") == ["零", "他"]

def test_かつ_または():
    assert run("1 > 0 かつ 2 > 3\n1 > 0 または 2 > 3\n1 > 2 または 2 > 3 かつ 真") == [False, True, False]
    assert run("偽 かつ （1 / 0 が 1）\n真 または （1 / 0 が 1）") == [False, True]
    assert run("もし 1 が 1 かつ 2 が 2 ならば 「両方」 そうでなければ 「違う」") == ["両方"]

def test_かつの両側は真偽():
    with pytest.raises(SuruError, match="真 か 偽"):
        run("1 かつ 真")

# --- 場合ごとの関数定義 -----------------------------------------------------
def test_値ごとの定義():
    src = "0 を 階乗する とは 1\nn を 階乗する とは n * （n - 1 を 階乗する）\n5 を 階乗する"
    assert run(src) == [120]

def test_句読点の書き方で値ごとの定義():
    assert run("0を階乗するとは、1。nを階乗するとは、n*（n-1を階乗する）。6を階乗する。") == [720]

def test_リストを分ける定義():
    src = "空 を 合計する とは 0\n先頭 は x で 残り は 他 を 合計する とは x + （他 を 合計する）\n1 と 2 と 3 を 合計する"
    assert run(src) == [6]

def test_形ごとの定義():
    src = SHAPES + (
        "（r の 円） を 面積にする とは 3 * r ^ 2\n（w と h の 長方形） を 面積にする とは w * h\n"
        "2 の 円 を 面積にする\n2 と 3 の 長方形 を 面積にする"
    )
    assert run(src) == [12, 6]

def test_中身のない形ごとの定義():
    src = "信号 とは 赤 か 黄 か 青\n赤 を 次にする とは 青\n青 を 次にする とは 黄\n黄 を 次にする とは 赤\n赤 を 次にして 次にする"
    assert _text(src) == ["黄"]

def test_複数の引数の場合ごとの定義():
    src = "0 を x で 試算する とは x\nn を x で 試算する とは n\n0 を 7 で 試算する\n3 を 7 で 試算する\n（0 と 1） の それぞれ を 7 で 試算する"
    assert run(src) == [7, 3, (7, 1)]
    src = "0 と y を 足算する とは y\nx と y を 足算する とは x + y\n0 と 5 を 足算する\n2 と 5 を 足算する"
    assert run(src) == [5, 7]

def test_場合ごとの局所定義():
    src = (
        "nを計数するとは、合計。ただし、空を合計するとは、0。"
        "ただし、先頭はxで残りは他を合計するとは、x+（他を合計する）。ただし、合計とは、nを合計する。\n1と2を計数する。"
    )
    assert run(src) == [3]

def test_性質の実装も場合ごとに定義できる():
    src = (
        "比較可能 という 性質 とは\n  a と b を 比較する\n点 とは 横 と 縦 の 組\n点 は 比較可能\n"
        "  （0 と 0 の 点） と q を 比較する とは 「原点」\n  p と q を 比較する とは 「他」\n"
        "（0 と 0 の 点） と 3 を 比較する\n（1 と 0 の 点） と 3 を 比較する"
    )
    assert run(src) == ["原点", "他"]

def test_場合ごとの定義のエラー():
    with pytest.raises(SuruError, match="どんな値にも当てはまるので、2行目"):
        run("n を 試す数にする とは 1\n0 を 試す数にする とは 2")
    with pytest.raises(SuruError, match="助詞が違います"):
        run("0 を 試す数にする とは 1\nn に 試す数にする とは 2")
    with pytest.raises(SuruError, match="「5」は「試す数にする」のどの定義にも当てはまりません"):
        run("0 を 試す数にする とは 1\n1 を 試す数にする とは 2\n5 を 試す数にする")
    with pytest.raises(SuruError, match="「面積にする」に「長方形」の場合の定義がありません"):
        run(SHAPES + "（r の 円） を 面積にする とは r")
    with pytest.raises(SuruError, match="1行目でも定義されています"):
        run("x を 試す数にする とは 1\ny とは 2\nx を 試す数にする とは 2")
    with pytest.raises(SuruError, match="2回使われています"):
        run(SHAPES + "（x と x の 長方形） を 試す数にする とは 1")

def test_場合ごとの定義の例が動く():
    src = (ROOT / "examples" / "cases.suru").read_text(encoding="utf-8")
    assert _text(src) == ["3628800", "10", "12", "10", "黄", "大きい円", "正方形", "正の偶数", "真"]

# --- 述語(である・でない・であること) ----------------------------------------
def test_述語の定義と呼び出し():
    assert run(EVEN + "4 が 偶数である\n3 が 偶数である\n3 が 偶数でない") == [True, False, True]

def test_述語は条件に書ける():
    assert run(EVEN + "もし 6 が 偶数である ならば 「偶」 そうでなければ 「奇」") == ["偶"]
    assert run("nが正であるとは、n>0。もし-1が正でないならば「負か零」、そうでなければ「正」。") == ["負か零"]

def test_であることは述語の値():
    assert run(EVEN + "1 と 2 と 3 と 4 から 偶数であること で 選別する") == [(2, 4)]

def test_述語と_かつ_または():
    src = EVEN + "n が 正である とは n > 0\n"
    assert run(src + "3 が 正である かつ 3 が 偶数でない\n1 > 0 かつ 3 が 偶数である") == [True, False]
    assert run(src + "真 または 偽 かつ 1 が 偶数である") == [True]
    assert run(src + "もし 1 が 1 かつ 2 が 偶数である ならば 「a」 そうでなければ 「b」") == ["a"]

def test_して_の結果は述語の_が_に入る():
    assert run(EVEN + "x を 三倍する とは x * 3\n4 を 三倍して 偶数である") == [True]

def test_述語の引数と場合ごとの定義():
    assert run("a が b で 割切である とは a % b が 0\n9 が 3 で 割切である") == [True]
    assert run("0 が 零である とは 真\nn が 零である とは 偽\n0 が 零である\n2 が 零である") == [True, False]
    assert run(EVEN + "（1 と 2） の それぞれ が 偶数である") == [(False, True)]

def test_述語のエラー():
    with pytest.raises(SuruError, match="真 か 偽 を返す必要があります"):
        run("n が 変である とは 1\n1 が 変である")
    with pytest.raises(SuruError, match="「…である」の形で定義"):
        run("n が 奇数でない とは 真")

def test_述語の例が動く():
    src = (ROOT / "examples" / "predicate.suru").read_text(encoding="utf-8")
    assert _text(src) == ["真", "真", "真", "（2 と 4）", "正の偶数", "偽", "負か零"]

# --- 丁寧語の文末 -----------------------------------------------------------
def test_しますはすると同じ():
    assert run(TRIPLE + ADD + "5　を三倍します") == [15]
    assert run("nを三倍するとは、n*3。5を三倍します。") == [15]

def test_しましてはしてと同じ():
    assert run("nを三倍するとは、n*3。5を三倍しまして、三倍します。") == [45]
    assert run("n を 三倍する とは n * 3\n5 を 三倍しまして 三倍します") == [45]

def test_しますで定義してもよい():
    assert run("nを三倍しますとは、n*3。5を三倍する。") == [15]

def test_しましてからはしてからと同じ(capsys):
    _text("「やあ」を表示しましてから、表示します。")
    assert capsys.readouterr().out.split() == ["やあ", "やあ"]

def test_文末のですは読み捨てる():
    assert run("xとは、7です。xを三倍するとは、x*3です。x。") == [7]
    assert run("x とは 7 です\nx") == [7]
    assert run("x とは 7です\nx") == [7]
    assert _text(POINT + "p とは 3 と 4 の 点 です。\npの横。") == ["3"]

def test_ならばの後のです():
    src = "nを判定するとは、もしn>0ならば「正」です、そうでなければ「負」です。3を判定する。-1を判定する。"
    assert run(src) == ["正", "負"]
    src = "n を 判定する とは\n  もし n > 0 ならば 「正」 です\n  そうでなければ 「負」 です\n3 を 判定する"
    assert run(src) == ["正"]

def test_文の途中のですはエラー():
    with pytest.raises(SuruError, match="です"):
        run("x とは 3 です と 4")
    with pytest.raises(SuruError, match="です"):
        run("xとは、3です と4。")

def test_丁寧語の例が動く(capsys):
    src = (ROOT / "examples" / "polite.suru").read_text(encoding="utf-8")
    _text(src)
    assert capsys.readouterr().out.split() == ["15", "120", "零か負", "21"]
