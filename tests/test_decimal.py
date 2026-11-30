"""lib/十進.suru と lib/金額.suru のテスト: インタプリタとコンパイルしたバイナリで同じ結果になるか"""

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import suru_compile  # noqa: E402

DECIMAL = """「標準」 を 読み込んで 使う
「十進」 を 読み込んで 使う
「金額」 を 読み込んで 使う
a とは 「0.1」 を 十進にする
b とは 「0.2」 を 十進にする
a に b を 十進加算する
（「1234.50」 を 十進にする） に （「0.5」 を 十進にする） を 十進乗算する
（「1」 を 十進にする） から （「0.01」 を 十進にする） を 十進減算する
（（「1.10」 を 十進にする） と （「2.205」 を 十進にする） と （「-0.3」 を 十進にする）） を 十進合計する
（「1.005」 を 十進にする） を 2 へ 四捨五入 に 端数処理する
（「-1.005」 を 十進にする） を 2 へ 四捨五入 に 端数処理する
（「2.5」 を 十進にする） を 0 へ 五捨六入 に 端数処理する
（「2.5」 を 十進にする） を 0 へ 『銀行丸め』 に 端数処理する
（「-3.5」 を 十進にする） を 0 へ 『銀行丸め』 に 端数処理する
（「-2.9」 を 十進にする） を 0 へ 切捨 に 端数処理する
（「-2.1」 を 十進にする） を 0 へ 切上 に 端数処理する
（「98765」 を 十進にする） を -3 へ 四捨五入 に 端数処理する
（「2」 を 十進にする） を （「3」 を 十進にする） で 4 へ 四捨五入 に 十進除算する
（「-1」 を 十進にする） を （「8」 を 十進にする） で 2 へ 『銀行丸め』 に 十進除算する
（「1000000」 を 十進にする） を （「0.03」 を 十進にする） で 2 へ 切捨 に 十進除算する
（「1.5」 を 十進にする） を （「1.50」 を 十進にする） で 十進比較する
（「1.5」 を 十進にする） が （「1.50」 を 十進にする） に 十進等価である
（「1.5」 を 十進にする） = （「1.50」 を 十進にする）
「1,234,567.891」 を 十進にして 十進桁区切りする
「1.5e-3」 を 十進にする
「x1」 を 十進読取する
1.005 を 十進化する
0.00001 を 十進化する
（「0.25」 を 十進にする） を 十進小数にする
1234.5 を 0 で 小数書式にする
1.005 を 2 で 小数書式にする
-2.5 を 四捨五入する
（「1234567」 を 十進にする） を 円記号書式にする
（「-500」 を 十進にする） を 円書式にする
（「-1234」 を 十進にする） を 三角書式にする
1200345000 を 漢数字にする
1200345000 を 大字にする
（「20000」 を 十進にする） を 金額大字書式にする
（「1980」 を 十進にする） を 標準税率 で 切捨 に 税込計算する
（「1080」 を 十進にする） を 軽減税率 で 切捨 に 内税額計算する
"""

DECIMAL_OUT = """0.3
617.250
0.99
3.005
1.01
-1.01
2
2
-4
-2
-3
99000
0.6667
-0.12
33333333.33
0
真
偽
1,234,567.891
0.0015
（理由 は 「「x1」は十進数として読めません」 の 失敗）
1.005
0.00001
0.25
1235
1.01
-3
¥1,234,567
-500円
△1,234
十二億三十四万五千
壱拾弐億参拾四萬伍阡
金弐萬円也
2178
80
"""

STOP = """「十進」 を 読み込んで 使う
（「1」 を 十進にする） を （「0」 を 十進にする） で 2 へ 四捨五入 に 十進除算して 表示する
"""

BAD = """「十進」 を 読み込んで 使う
「1.2.3」 を 十進にして 表示する
"""


def run_both(source: str, tmp_path: pathlib.Path):
    src = tmp_path / "prog.suru"
    src.write_text(source, encoding="utf-8")
    out = [subprocess.run([sys.executable, str(ROOT / "suru.py"), str(src)], capture_output=True, text=True, timeout=60)]
    if suru_compile.find_cc() is not None:
        exe = tmp_path / ("prog.exe" if os.name == "nt" else "prog")
        subprocess.run([sys.executable, str(ROOT / "suru_compile.py"), str(src), "-o", str(exe)], check=True)
        out.append(subprocess.run([str(exe)], capture_output=True, text=True, timeout=60))
    return out


def test_十進と金額(tmp_path):
    for r in run_both(DECIMAL, tmp_path):
        assert r.returncode == 0, r.stderr
        assert r.stdout == DECIMAL_OUT


def test_0で割ると止まる(tmp_path):
    for r in run_both(STOP, tmp_path):
        assert r.returncode == 1
        assert "0 で割ることはできません" in r.stderr


def test_読めない文字列で止まる(tmp_path):
    for r in run_both(BAD, tmp_path):
        assert r.returncode == 1
        assert "「1.2.3」は十進数として読めません" in r.stderr
