# tests/interp/ の試験で一緒に使う する のプログラムと補助(#298 で test_suru.py から分けた)。
#
# tests/parity/test_go_compiler.py は、ここのプログラムも Go 版と Python 版で比べます
import pathlib
import sys

import pytest  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from suru import Call, ListLit, SuruError, Var, format_error, parse_program, run, Interpreter  # noqa: E402,F401


ADD = "a　と　b　を加算する　とは　a + b\n"


TRIPLE = "引数　を三倍する　とは　引数　と　引数　を加算して　引数　を加算する\n"


DIV = "a を b で 割った数にする とは a / b\n"


LIST = "リスト とは 1 と 2 と 3\n"


TRIPLE2 = "x を三倍する とは x * 3\n"


POINT = "点 とは 横 と 縦 の 組\n"


SHAPE = "図形 とは 半径 の 円 か 幅 と 高 の 長方形\n"


def _text(src):
    from suru import Interpreter
    return Interpreter().run_text(src)


AREA = SHAPE + """形 を 面積にする とは
  もし 形 が
    半径 の 円 ならば 3 * 半径 ^ 2
    幅 と 高 の 長方形 ならば 幅 * 高
"""


COMPARABLE = """比較可能 という 性質 とは
  a と b を 比較する
  a と b を 大きい方にする とは
    もし （a と b を 比較する） > 0 ならば a そうでなければ b
"""


def _io(src, inputs=()):
    """実行して、(表示された行, トップレベルの値) を返す"""
    from suru import Interpreter
    out, feed = [], list(inputs)

    def read(prompt):
        out.append(prompt)
        if not feed:
            raise EOFError
        return feed.pop(0)

    values = Interpreter(out=out.append, read=read).run(src)
    return out, values


LOOP = "n を 数え上げする とは 手順\n  n を 表示する\n  もし n < 30000 ならば n + 1 を 数え上げする そうでなければ 「終わり」 を 表示する\n"


MAYBE = (
    "『たぶん』とは、値の在か不在。\n"
    "『たぶん』は連鎖可能。ただし、mをfで連鎖するとは、もしmが値の在ならばfを値に適用する、そうでなければ不在。"
    "ただし、xを結果にするとは、xの在。\n"
    "xを半分にするとは、もしx%2==0ならばx/2の在、そうでなければ不在。\n"
)


def _error(src: str) -> SuruError:
    with pytest.raises(SuruError) as info:
        run(src)
    return info.value


SHAPES = "図形 とは 半径 の 円 か 幅 と 高 の 長方形\n"


EVEN = "n が 偶数である とは n % 2 が 0\n"


MATH = (
    "円周率 とは 3\n"
    "x を 二乗する とは x * x\n"
    "r を 円の面積にする とは 円周率 * （r を 二乗する）\n"
    "図形 とは 半径 の 円 か 幅 と 高 の 長方形\n"
)


def _files(tmp_path, **files):
    for name, src in files.items():
        (tmp_path / f"{name}.suru").write_text(src, encoding="utf-8")


def _run_in(tmp_path, src):
    from suru import Interpreter
    it = Interpreter()
    it.ctx.base_dir = str(tmp_path)
    return it.run_text(src)


STD_CASES = [
    ("3.7 を 切捨する", "3"), ("-3.2 を 切捨する", "-4"), ("3.2 を 切上する", "4"), ("2.5 を 四捨五入する", "3"),
    ("16 を 平方根にする", "4"), ("7 を 2 で 商にする", "3"),
    ("3 と 7 と 5 を 最大値にする", "7"), ("3 と 7 と 5 を 最小値にする", "3"), ("2 と 4 を 平均する", "3"),
    ("1 から 4 を 範囲にする", "（1 と 2 と 3 と 4）"), ("3 から 1 を 範囲にする", "空"),
    ("4 が 偶数である", "真"), ("3 が 奇数である", "真"), ("0 が 正である", "偽"), ("-1 が 負である", "真"),
    ("（1 と 2 と 3） を 逆順にする", "（3 と 2 と 1）"), ("「abc」 を 逆順にする", "cba"),
    ("（1 と 2 と 3） から 2 を 先頭取得する", "（1 と 2）"), ("「abcde」 から 2 を 先頭削除する", "cde"),
    ("（5 と 6 と 7） から 1 を 番目取得する", "5"), ("「abc」 から 3 を 番目取得する", "c"),
    ("（5 と 6） が 6 を 含有である", "真"), ("「hello」 が 「lo」 を 含有である", "真"), ("（5 と 6） が 7 を 含有でない", "真"),
    ("（1 と 2 と 1 と 3） から 1 を 除去する", "（2 と 3）"), ("（1 と 2 と 1 と 3） を 一意にする", "（1 と 2 と 3）"),
    ("（3 と 1 と 2 と 1） を 整列する", "（1 と 1 と 2 と 3）"), ("（3 と 1.5 と 2） を 整列する", "（1.5 と 2 と 3）"),
    ("（「b」 と 「a」 と 「あ」 と 「B」） を 整列する", "（「B」 と 「a」 と 「b」 と 「あ」）"), ("空 を 整列する", "空"),
    ("（「bb」 と 「a」 と 「ccc」 と 「d」） を （s を 受け取って s の 長さ を 返すこと） で 基準整列する",
     "（「a」 と 「d」 と 「bb」 と 「ccc」）"),
    ("（1 と 2 と 3） を （x を 受け取って 0 - x を 返すこと） で 基準整列する", "（3 と 2 と 1）"),
    ("（（1 から 5000 を 範囲にする） を 逆順にして 整列する） の 先頭", "1"), ("（1 と 2） と （3 と 4） を 連結する", "（1 と 2 と 3 と 4）"),
    ("（1 と 2 と 4） から 偶数であること で 計数する", "2"), ("（2 と 4） が 偶数であること で 全部真である", "真"),
    ("（1 と 3） が 偶数であること で 一部真である", "偽"), ("0 を 3 で 複製する", "（0 と 0 と 0）"),
    ("「abc」 を 文字分解する", "（「a」 と 「b」 と 「c」）"), ("「a,b」 を 「,」 で 分割する", "（「a」 と 「b」）"),
    ("（「a」 と 「b」） を 「-」 で 結合する", "a-b"), ("「banana」 を 「a」 から 「o」 へ 置換する", "bonono"),
    ("「abc」 を 大文字にする", "ABC"), ("「ABC」 を 小文字にする", "abc"), ("「　x 」 を 空白除去する", "x"),
    ("「abc」 が 「ab」 で 先頭一致である", "真"), ("「abc」 が 「ab」 で 末尾一致である", "偽"),
]


def _serve_in_thread(src: str, out: list) -> None:
    import threading

    from net_helper import HTTP_DIR

    it = Interpreter(out=out.append)
    it.ctx.base_dir = str(HTTP_DIR)
    threading.Thread(target=lambda: it.run(src), daemon=True).start()


PARAM_FOLD = """文字列 の リスト を 甲 から （甲 を 文字列 で 受け取って 甲 を 返すこと） で 順畳込する は 甲
行 を 初め から 処理 で 順畳込する とは
  もし 行 が 空 ならば 初め
  そうでなければ （行 の 残り） を （初め を 行 の 先頭 で 処理する） から 処理 で 順畳込する
数 を 文字列 で 足込する とは 数 + （文字列 を 数値にする）
"""


FINALLY = """「標準」 を 読み込んで 使う
片付ける とは 「片付けた」 を 表示する
成功例 とは （「本体」 を 表示する） を 片付ける で 後始末実行する
失敗例 とは 手順
  「途中」 を 表示する
  「x」 を 数値にして 表示する
始めする とは 手順
  r とは 成功例 を 試行した 結果
  r を 表示する
  s とは （失敗例 を 片付ける で 後始末実行する） を 試行した 結果
  s を 表示する
始めする
"""


def _io_into(out, src):
    from suru import Interpreter
    Interpreter(out=out.append).run(src)


PARTS = "x を 壊数する とは\n  x を 数値にする\n"


PARTS_MAIN = "# 本体\n\n「部品」 を 読み込む\n（「a」 を 部品内の壊数する） + 1\n"


PARTS_ERR = "エラー: 「部品.suru」の2行目 7文字目: 「a」は数値にできません\n    x を 数値にする\n         ^"


TYPE_A = """応答 とは 状態 と 本文 の 組
応答 は 表示可能
  r を 文字列化する とは 「甲の応答 」 + （r の 状態 を 文字列化する）
x を 甲作成する とは （x と 「甲」 の 応答）
（s と b の 応答） を 甲状態取得する とは s
"""


TYPE_B = """応答 とは 番号 の 応答 か 空応答
x を 乙作成する とは x の 応答
（n の 応答） を 乙番号取得する とは n
空応答 を 乙番号取得する とは 0
"""


TYPE_VARS = """「甲」 を 読み込む
「乙」 を 読み込む
甲内の応答 に 数 を 合計する は 数
応答 に 要求 を 合計する とは
  本文 とは 応答 の 状態 + 要求
  本文
x を 試験する とは
  応答 とは x + 1
  応答
ただし 要求 とは 2
（1 と 「a」 の 甲内の応答） に 3 を 合計する
5 を 試験する
"""
