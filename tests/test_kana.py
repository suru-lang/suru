"""lib/仮名.suru のテスト: インタプリタとコンパイルしたバイナリで同じ結果になるか"""

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import suru_compile  # noqa: E402

KANA = """「仮名」 を 読み込んで 使う
「ｶﾞｷﾞｸﾞｹﾞｺﾞ ﾊﾟﾋﾟﾌﾟﾍﾟﾎﾟ ｳﾞｧｲｵﾘﾝ ｷｬｯﾁｰ｡」 を 全角カナ変換する
「ガギグゲゴ パピプペポ ヴァイオリン キャッチー。」 を 半角カナ変換する
「ﾊﾞﾟ」 を 全角カナ変換する
「ひらがな と ゝゞ」 を 片仮名変換する
「カタカナ ヽヾ ｶﾅ」 を 平仮名変換する
「やまだ　はなこ」 を 振込名義にする
「ヤマダ　ショウテン（カ」 を 振込名義にする
「Ｂｅｓｔ－１」 を 振込名義にする
「ﾔﾏﾀﾞ ﾊﾅｺ」 が 振込名義である
「山田」 が 振込名義である
「株式会社サンプル」 を 略語付振込名義にする
「サンプル　株式会社」 を 略語付振込名義にする
「ｶﾌﾞｼｷｶﾞｲｼｬ ｻﾝﾌﾟﾙ」 を 略語付振込名義にする
「いりょうほうじんしゃだん　さくら」 を 略語付振込名義にする
「特定非営利活動法人こども」 を 略語付振込名義にする
「やまだ　たろう」 を 略語付振込名義にする
"""

KANA_OUT = """ガギグゲゴ パピプペポ ヴァイオリン キャッチー。
ｶﾞｷﾞｸﾞｹﾞｺﾞ ﾊﾟﾋﾟﾌﾟﾍﾟﾎﾟ ｳﾞｧｲｵﾘﾝ ｷｬｯﾁｰ｡
バ゜
ヒラガナ ト ヽヾ
かたかな ゝゞ ｶﾅ
ﾔﾏﾀﾞ ﾊﾅｺ
ﾔﾏﾀﾞ ｼﾖｳﾃﾝ(ｶ
BEST-1
真
偽
ｶ)ｻﾝﾌﾟﾙ
ｻﾝﾌﾟﾙ(ｶ
ｶ)ｻﾝﾌﾟﾙ
ｲ)ｻｸﾗ
ﾄｸﾋ)ｺﾄﾞﾓ
ﾔﾏﾀﾞ ﾀﾛｳ
"""


def test_仮名(tmp_path):
    src = tmp_path / "prog.suru"
    src.write_text(KANA, encoding="utf-8")
    outs = [subprocess.run([sys.executable, str(ROOT / "suru.py"), str(src)], capture_output=True, text=True, encoding="utf-8", timeout=60)]
    if suru_compile.find_cc() is not None:
        exe = tmp_path / ("prog.exe" if os.name == "nt" else "prog")
        subprocess.run([sys.executable, str(ROOT / "suru_compile.py"), str(src), "-o", str(exe)], check=True)
        outs.append(subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", timeout=60))
    for r in outs:
        assert r.returncode == 0, r.stderr
        assert r.stdout == KANA_OUT
