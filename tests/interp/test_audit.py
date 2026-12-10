"""lib/監査.suru のテスト: インタプリタとコンパイルしたバイナリで、書いたログを調べ、書き換えを見つけるか"""

import hashlib
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import suru_compile  # noqa: E402

WRITE = """「監査」 を 読み込んで 使う
試す とは 以下の手順です
  道 とは 「{log}」
  a とは 「入金 1000円」 を 道 へ 監査記録した 結果
  b とは 「出金	500円\\\\」 + （10 を 文字にする） + 「2行目」 を 道 へ 監査記録した 結果
  c とは 「振替」 を 道 へ 監査記録した 結果
  （道 を 監査ファイル検証した 結果） を 表示する
  r とは 道 を 監査読込した 結果
  もし r が
    xs の 成功 ならば （（xs から 2 を 番目取得する） の 本文） を 表示する
    e の 失敗 ならば e を 表示する
  以上です
試す
"""

CHECK = """「監査」 を 読み込んで 使う
試す とは 以下の手順です
  （「{changed}」 を 監査ファイル検証した 結果） を 表示する
  （「{removed}」 を 監査ファイル検証した 結果） を 表示する
  （「追加」 を 「{last}」 へ 監査記録した 結果） を 表示する
  （「{empty}」 を 監査末尾ハッシュ取得した 結果） を 表示する
  以上です
試す
"""

WRITE_OUT = "（値 は 3 の 成功）\n出金\t500円\\\\\n2行目\n"

CHECK_OUT = """（理由 は 「1番目の記録のハッシュが合いません(この記録が変えられました)」 の 失敗）
（理由 は 「2番目の記録の番号が違います」 の 失敗）
（理由 は 「3番目の記録のハッシュが合いません(この記録が変えられました)」 の 失敗）
（値 は 「0000000000000000000000000000000000000000000000000000000000000000」 の 成功）
"""


def run(source: str, d: pathlib.Path, compiled: bool):
    src = d / "prog.suru"
    src.write_text(source, encoding="utf-8")
    if not compiled:
        return subprocess.run([sys.executable, str(ROOT / "suru.py"), str(src)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    exe = d / ("prog.exe" if os.name == "nt" else "prog")
    subprocess.run([sys.executable, str(ROOT / "suru_compile.py"), str(src), "-o", str(exe)], check=True)
    return subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", timeout=120)


@pytest.mark.slow
def test_監査(tmp_path):
    modes = [False] + ([True] if suru_compile.find_cc() is not None else [])
    for compiled in modes:
        d = tmp_path / ("compiled" if compiled else "interp")
        d.mkdir()
        log = d / "log.txt"
        r = run(WRITE.format(log=log.as_posix()), d, compiled)
        assert r.returncode == 0, r.stderr
        assert r.stdout == WRITE_OUT
        lines = log.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 3
        # 各行のハッシュは、最後のタブの前の SHA-256
        for line in lines:
            body, h = line.rsplit("\t", 1)
            assert hashlib.sha256(body.encode("utf-8")).hexdigest() == h
        assert lines[1].split("\t")[2] == lines[0].split("\t")[4]
        assert "\\t500円\\\\\\\\\\n2行目" in lines[1]
        changed = d / "changed.txt"
        last = d / "last.txt"
        last.write_text("\n".join(lines[:2] + [lines[2].replace("振替", "振込")]) + "\n", encoding="utf-8")
        changed.write_text("\n".join([lines[0].replace("1000", "9000")] + lines[1:]) + "\n", encoding="utf-8")
        removed = d / "removed.txt"
        removed.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
        r = run(CHECK.format(changed=changed.as_posix(), last=last.as_posix(), removed=removed.as_posix(), empty=(d / "none.txt").as_posix()), d, compiled)
        assert r.returncode == 0, r.stderr
        assert r.stdout == CHECK_OUT
        assert len(last.read_text(encoding="utf-8").splitlines()) == 3


KEYED = """「監査」 を 読み込んで 使う
試す とは 以下の手順です
  道 とは 「{log}」
  a とは 「入金」 を 道 へ 「秘密の鍵」 で 鍵付監査記録した 結果
  b とは 「出金」 を 道 へ 「秘密の鍵」 で 鍵付監査記録した 結果
  （道 を 「秘密の鍵」 で 鍵付監査ファイル検証した 結果） を 表示する
  （道 を 「違う鍵」 で 鍵付監査ファイル検証した 結果） を 表示する
  （道 を 監査ファイル検証した 結果） を 表示する
  （「追記」 を 道 へ 「違う鍵」 で 鍵付監査記録した 結果） を 表示する
  以上です
試す
"""

KEYED_OUT = """（値 は 2 の 成功）
（理由 は 「1番目の記録のハッシュが合いません(この記録が変えられました)」 の 失敗）
（理由 は 「1番目の記録のハッシュが合いません(この記録が変えられました)」 の 失敗）
（理由 は 「2番目の記録のハッシュが合いません(この記録が変えられました)」 の 失敗）
"""

DAILY = """「監査」 を 読み込んで 使う
試す とは 以下の手順です
  フォルダ とは 「{folder}」
  前日 とは 「古い記録」 を （フォルダ + 「/2020-01-01.log」） へ 「鍵」 で 鍵付監査記録した 結果
  a とは 「今日の1つ目」 を フォルダ へ 「鍵」 で 日別監査記録した 結果
  b とは 「今日の2つ目」 を フォルダ へ 「鍵」 で 日別監査記録した 結果
  （フォルダ を 「鍵」 で 日別監査検証した 結果） を 表示する
  以上です
試す
"""

DAILY_CHECK = """「監査」 を 読み込んで 使う
試す とは 以下の手順です
  （「{folder}」 を 「鍵」 で 日別監査検証した 結果） を 表示する
  以上です
試す
"""


def hmac_hex(key: str, body: str) -> str:
    import hmac
    return hmac.new(key.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()


def test_鍵付監査(tmp_path):
    modes = [False] + ([True] if suru_compile.find_cc() is not None else [])
    for compiled in modes:
        d = tmp_path / ("compiled" if compiled else "interp")
        d.mkdir()
        log = d / "log.txt"
        r = run(KEYED.format(log=log.as_posix()), d, compiled)
        assert r.returncode == 0, r.stderr
        assert r.stdout == KEYED_OUT
        lines = log.read_text(encoding="utf-8").splitlines()
        # 違う鍵では足さない。各行のハッシュは、最後のタブの前の HMAC-SHA256
        assert len(lines) == 2
        for line in lines:
            body, h = line.rsplit("\t", 1)
            assert hmac_hex("秘密の鍵", body) == h


@pytest.mark.slow
def test_日別監査(tmp_path):
    modes = [False] + ([True] if suru_compile.find_cc() is not None else [])
    for compiled in modes:
        d = tmp_path / ("compiled" if compiled else "interp")
        d.mkdir()
        folder = d / "監査"
        folder.mkdir()
        r = run(DAILY.format(folder=folder.as_posix()), d, compiled)
        assert r.returncode == 0, r.stderr
        assert r.stdout == "（値 は 3 の 成功）\n"
        names = sorted(p.name for p in folder.iterdir())
        assert len(names) == 2 and names[0] == "2020-01-01.log"
        old = (folder / names[0]).read_text(encoding="utf-8").splitlines()
        today = (folder / names[1]).read_text(encoding="utf-8").splitlines()
        assert len(today) == 2
        # 今日の最初の記録の「前」は、前の日の最後のハッシュ。番号は 1 から
        assert today[0].split("\t")[2] == old[-1].rsplit("\t", 1)[1]
        assert today[0].split("\t")[0] == "1"
        # 前の日のファイルを書き換えると、そのファイルの名前つきで見つかる
        (folder / names[0]).write_text(old[0].replace("古い", "新しい") + "\n", encoding="utf-8")
        r = run(DAILY_CHECK.format(folder=folder.as_posix()), d, compiled)
        assert r.returncode == 0, r.stderr
        assert r.stdout == "（理由 は 「2020-01-01.log: 1番目の記録のハッシュが合いません(この記録が変えられました)」 の 失敗）\n"
