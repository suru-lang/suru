# する のインタプリタの試験: ファイルの読み込み・標準ライブラリ・通信・HTTP・後始末・ファイルごとの型の名前(#298 で test_suru.py から分けた)
import pathlib
import sys

import pytest  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from suru import SuruError, format_error, parse_program, run, Interpreter  # noqa: E402
from suru_programs import FINALLY, MATH, PARAM_FOLD, PARTS, PARTS_ERR, PARTS_MAIN, STD_CASES, TYPE_A, TYPE_B, TYPE_VARS, _files, _io, _io_into, _run_in, _serve_in_thread, _text  # noqa: E402

# --- ファイルの読み込み -------------------------------------------------------
def test_ファイルを読み込む(tmp_path):
    _files(tmp_path, 数学=MATH)
    assert _run_in(tmp_path, "「数学」 を 読み込む\n数学内の円周率\n2 を 数学内の円の面積にする") == ["3", "12"]
    assert _run_in(tmp_path, "「数学」を読み込む。（1と2と3）を数学内の二乗することで写像する。") == ["（1 と 4 と 9）"]
    # 型と形は「・」なしで使える
    assert _run_in(tmp_path, "「数学」 を 読み込む\n（2 の 円） の 半径") == ["2"]

def test_読み込んだ名前は区切って使う(tmp_path):
    _files(tmp_path, 数学=MATH)
    with pytest.raises(SuruError, match="「円周率」は定義されていません"):
        _run_in(tmp_path, "「数学」 を 読み込む\n円周率")
    # 「数学」を読み込んでいなければ「数学内」はふつうの名前。同じ名前を自分で定義してもぶつからない
    assert _run_in(tmp_path, "数学内 とは 5\n数学内") == ["5"]
    assert _run_in(tmp_path, "「数学」 を 読み込む\n円周率 とは 4\n円周率 + 数学内の円周率") == ["7"]
    with pytest.raises(SuruError, match="定義できません"):
        _run_in(tmp_path, "数学内の円周率 とは 4")

def test_読み込みのまちがい(tmp_path):
    _files(tmp_path, 式付="x とは 1\nx を 表示する\n", 甲="「乙」 を 読み込む\n", 乙="「甲」 を 読み込む\n")
    with pytest.raises(SuruError, match="ファイル「不在.suru」が見つかりません"):
        _run_in(tmp_path, "「不在」 を 読み込む")
    with pytest.raises(SuruError, match="「式付.suru」の2行目.*定義だけを書いてください"):
        _run_in(tmp_path, "「式付」 を 読み込む")
    with pytest.raises(SuruError, match="自分自身を読み込む"):
        _run_in(tmp_path, "「甲」 を 読み込む")

def test_読み込んだファイルの中の読み込み(tmp_path):
    _files(tmp_path, 基本="n を 倍にする とは n * 2\n", 応用="「基本」 を 読み込む\nn を 四倍にする とは n を 基本内の倍にして 基本内の倍にする\n")
    assert _run_in(tmp_path, "「応用」 を 読み込む\n3 を 応用内の四倍にする") == ["12"]
    with pytest.raises(SuruError, match="定義されていません"):
        _run_in(tmp_path, "「応用」 を 読み込む\n3 を 応用内の基本内の倍にする")

# --- 標準ライブラリ -----------------------------------------------------------
@pytest.mark.parametrize("src,want", STD_CASES, ids=[c[0] for c in STD_CASES])
def test_標準ライブラリ(tmp_path, src, want):
    assert _run_in(tmp_path, "「標準」 を 読み込んで 使う\n" + src) == [want]

def test_標準ライブラリは前置きを付けて使う(tmp_path):
    assert _run_in(tmp_path, "「標準」 を 読み込む\n（3 と 1） を 標準内の整列する\n4 が 標準内の偶数である") == ["（1 と 3）", "真"]
    assert _run_in(tmp_path, "「標準」を読み込む。（1と2）を標準内の逆順にする。") == ["（2 と 1）"]
    with pytest.raises(SuruError, match="「整列する」は定義されていません"):
        _run_in(tmp_path, "「標準」 を 読み込む\n（3 と 1） を 整列する")
    # 組み込みも読み込まなければ使えない
    with pytest.raises(SuruError, match="「逆順にする」は定義されていません"):
        _run_in(tmp_path, "（1 と 2） を 逆順にする")

def test_読み込んで使う(tmp_path):
    _files(tmp_path, 数学=MATH)
    assert _run_in(tmp_path, "「数学」 を 読み込んで 使う\n円周率 + 数学内の円周率\n3 を 二乗する") == ["6", "9"]
    assert _run_in(tmp_path, "「数学」を読み込んで使います。2を二乗する。") == ["4"]
    # 自分の定義が優先(標準のものは前置きで使える)
    src = "「標準」 を 読み込んで 使う\nxs を 逆順にする とは xs\n（1 と 2） を 逆順にする\n（1 と 2） を 標準内の逆順にする"
    assert _run_in(tmp_path, src) == ["（1 と 2）", "（2 と 1）"]
    # 標準の中の関数は、自分の定義に影響されない
    assert _run_in(tmp_path, "「標準」 を 読み込んで 使う\n空 を 除去する とは 空\n（2 と 1） を 一意にする") == ["（2 と 1）"]

def test_読み込んで使う名前がぶつかる(tmp_path):
    _files(tmp_path, 甲="x を 逆順にする とは 1\n")
    with pytest.raises(SuruError, match="「逆順にする」は「標準」と「甲」の両方にあります"):
        _run_in(tmp_path, "「標準」 を 読み込んで 使う\n「甲」 を 読み込んで 使う\n1")
    assert _run_in(tmp_path, "「標準」 を 読み込んで 使う\n「甲」 を 読み込む\n5 を 甲内の逆順にする") == ["1"]
    assert _run_in(tmp_path, "「標準」 を 読み込んで 使う\n「甲」 を 読み込んで 使う\nx を 逆順にする とは 2\n0 を 逆順にする") == ["2"]
    with pytest.raises(SuruError, match="のように書いて読み込みます"):
        _run_in(tmp_path, "「標準」 を 読み込んで 表示する")

def test_標準ライブラリのまちがい(tmp_path):
    for src, msg in [
        ("-4 を 平方根にする", "負の数「-4」の平方根"),
        ("（1 と 2） から 3 を 番目取得する", "3番目はありません"),
        ("空 を 最大値にする", "当てはまる|ありません|最大値"),
        ("「a」 を 「」 で 分割する", "空の文字列"),
        ("1.5 から 3 を 範囲にする", "整数"),
    ]:
        with pytest.raises(SuruError, match=msg):
            _run_in(tmp_path, "「標準」 を 読み込んで 使う\n" + src)

def test_自分のフォルダの同じ名前のファイルが先(tmp_path):
    _files(tmp_path, 標準="x とは 1\n")
    assert _run_in(tmp_path, "「標準」 を 読み込む\n標準内のx") == ["1"]

def test_data_files_found():
    # lib/ と runtime/ は、リポジトリでも pip で入れたとき(suru_data/)でも見つかる
    import os

    import suru
    import suru_compile

    assert os.path.exists(suru.STD_PATH)
    assert os.path.exists(suru_compile.RUNTIME)

def test_version(capsys):
    import suru

    assert suru.main(["suru", "--version"]) == 0
    assert suru.__version__ in capsys.readouterr().out

# --- 文字とバイト(標準)・通信 ---------------------------------------------
def test_バイト数と文字():
    src = "「標準」 を 読み込んで 使う\n「aあ」 を バイト数にする\n12354 を 文字にする\n「あ」 を 文字コードにする\n改行 の 長さ\n復帰改行 を バイト数にする\n"
    assert run(src) == [4, "あ", 12354, 1, 2]

def test_文字にできない番号はエラー():
    with pytest.raises(SuruError, match="「-1」は文字の番号ではありません"):
        run("「標準」 を 読み込んで 使う\n-1 を 文字にする\n")

def test_通信は読み込まないと使えない():
    with pytest.raises(SuruError, match="定義されていません"):
        run("「標準」 を 読み込む\n標準内の待受開始する\n")

def test_開いていない接続はエラー():
    with pytest.raises(SuruError, match="「5」は開いている待受口か接続ではありません"):
        run("「通信」 を 読み込む\n5 を 通信内の切断する\n")

def test_通信のサーバーに答えてもらう():
    import threading

    from net_helper import REQUESTS, SERVER, ask, expected, free_port

    port = free_port()
    ready = threading.Event()
    errors: list = []

    def serve():
        try:
            Interpreter(out=lambda s: ready.set()).run(SERVER.replace("PORT", str(port)))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
            ready.set()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    assert ready.wait(10) and not errors
    for head, body in REQUESTS:
        assert ask(port, head, body) == expected(head, body)
    t.join(10)
    assert not t.is_alive() and not errors

def test_通信でこちらからつなぐ():
    from net_helper import CLIENT, CLIENT_OUT, answer_once, free_port

    port = free_port()
    t = answer_once(port)
    out: list = []
    Interpreter(out=out.append).run(CLIENT.replace("PORT", str(port)))
    t.join(10)
    assert out == CLIENT_OUT

def test_バイト列受信するは文字の途中で切れても壊さない():
    from net_helper import CLIENT_BYTES, CLIENT_BYTES_OUT, answer_once, free_port

    port = free_port()
    t = answer_once(port)
    out: list = []
    Interpreter(out=out.append).run(CLIENT_BYTES.replace("PORT", str(port)))
    t.join(10)
    assert out == CLIENT_BYTES_OUT

def test_つなげない相手はエラー():
    from net_helper import free_port

    with pytest.raises(SuruError, match="「接続する」で通信に失敗しました"):
        run(f"「通信」 を 読み込む\n「127.0.0.1」 に {free_port()} で 通信内の接続する\n")
    with pytest.raises(SuruError, match="「接続する」で通信に失敗しました"):
        run("「通信」 を 読み込む\n「no-such-host.invalid」 に 80 で 通信内の接続する\n")

# --- HTTP ---------------------------------------------------------------------
def test_バイト列を送る():
    import threading

    from net_helper import BYTES_EXPECTED, BYTES_SERVER, free_port, read_all

    port = free_port()
    ready = threading.Event()
    out: list = []
    threading.Thread(target=lambda: Interpreter(out=lambda s: (out.append(s), ready.set())).run(
        BYTES_SERVER.replace("PORT", str(port))), daemon=True).start()
    assert ready.wait(10)
    assert read_all(port) == BYTES_EXPECTED

def test_バイト列送信するにはバイト列を渡す():
    with pytest.raises(SuruError, match="「バイト列送信する」の「を」はバイト列でなければなりません"):
        run("「通信」 を 読み込む\n「a」 を 1 へ 通信内のバイト列送信する\n")

def test_HTTPのサーバー():
    from net_helper import HTTP_SERVER, free_port, http, wait_http

    port = free_port()
    _serve_in_thread(HTTP_SERVER.replace("PORT", str(port)), [])
    wait_http(port)
    status, headers, body = http(port)
    assert (status, body, headers["Content-Type"]) == (200, "こんにちは", "text/plain; charset=utf-8")
    assert http(port, "/zz?q=1")[::2] == (404, "見つかりません: /zz?q=1")

def test_HTTPのサーバーは動作でも答える():
    from net_helper import HTTP_ACTION_SERVER, free_port, http, wait_http

    port = free_port()
    out: list = []
    _serve_in_thread(HTTP_ACTION_SERVER.replace("PORT", str(port)), out)
    wait_http(port)
    assert http(port, "/post", "本文です", {"X-Name": "taro"})[::2] == (200, "本文です/taro")
    assert out[-1] == "POST /post"

def test_試行するは失敗したら代わりを行う(capsys):
    # 失敗は動作を行っている途中(手順の中)で起きる。試行する の引数を作るときのエラーは止まる
    src = "「標準」 を 読み込んで 使う\n" \
        "x を 壊すする とは 手順\n  「前」 を 表示する\n  空 の 先頭 を 表示する\n" \
        "（1 を 壊すする） を （「代わり」 を 表示する） で 試行してから 表示する\n" \
        "（「ok」 を 表示する） を （「x」 を 表示する） で 試行する\n" \
        "（1 を 壊すする） を （「pure」 を 結果にする） で 試行してから 表示する\n"
    assert _io(src)[0] == ["前", "代わり", "代わり", "ok", "前", "pure"]
    assert capsys.readouterr().err.count("空のリストに「先頭」はありません") == 2

def test_試行するには動作を渡す():
    with pytest.raises(SuruError, match="試行する"):
        run("「標準」 を 読み込んで 使う\n（「a」 を 表示する） を 1 で 試行する\n")

def test_HTTPのサーバーは失敗しても止まらない():
    from net_helper import HTTP_SERVER, abuse, free_port, http, wait_http

    port = free_port()
    _serve_in_thread(HTTP_SERVER.replace("PORT", str(port)), [])
    wait_http(port)
    abuse(port)
    assert http(port)[::2] == (200, "こんにちは")

# --- 受け取った関数を名前+「する」で呼ぶ ---
def test_受け取った関数を名前で呼ぶ():
    assert _text(PARAM_FOLD + "（「1」 と 「2」 と 「3」） を 0 から 足込すること で 順畳込する\n"
               "（「a」 と 「b」） を 「」 から （s を t で 受け取って s + t + 「!」 を 返すこと） で 順畳込する") == ["6", "a!b!"]

def test_受け取った関数を名前で呼ぶ_無名関数と手順と部分適用():
    out, _ = _io("変換 を 二回表示する とは 手順\n  1 を 変換して 表示する\n  2 を 変換して 表示する\n"
                 "（x を 受け取って x * 10 を 返すこと） を 二回表示する\n"
                 "a を b に 掛数する とは a * b\n"
                 "（3 に 掛数すること） を 二回表示する")
    assert out == ["10", "20", "3", "6"]

def test_同じ名前の局所の関数と外の関数():
    src = ("処理 を 呼出する とは 1 を 処理する\n"
           "処理 を 局所呼出する とは\n  x を 処理する とは x + 100\n  1 を 処理する\n"
           "表示 を 引数優先する とは 5 を 表示する\n"
           "（x を 受け取って x * 2 を 返すこと） を 呼出する\n"
           "（x を 受け取って x * 2 を 返すこと） を 局所呼出する\n"
           "（x を 受け取って x * 3 を 返すこと） を 引数優先する")
    assert _text(src) == ["2", "101", "15"]

def test_局所の定義に入れた組の関数を名前で呼ぶ():
    # #141: 手順でない本体の局所定義(遅延した値)を「名前する」で呼ぶ
    src = ("箱 とは 関 の 組\n"
           "x を b で 使用する とは\n  加え とは b の 関\n  x を 0 で 加えする\n"
           "b とは 関 は （a を i で 受け取って a + i を 返すこと） の 箱\n"
           "5 を b で 使用する\n"
           "（7 を b で 使用する） + 1")
    assert _text(src) == ["5", "8"]

# --- 後始末実行する ---
def test_後始末実行するは成功でも失敗でも後始末を行う():
    out, _ = _io(FINALLY)
    assert out == ["本体", "片付けた", "（値 は 「本体」 の 成功）", "途中", "片付けた", "（理由 は 「「x」は数値にできません」 の 失敗）"]

def test_後始末実行するは後始末のあとで同じエラーを続ける():
    from suru import SuruError
    out = []
    with pytest.raises(SuruError) as info:
        _io_into(out, "「標準」 を 読み込んで 使う\n壊す とは 手順\n  「途中」 を 表示する\n  「x」 を 数値にして 表示する\n壊す を （「片付けた」 を 表示する） で 後始末実行する")
    assert str(info.value) == "4行目 9文字目: 「x」は数値にできません" and out == ["途中", "片付けた"]

def test_後始末実行するは動作だけを受け取る():
    from suru import SuruError
    with pytest.raises(SuruError, match="「後始末実行する」の「で」は動作でなければなりません"):
        _text("「標準」 を 読み込んで 使う\n（「a」 を 表示する） を 1 で 後始末実行する")

def test_入力確認するは入力の終わりで無():
    out, _ = _io("""文字列 の 有無 を 応答する は 文字列 の 動作
（s の 有） を 応答する とは 手順
  「> 」 + s を 表示する
  「? 」 を 入力確認してから 応答する
無 を 応答する とは 「おしまい」 を 表示する
「? 」 を 入力確認してから 応答する
""", ["a", "b"])
    assert out == ["? ", "> a", "? ", "> b", "? ", "おしまい"]

def test_もしの枝のした結果は選んだ枝だけ行う():
    out, _ = _io("""n を 質問する とは 手順
  答 とは もし n > 1 ならば 「大? 」 を 入力した 結果 そうでなければ 「小」
  追加 とは もし n > 5 ならば 「x」 そうでなければ もし n > 1 ならば 「中? 」 を 入力した 結果 そうでなければ 「-」
  答 + 追加 を 表示する
方法 を 処理する とは 手順
  本文 とは もし 方法 が 「HEAD」 ならば 「」 そうでなければ 「本文? 」 を 入力した 結果
  本文 の 長さ を 結果にする
1 を 質問する
3 を 質問する
「HEAD」 を 処理してから 表示する
「GET」 を 処理してから 表示する
""", ["3", "4", "abc"])
    assert out == ["小-", "大? ", "中? ", "34", "0", "本文? ", "3"]

# --- 読み込んだファイルの中の実行時エラーは、ファイルの名前と行 ---
def test_読み込んだファイルの中の実行時エラーはファイルの名前を付ける(tmp_path):
    (tmp_path / "部品.suru").write_text(PARTS, encoding="utf-8")
    with pytest.raises(SuruError) as info:
        _run_in(tmp_path, PARTS_MAIN)
    assert str(info.value) == "「部品.suru」の2行目 7文字目: 「a」は数値にできません"  # 自分のファイルの中はその位置
    assert format_error(info.value, PARTS_MAIN) == PARTS_ERR
    with pytest.raises(SuruError, match="^1行目 5文字目: 無を取り出しました\\(「基本.suru」の[0-9]+行目 [0-9]+文字目\\)$"):
        _run_in(tmp_path, "無 を 取出する")

# --- 型の名前はファイルごと ---
def test_型の名前はファイルごとに分かれる(tmp_path):
    _files(tmp_path, 甲=TYPE_A, 乙=TYPE_B)
    head = "「甲」 を 読み込む\n「乙」 を 読み込む\n"
    assert _run_in(tmp_path, head + "1 を 甲内の甲作成する\n（2 を 乙内の乙作成する） を 乙内の乙番号取得する\n"
                   "（3 と 「x」 の 甲内の応答） の 本文\n（5 の 乙内の応答）\n乙内の空応答 を 乙内の乙番号取得する\n"
                   "（3 と 「x」 の 甲内の応答） を 甲内の甲状態取得する") == ["甲の応答 1", "2", "x", "（番号 は 5 の 応答）", "0", "3"]
    # 片方だけ読み込めば、前置きなしでも書ける
    assert _run_in(tmp_path, "「乙」 を 読み込む\n（5 の 応答） を 乙内の乙番号取得する\n空応答") == ["5", "空応答"]
    with pytest.raises(SuruError, match="「応答」は「甲」と「乙」の両方にある型か形の名前です。「甲内の応答」のように"):
        _run_in(tmp_path, head + "（5 の 応答）")

def test_型と同じ名前の変数は2つのファイルにあっても使える(tmp_path):
    # 2つのファイルにある型の名前でも、変数や引数の名前にしたなら変数として読む(#105)
    from suru_check import check
    _files(tmp_path, 甲=TYPE_A, 乙=TYPE_B)
    assert _run_in(tmp_path, TYPE_VARS) == ["4", "6"]
    check(TYPE_VARS, str(tmp_path))

def test_型の名前はファイルごとに分かれる_型の検査(tmp_path):
    from suru_check import check
    _files(tmp_path, 甲=TYPE_A, 乙=TYPE_B)
    head = "「甲」 を 読み込む\n「乙」 を 読み込む\n"
    check(head + "甲内の応答 を 表示用にする は 文字列\nr を 表示用にする とは r の 本文\n（1 と 「a」 の 甲内の応答） を 表示用にする\n", str(tmp_path))
    with pytest.raises(SuruError, match="乙内の応答"):
        check(head + "甲内の応答 を 表示用にする は 文字列\nr を 表示用にする とは r の 本文\n（1 の 乙内の応答） を 表示用にする\n", str(tmp_path))

# 書き方を案内するエラー(#155)
@pytest.mark.parametrize("src,msg", [
    ("xs とは （1 と 2） の それぞれ を （x を 受け取って x * 2 を 返すこと）\n",
     "1行目 47文字目: 「それぞれ」の後には「…する」で終わる関数の名前を書きます(無名関数を使うときは「xs を （x を 受け取って … を 返すこと） で 写像する」と書きます)"),
    ("s とは 「1」\n（もし s を 文字列化する が\n  「1」 ならば 1\n  そうでなければ 0） を 表示する\n",
     "2行目 16文字目: 「もし 値 が」の場合分けで値に呼び出しを書くときは、括弧で囲んでください(「もし （s を JSON解析する） が」のように書きます)"),
    ("x を 調べする とは y\n  ただし y とは x + 1\n（3 を 調べする） を 表示する\n",
     "2行目 3文字目: 「ただし」は、付け足す定義の行と同じ字下げで書いてください(字下げした行は前の行の続きとして読みます)"),
])
def test_書き方を案内するエラー(src, msg):
    with pytest.raises(SuruError) as e:
        parse_program(src)
    assert str(e.value) == msg
