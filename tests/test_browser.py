"""ブラウザ向け(「ブラウザ」のライブラリ・【画面】・suruc --対象 browser)の試験

【画面】の展開と、部品を JSON にしたものはインタプリタで確かめる。wasi-sdk と node と go があれば、
例のそろばん(examples/ブラウザ/そろばん.suru)を .wasm にして、読み込み役(runtime/browser/suru-browser.js)の
load() で動かし、押下と時計で正しく変わるかを確かめる(なければ飛ばす)。
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SURU = [sys.executable, str(ROOT / "suru.py")]

COUNTER = """「ブラウザ」 を 読み込んで 使う
「標準」 を 読み込んで 使う

見本 とは 回数 と 名前 の 組 です
合図 とは 増加 か 減少 か 文 の 名前変更 です

合図 を 見本 で 見本更新する は 見本 を 返す
増加 を m で 見本更新する とは 回数 は （m の 回数 + 1） の m です
減少 を m で 見本更新する とは 回数 は （m の 回数 - 1） の m です
（文 の 名前変更） を m で 見本更新する とは 名前 は 文 の m です

見本 を 見本描画する は 頁部品 の リスト を 返す
m を 見本描画する とは 以下の【画面】です
  段.数え
    見出し 「回数: 」 + （m の 回数 を 文字列化する）
    ボタン.小 「−1」 → 減少
    ボタン.小 「+1」 → 増加   # 増やす
    入力欄 m の 名前 → （s を 受け取って s の 名前変更 を 返すこと）
      @placeholder 「お名前」
    文 「こんにちは、」 + （m の 名前） + 「さん」
以上です
"""


def run_suru(tmp_path, src, *args):
    p = tmp_path / "prog.suru"
    p.write_text(src, encoding="utf-8")
    return subprocess.run(SURU + [*args, str(p)], capture_output=True, text=True, cwd=tmp_path)


def test_画面の部品をJSONにする(tmp_path):
    r = run_suru(tmp_path, COUNTER + "（（3 と 「花」 の 見本） を 見本描画する） を 頁文字列化して 表示する\n")
    assert r.returncode == 0, r.stderr
    page = json.loads(r.stdout)
    assert page == [{
        "札": "div", "組": ["数え"], "属": {}, "出": {},
        "子": [
            {"札": "h1", "組": [], "属": {}, "出": {}, "子": ["回数: 3"]},
            {"札": "button", "組": ["小"], "属": {}, "出": {"click": 1}, "子": ["−1"]},
            {"札": "button", "組": ["小"], "属": {}, "出": {"click": 2}, "子": ["+1"]},
            {"札": "input", "組": [], "属": {"placeholder": "お名前", "value": "花"}, "出": {"input": 3}, "子": []},
            {"札": "p", "組": [], "属": {}, "出": {}, "子": ["こんにちは、花さん"]},
        ],
    }]


def test_画面の差込と読上と属性(tmp_path):
    src = """「ブラウザ」 を 読み込んで 使う
「標準」 を 読み込んで 使う

数 の リスト を 並び描画する は 頁部品 の リスト を 返す
xs を 並び描画する とは 以下の【画面】です
  一覧
    差込 xs を （x を 受け取って 「li」 を （（x を 文字列化して 文字部品にする） だけ） で 要素作成する を 返すこと） で 写像する
  差込 （「願いましては」 を 「1」 で 読上部品にする） だけ
  リンク 「する」
    @href 「https://suru-lang.github.io/」
以上です

（（1 と 2） を 並び描画する） を 頁文字列化して 表示する
"""
    r = run_suru(tmp_path, src)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [
        {"札": "ul", "組": [], "属": {}, "出": {}, "子": [
            {"札": "li", "組": [], "属": {}, "出": {}, "子": ["1"]},
            {"札": "li", "組": [], "属": {}, "出": {}, "子": ["2"]}]},
        {"読": "願いましては", "鍵": "1"},
        {"札": "a", "組": [], "属": {"href": "https://suru-lang.github.io/"}, "出": {}, "子": ["する"]},
    ]


@pytest.mark.parametrize("body, message", [
    ("  謎 「x」\n", "【画面】の1行目: 『謎』は【画面】の部品ではありません"),
    ("  @title 「x」\n", "【画面】の1行目: @ で始まる属性は、部品の行の下に字下げして書きます"),
    ("  差込\n", "【画面】の1行目: 差込 の後に、部品のリストの式を書きます"),
])
def test_画面の間違い(tmp_path, body, message):
    src = "「ブラウザ」 を 読み込んで 使う\n\nx とは 以下の【画面】です\n" + body + "以上です\n"
    r = run_suru(tmp_path, src, "--検査")
    assert r.returncode == 1
    assert message in r.stderr


def test_そろばんの例(tmp_path):
    r = subprocess.run(SURU + ["--試験", str(ROOT / "examples" / "ブラウザ" / "そろばん.suru")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "不合格 0" in r.stdout


def wasi_sdk():
    for d in [os.environ.get("WASI_SDK_PATH"), "/opt/wasi-sdk", os.path.expanduser("~/wasi-sdk")]:
        if d and (pathlib.Path(d) / "bin" / "clang").exists() and (pathlib.Path(d) / "share" / "wasi-sysroot").exists():
            return d
    return None


NODE_CHECK = r"""
import { load } from "SURU_BROWSER";
import { readFileSync } from "node:fs";
const app = await load(readFileSync(process.argv[2]), { seed: 12345 });
const find = (nodes, pred, out = []) => {
  for (const n of nodes) {
    if (typeof n !== "object") continue;
    if (pred(n)) out.push(n);
    if (n.子) find(n.子, pred, out);
  }
  return out;
};
const text = (n) => typeof n === "string" ? n : (n.子 || []).map(text).join("");
const button = (label) => find(app.view(), (n) => n.札 === "button" && text(n) === label)[0].出.click;
const report = {};
app.send(button("出題"));
const nums = find(app.view(), (n) => n.札 === "td").map((n) => Number(text(n)));
report.nums = nums;
const sum = nums.reduce((a, b) => a + b, 0);
// 盤に答えを置く(桁は左から。五珠は 0、一珠は 1 から 4)
const digits = String(sum).padStart(7, "0").split("").map(Number);
digits.forEach((d, c) => {
  const col = find(app.view(), (n) => n.組 && n.組.includes("桁"))[c];
  if (d >= 5) app.send(find([col], (n) => n.組 && n.組.includes("五"))[0].出.click);
  if (d % 5) {
    const col2 = find(app.view(), (n) => n.組 && n.組.includes("桁"))[c];
    app.send(find([col2], (n) => n.組 && n.組.includes("珠") && !n.組.includes("五"))[d % 5 - 1].出.click);
  }
});
app.send(button("盤の数を見る"));
report.board = text(find(app.view(), (n) => n.組.includes("盤の数"))[0]);
app.send(button("答え合わせ"));
report.result = text(find(app.view(), (n) => n.組.includes("結果"))[0]);
// 読み上げ算: 時計で 願いましては → 数 → では → 回答中
const select = find(app.view(), (n) => n.札 === "select")[0];
app.send(select.出.change, "読上");
app.send(button("出題"));
report.interval = app.interval();
const spoken = [];
for (let i = 0; i < 10 && app.interval() > 0; i++) {
  spoken.push(find(app.view(), (n) => "読" in n)[0].読);
  app.tick(Date.now());
}
report.spoken = spoken;
report.after = app.interval();
console.log(JSON.stringify(report));
"""


@pytest.mark.skipif(wasi_sdk() is None or shutil.which("node") is None or shutil.which("go") is None,
                    reason="wasi-sdk・node・go のどれかがありません")
def test_そろばんをWebAssemblyで動かす(tmp_path):
    exe = tmp_path / "suruc"
    subprocess.run(["go", "build", "-o", str(exe), "./cmd/suruc"], cwd=ROOT, check=True)
    src = tmp_path / "そろばん.suru"
    shutil.copy(ROOT / "examples" / "ブラウザ" / "そろばん.suru", src)
    env = dict(os.environ, WASI_SDK_PATH=wasi_sdk(), SURU_LIB=str(ROOT / "lib"), XDG_CACHE_HOME=str(tmp_path / "cache"))
    r = subprocess.run([str(exe), "--対象", "browser", str(src)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    for name in ["そろばん.wasm", "suru-browser.js", "そろばん.html"]:
        assert (tmp_path / name).exists(), name
    check = tmp_path / "check.mjs"
    check.write_text(NODE_CHECK.replace("SURU_BROWSER", (tmp_path / "suru-browser.js").as_uri()), encoding="utf-8")
    r = subprocess.run(["node", str(check), str(tmp_path / "そろばん.wasm")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert len(rep["nums"]) == 5 and all(10 <= x <= 99 for x in rep["nums"])
    assert rep["board"] == f"盤の数: {sum(rep['nums'])}"
    assert rep["result"].startswith("正解です")
    assert rep["interval"] == 2500
    assert rep["spoken"][0] == "願いましては" and rep["spoken"][-1] == "では"
    assert all(s.endswith("円なり") for s in rep["spoken"][1:-1]) and len(rep["spoken"]) == 7
    assert rep["after"] == 0


def test_ブラウザ向けは出す関数が要る(tmp_path):
    if shutil.which("go") is None:
        pytest.skip("go がありません")
    exe = tmp_path / "suruc"
    subprocess.run(["go", "build", "-o", str(exe), "./cmd/suruc"], cwd=ROOT, check=True)
    src = tmp_path / "a.suru"
    src.write_text("数 を 二倍する は 数\nx を 二倍する とは x * 2\n\n以下は外部に出す関数です\n  二倍する は 「nibai」\n以上です\n", encoding="utf-8")
    env = dict(os.environ, WASI_SDK_PATH=wasi_sdk() or str(tmp_path / "なし"))
    r = subprocess.run([str(exe), "--対象", "browser", str(src)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert r.returncode == 1
    assert "「app」として出します" in r.stderr
