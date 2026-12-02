"""ブラウザの中のコンパイラ(cmd/suru-wasm、Go 版を GOOS=js の wasm にしたもの)の試験。
node と go があれば、wasm にしたコンパイラが手元の suruc と同じ IR を出すことと、エラーを返すことを確かめる。
README_jp.md の「ブラウザの中でコンパイルする」"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(shutil.which("node") is None or shutil.which("go") is None,
                                reason="node か go がありません")

RUN = r"""
import { readFileSync, writeFileSync } from "node:fs";
await import(process.argv[2]);
const go = new globalThis.Go();
const { instance } = await WebAssembly.instantiate(readFileSync(process.argv[3]), go.importObject);
go.run(instance);
const r = globalThis.suruCompile(readFileSync(process.argv[4], "utf8"), "p.suru");
writeFileSync(process.argv[5], JSON.stringify({ ir: r.ir ?? null, error: r.error ?? null, json: r.json ?? null }));
process.exit(0);
"""


@pytest.fixture(scope="module")
def suru_wasm(tmp_path_factory):
    d = tmp_path_factory.mktemp("suru-wasm")
    wasm = d / "suru.wasm"
    env = dict(os.environ, GOOS="js", GOARCH="wasm")
    subprocess.run(["go", "build", "-o", str(wasm), "./cmd/suru-wasm"], cwd=ROOT, env=env, check=True)
    goroot = subprocess.run(["go", "env", "GOROOT"], capture_output=True, text=True, check=True).stdout.strip()
    for sub in ("lib/wasm/wasm_exec.js", "misc/wasm/wasm_exec.js"):
        if os.path.exists(os.path.join(goroot, sub)):
            shutil.copy(os.path.join(goroot, sub), d / "wasm_exec.js")
            break
    (d / "run.mjs").write_text(RUN, encoding="utf-8")
    suruc = d / "suruc"
    subprocess.run(["go", "build", "-o", str(suruc), "./cmd/suruc"], cwd=ROOT, check=True)
    return d


def compile_in_wasm(d: Path, src: Path, tmp_path: Path) -> dict:
    import json

    out = tmp_path / "out.json"
    subprocess.run(["node", str(d / "run.mjs"), str(d / "wasm_exec.js"), str(d / "suru.wasm"), str(src), str(out)],
                   check=True)
    return json.loads(out.read_text(encoding="utf-8"))


def body(ir: str) -> list[str]:
    """ファイルの道が入る行を除いた IR"""
    return [l for l in ir.splitlines() if not l.startswith("; suru-src") and not l.startswith("source_filename")]


@pytest.mark.parametrize("name", ["basic", "result", "json", "time"])
def test_手元のsurucと同じIR(suru_wasm, tmp_path, name):
    src = ROOT / "examples" / f"{name}.suru"
    r = compile_in_wasm(suru_wasm, src, tmp_path)
    assert r["error"] is None
    ll = tmp_path / "n.ll"
    # 手元の suruc も wasm32 向けの「数」の幅にするため、--対象 browser と同じ IR ではなく、
    # 外部の関数の宣言の違いだけを除いて比べる
    subprocess.run([str(suru_wasm / "suruc"), "--ll", str(src), "-o", str(ll)], check=True, capture_output=True)
    native = ll.read_text(encoding="utf-8")
    if name == "time":
        assert "declare ptr @malloc(i32)" in r["ir"]
        assert "declare ptr @malloc(i64)" in native
    else:
        assert body(r["ir"]) == body(native)


def test_エラーを返す(suru_wasm, tmp_path):
    src = tmp_path / "bad.suru"
    src.write_text("x を 二倍する とは x * 2\n5 を 三倍する\n", encoding="utf-8")
    r = compile_in_wasm(suru_wasm, src, tmp_path)
    assert r["ir"] is None
    assert "「三倍する」は定義されていません" in r["error"]
    assert '"line":2' in r["json"]


def test_WASIに無いライブラリは断る(suru_wasm, tmp_path):
    src = tmp_path / "lib.suru"
    src.write_text("外部の「sqlite3」 を 読み込む\n"
                   "数 を 版取得する は 数 を 返す\nx を 版取得する とは 外部の「sqlite3_libversion_number」\n"
                   "0 を 版取得する\n", encoding="utf-8")
    r = compile_in_wasm(suru_wasm, src, tmp_path)
    assert r["ir"] is None, r
    assert "外部の「sqlite3」を読み込めません" in r["error"]
