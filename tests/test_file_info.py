"""lib/ファイル.suru のフォルダの一覧とファイルの情報(#262 段階1)。

readdir の struct dirent と stat の struct stat は、欄の位置が OS(と macOS では CPU)ごとに違う。
lib はその位置を OS ごとに選び、Windows 向けには実行時ライブラリの rt_w_readdir・rt_w_stat が
UTF-8 の道を UTF-16 にして読む。ここではインタプリタ・Python 版と Go 版のコンパイラで同じに動くことを、
手元の OS で確かめる(Windows と macOS の CI でも流す)。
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

PROGRAM = """「ファイル」 を 読み込む
「標準」 を 読み込んで 使う

始める とは 以下の手順です
  「中」 を ファイル内のフォルダ一覧取得してから 表示します
  「空のフォルダ」 を ファイル内のフォルダ一覧取得してから 表示します
  i とは 「中/日本語.txt」 を ファイル内の情報取得した 結果
  i の 大きさ を 表示します
  i の 更新時刻 を 切捨して 表示します
  「中/a.txt」 を ファイル内の大きさ取得してから 表示します
  「中/a.txt」 を ファイル内の更新時刻取得してから 切捨して 表示します
  「中/空.txt」 を ファイル内の大きさ取得してから 表示します
  以上です
始める
"""

WANT = "（「a.txt」 と 「サブ」 と 「日本語.txt」 と 「空.txt」）\n空\n9\n1767323045\n5\n1700000000\n0\n"

MISSING_DIR = "「ファイル」 を 読み込む\n「ない」 を ファイル内のフォルダ一覧取得する\n"
MISSING_FILE = "「ファイル」 を 読み込む\n「ない.txt」 を ファイル内の情報取得する\n"


def _prepare(d: pathlib.Path) -> None:
    (d / "中" / "サブ").mkdir(parents=True)
    (d / "空のフォルダ").mkdir()
    (d / "中" / "日本語.txt").write_bytes("あいう".encode("utf-8"))
    (d / "中" / "a.txt").write_bytes(b"hello")
    (d / "中" / "空.txt").write_bytes(b"")
    os.utime(d / "中" / "日本語.txt", (1767323045.5, 1767323045.5))
    os.utime(d / "中" / "a.txt", (1700000000, 1700000000))


@pytest.fixture(scope="module")
def suruc(tmp_path_factory):
    if not shutil.which("go"):
        pytest.skip("go がない")
    out = tmp_path_factory.mktemp("go") / f"suruc{EXE}"
    subprocess.run(["go", "build", "-o", str(out), "./cmd/suruc"], cwd=ROOT, check=True)
    return out


def _run(kind: str, source: str, d: pathlib.Path, request) -> subprocess.CompletedProcess:
    src = d / "prog.suru"
    src.write_text(source, encoding="utf-8")
    if kind == "インタプリタ":
        if WIN:
            pytest.skip("Windows のインタプリタは C の stat・readdir を呼べない")
        cmd = [sys.executable, str(ROOT / "suru.py"), "--インタプリタ", str(src)]
    else:
        if suru_compile.find_cc() is None:
            pytest.skip("clang がない")
        exe = d / f"prog{EXE}"
        if kind == "Python":
            subprocess.run([sys.executable, str(ROOT / "suru_compile.py"), str(src), "-o", str(exe)], check=True)
        else:
            subprocess.run([str(request.getfixturevalue("suruc")), str(src), "-o", str(exe)], check=True)
        cmd = [str(exe)]
    r = subprocess.run(cmd, cwd=d, capture_output=True, timeout=120)
    return subprocess.CompletedProcess(r.args, r.returncode, r.stdout.decode("utf-8", "replace").replace("\r\n", "\n"),
                                       r.stderr.decode("utf-8", "replace").replace("\r\n", "\n"))


KINDS = ["インタプリタ", "Python", "Go"]


@pytest.mark.parametrize("kind", KINDS)
def test_フォルダの一覧と大きさと更新時刻(tmp_path, kind, request):
    _prepare(tmp_path)
    r = _run(kind, PROGRAM, tmp_path, request)
    assert (r.returncode, r.stdout) == (0, WANT), r.stderr


@pytest.mark.parametrize("kind", KINDS)
def test_ないフォルダとファイルは実行時エラー(tmp_path, kind, request):
    r = _run(kind, MISSING_DIR, tmp_path, request)
    assert r.returncode != 0
    assert "フォルダ『ない』を開くのに失敗しました" in r.stderr
    r = _run(kind, MISSING_FILE, tmp_path, request)
    assert r.returncode != 0
    assert "ファイル『ない.txt』の情報を取るのに失敗しました" in r.stderr


@pytest.mark.parametrize("kind", ["Python", "Go"])
def test_Windows_向けでは_stat_と_readdir_を_rt_w_に付け替える(tmp_path, kind, request):
    src = tmp_path / "情報.suru"
    src.write_text(PROGRAM, encoding="utf-8")
    ll = tmp_path / "情報.ll"
    env = dict(os.environ, SURU_TARGET="x86_64-w64-mingw32")
    if kind == "Python":
        cmd = [sys.executable, str(ROOT / "suru_compile.py"), "--ll", str(src)]
    else:
        cmd = [str(request.getfixturevalue("suruc")), "--ll", str(src), "-o", str(ll)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    assert r.returncode == 0, r.stderr
    ir = ll.read_text(encoding="utf-8")
    for name in ("stat", "readdir", "opendir"):
        assert f"@rt_w_{name}(" in ir, name
        assert f"@{name}(" not in ir, name
