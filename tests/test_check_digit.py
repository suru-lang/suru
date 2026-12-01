"""lib/検査数字.suru のテスト: インタプリタとコンパイルしたバイナリで同じ結果になるか"""

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import suru_compile  # noqa: E402

CHECK = """「検査数字」 を 読み込んで 使う
「12345678901」 を 個人番号検査数字計算する
「123456789018」 が 個人番号である
「123456789019」 が 個人番号である
「00000000000」 を 個人番号検査数字計算する
「1234567890」 を 個人番号検査数字計算する
「000012050002」 を 法人番号検査数字計算する
「7000012050002」 が 法人番号である
「7000012050003」 が 法人番号である
「411111111111111」 を Luhn検査数字計算する
「4111111111111111」 が Luhn番号である
「79927398713」 が Luhn番号である
「4111-1111」 を Luhn検査数字計算する
「490123456789」 を JAN検査数字計算する
「4901234567894」 が JANコードである
「49012347」 が JANコードである
「４９０１２３４」 を JAN検査数字計算する
"""

CHECK_OUT = """（値 は 8 の 成功）
真
偽
（値 は 0 の 成功）
（理由 は 「「1234567890」は11桁の数字ではありません」 の 失敗）
（値 は 7 の 成功）
真
偽
（値 は 1 の 成功）
真
真
（理由 は 「「4111-1111」は数字ではありません」 の 失敗）
（値 は 4 の 成功）
真
真
（理由 は 「「４９０１２３４」は12桁か7桁の数字ではありません」 の 失敗）
"""


def test_検査数字(tmp_path):
    src = tmp_path / "prog.suru"
    src.write_text(CHECK, encoding="utf-8")
    outs = [subprocess.run([sys.executable, str(ROOT / "suru.py"), str(src)], capture_output=True, text=True, encoding="utf-8", timeout=60)]
    if suru_compile.find_cc() is not None:
        exe = tmp_path / ("prog.exe" if os.name == "nt" else "prog")
        subprocess.run([sys.executable, str(ROOT / "suru_compile.py"), str(src), "-o", str(exe)], check=True)
        outs.append(subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", timeout=60))
    for r in outs:
        assert r.returncode == 0, r.stderr
        assert r.stdout == CHECK_OUT
