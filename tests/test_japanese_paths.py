"""日本語の名前のファイル・フォルダ・引数・環境変数(#259)。

Windows のふつうの(A の)C の関数は、道や命令の文字をシステムのコードページで読むので、UTF-8 の日本語を
そのまま渡すと開けない。コンパイラは Windows 向けに作るとき、外部の関数の fopen などを実行時ライブラリの
rt_w_fopen などに付け替え、そこで UTF-16 にして W の関数を呼ぶ。

ここでは Python 版(suru_compile.py)と Go 版(cmd/suruc)の両方で、
- Windows 向けの IR で付け替えていること(どの OS でも確かめる)
- 作ったプログラムが日本語の名前のファイルを書く・見つける・読む・消すこと(手元の OS で動かす。Windows の CI でも流す)
を確かめる。動かす方は、UTF-8 のマニフェストを埋め込まずにリンクして、マニフェストがなくても動くことを確かめる。
"""

import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import suru_compile  # noqa: E402

WIN = sys.platform == "win32"
EXE = ".exe" if WIN else ""
needs_clang = pytest.mark.skipif(suru_compile.find_cc() is None, reason="clang がありません")

PROGRAM = """「ファイル」 を 読み込む
「環境」 を 読み込む
「プロセス」 を 読み込む
「標準」 を 読み込んで 使う

始める とは 以下の手順です
  「日本語のフォルダ」 を ファイル内のフォルダ作成します
  道 とは 「日本語のフォルダ/取得時刻.txt」
  「あいう」 を 道 へ ファイル内の書出します
  （道 を ファイル内の存在確認した 結果） を 表示します
  （道 を ファイル内の読込した 結果） を 表示します
  （「日本語のフォルダ」 を ファイル内のフォルダ確認した 結果） を 表示します
  （（（道 を ファイル内の実道取得した 結果） を 取出する） が 「/日本語のフォルダ/取得時刻.txt」 で 末尾一致である） を 表示します
  （（環境内の今のフォルダ取得した 結果） が 「作業場」 で 末尾一致である） を 表示します
  引数取得した 結果 を 表示します
  （「SURU_JP_TEST」 を 環境内の環境変数取得した 結果） を 表示します
  r とは （「b」 + 改行 + 「a」 + 改行） を 「sort」 で プロセス内の命令変換した 結果
  r の 出力 を 表示します
  道 を ファイル内の削除します
  （道 を ファイル内の存在確認した 結果） を 表示します
  以上です
始める
"""

WANT = "真\nあいう\n真\n真\n真\n（「引数あ」 と 「い」）\n値です\na\nb\n\n偽\n"


@pytest.fixture(scope="module")
def suruc(tmp_path_factory):
    if not shutil.which("go"):
        pytest.skip("go がない")
    out = tmp_path_factory.mktemp("go") / f"suruc{EXE}"
    subprocess.run(["go", "build", "-o", str(out), "./cmd/suruc"], cwd=ROOT, check=True)
    return out


def _ll(kind, suruc_path, src, ll, env=None):
    """kind(「Python」か「Go」)のコンパイラで IR を作る"""
    if kind == "Python":
        cmd = [sys.executable, str(ROOT / "suru_compile.py"), "--ll", str(src)]
    else:
        cmd = [str(suruc_path), "--ll", str(src), "-o", str(ll)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    assert r.returncode == 0, r.stderr
    return ll.read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", ["Python", "Go"])
def test_Windows_向けでは道の関数を_rt_w_に付け替える(tmp_path, kind, request):
    suruc_path = request.getfixturevalue("suruc") if kind == "Go" else None
    src = tmp_path / "道.suru"
    src.write_text(PROGRAM, encoding="utf-8")
    ll = tmp_path / "道.ll"
    env = dict(os.environ, SURU_TARGET="x86_64-w64-mingw32")
    ir = _ll(kind, suruc_path, src, ll, env)
    for name in ("fopen", "access", "unlink", "mkdir", "opendir", "closedir", "getcwd", "getenv", "popen", "mkstemp"):
        assert f"@rt_w_{name}(" in ir, name
        assert f"@{name}(" not in ir, name
    assert "@fread(" in ir  # 道を受け取らないものはそのまま
    env = dict(os.environ, SURU_TARGET="x86_64-linux-gnu")
    ir = _ll(kind, suruc_path, src, ll, env)
    assert "@fopen(" in ir and "rt_w_" not in ir


@needs_clang
@pytest.mark.parametrize("kind", ["Python", "Go"])
def test_日本語の名前のファイルを書いて読んで消せる(tmp_path, kind, request):
    suruc_path = request.getfixturevalue("suruc") if kind == "Go" else None
    src = tmp_path / "道.suru"
    src.write_text(PROGRAM, encoding="utf-8")
    ll = tmp_path / "道.ll"
    _ll(kind, suruc_path, src, ll)
    # suru_compile.build と同じにリンクするが、Windows でも UTF-8 のマニフェストは埋め込まない
    cc = suru_compile.find_cc()
    exe = tmp_path / f"prog{EXE}"
    cmd = [cc, "-O1", "-w", str(ll), suru_compile.runtime_object(cc), "-o", str(exe)] + suru_compile.link_flags(str(ll))
    if WIN:
        if shutil.which("ld.lld"):
            cmd.append("-fuse-ld=lld")
        cmd += ["-lm", "-Wl,-Bstatic", "-lpthread", "-Wl,-Bdynamic", "-lws2_32"]
    else:
        cmd += ["-lm", "-lpthread"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    work = tmp_path / "作業場"
    work.mkdir()
    temp = tmp_path / "一時の場所"  # 日本語のユーザー名の Windows の TEMP(C:\Users\山田\AppData\Local\Temp)のように
    temp.mkdir()
    env = dict(os.environ, SURU_JP_TEST="値です", TEMP=str(temp), TMP=str(temp))
    r = subprocess.run([str(exe), "引数あ", "い"], cwd=work, capture_output=True, env=env, timeout=120)
    out = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    assert (r.returncode, out) == (0, WANT), r.stderr.decode("utf-8", "replace")
    assert (work / "日本語のフォルダ").is_dir()
    assert list((work / "日本語のフォルダ").iterdir()) == []
    if WIN:
        assert list(temp.iterdir()) == []  # 一時ファイルは日本語の TEMP に作って消した
