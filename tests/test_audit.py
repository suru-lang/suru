"""lib/監査.suru のテスト: インタプリタとコンパイルしたバイナリで、書いたログを調べ、書き換えを見つけるか"""

import hashlib
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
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
