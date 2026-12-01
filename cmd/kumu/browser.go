// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package main

import (
	"errors"
	"fmt"
	"io"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"

	suru "github.com/suru-lang/suru"
	"github.com/suru-lang/suru/cmd/internal/browser"
	"github.com/suru-lang/suru/compiler"
)

// BrowserTarget は「kumu 新規 名前 --対象 browser」と 組.suru の「対象 とは 「browser」」の名前
const BrowserTarget = "browser"

// BrowserOutDir は ブラウザ向けに作ったものを置くフォルダ(出力/ の中)。そのまま静的なサイトとして置ける
const BrowserOutDir = "ブラウザ"

// PublicDir は頁の HTML・CSS・画像などを置くフォルダ。作るときに 出力/ブラウザ/ に写す
const PublicDir = "公開"

// browserPort は kumu 実行 で頁を見せる既定のポート
const browserPort = "8000"

// isBrowserTarget は対象がブラウザか(「browser」と「ブラウザ」)
func isBrowserTarget(target string) bool { return browser.IsTarget(target) }

// browserRun はブラウザ向けの 作る・実行(実行は作ってから 出力/ブラウザ/ を手元のサーバーで見せる)。
// 試験はこの計算機で動かすので、ここには来ない
func (k *kumu) browserRun(cmd string, p *Project, opt string, check bool, port string) int {
	if cmd == "書き込む" {
		return k.fail(errors.New("ブラウザ向けのプロジェクトは書き込めません。kumu 作る で 出力/ブラウザ/ を作り、そのフォルダをウェブサーバーに置きます"))
	}
	if len(p.CSources) > 0 || len(p.LinkFlags) > 0 {
		return k.fail(errors.New("ブラウザ向けのプロジェクトでは、Cソース・リンク引数は使えません"))
	}
	dir, err := k.buildBrowser(p, opt, check)
	if err != nil {
		return k.fail(err)
	}
	if cmd != "実行" {
		return 0
	}
	if port == "" {
		port = browserPort
	}
	return k.serve(dir, port)
}

// buildBrowser は入口のファイルを 出力/ブラウザ/名前.wasm にし、読み込み役 suru-browser.js と、
// 公開/ のファイル(なければ index.html の雛形)を同じフォルダに置く。IR・最適化・実行時ライブラリが前と同じなら clang を呼ばない
func (k *kumu) buildBrowser(p *Project, opt string, check bool) (string, error) {
	path := p.EntryPath()
	data, err := os.ReadFile(path)
	if err != nil {
		return "", fmt.Errorf("入口のファイル「%s」が読めません", p.Entry+compiler.SourceSuffix)
	}
	source := compiler.NormalizeNewlines(string(data))
	ir, serr := compiler.CompileLibrary(source, filepath.Dir(path), path, check)
	if serr != nil {
		return "", errors.New(compiler.FormatError(serr, source, true))
	}
	dir := filepath.Join(p.Root, OutDir, BrowserOutDir)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	wasm := filepath.Join(dir, p.Name+".wasm")
	digest := buildDigest(opt, ir, nil, "browser\x00"+string(suru.BrowserJS))
	stamp := filepath.Join(dir, "."+p.Name+".wasm.stamp")
	old, serr2 := os.ReadFile(stamp)
	if serr2 != nil || string(old) != digest || !allExist([]string{wasm, filepath.Join(dir, "suru-browser.js")}) {
		llPath := wasm + ".ll"
		if err := os.WriteFile(llPath, []byte(ir), 0o644); err != nil {
			return "", err
		}
		defer os.Remove(llPath)
		if _, err := browser.Build(llPath, wasm, "", opt); err != nil {
			return "", err
		}
		if err := os.WriteFile(stamp, []byte(digest), 0o644); err != nil {
			return "", err
		}
		fmt.Fprintf(k.stderr, "「%s」%s をブラウザ向けに組みました(%s)\n", p.Name, p.Version, k.rel(wasm))
	}
	if err := copyPublic(filepath.Join(p.Root, PublicDir), dir); err != nil {
		return "", err
	}
	index := filepath.Join(dir, "index.html")
	if _, err := os.Stat(index); os.IsNotExist(err) {
		if err := os.WriteFile(index, []byte(browser.Page(p.Name+".wasm", p.Name)), 0o644); err != nil {
			return "", err
		}
	}
	return dir, nil
}

// copyPublic は 公開/ のファイルを dst に写す(なければ何もしない)
func copyPublic(src, dst string) error {
	if _, err := os.Stat(src); os.IsNotExist(err) {
		return nil
	}
	return filepath.WalkDir(src, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, err := filepath.Rel(src, path)
		if err != nil {
			return err
		}
		to := filepath.Join(dst, rel)
		if d.IsDir() {
			return os.MkdirAll(to, 0o755)
		}
		in, err := os.Open(path)
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := os.Create(to)
		if err != nil {
			return err
		}
		if _, err := io.Copy(out, in); err != nil {
			out.Close()
			return err
		}
		return out.Close()
	})
}

// serve は dir を http://localhost:port/ で見せる(止めるまで続ける)
func (k *kumu) serve(dir, port string) int {
	ln, err := net.Listen("tcp", "127.0.0.1:"+port)
	if err != nil {
		return k.fail(fmt.Errorf("ポート %s で待てません(--ポート で別の番号を選べます): %v", port, err))
	}
	fmt.Fprintf(k.stderr, "http://localhost:%s/ を開きます(止めるには Ctrl+C)\n", port)
	if err := http.Serve(ln, browserHandler(dir)); err != nil {
		return k.fail(err)
	}
	return 0
}

// browserHandler は dir のファイルを返す。.wasm は application/wasm で返し、作り直したものがすぐ見えるようにキャッシュさせない
func browserHandler(dir string) http.Handler {
	_ = mime.AddExtensionType(".wasm", "application/wasm")
	_ = mime.AddExtensionType(".js", "text/javascript; charset=utf-8")
	files := http.FileServer(http.Dir(dir))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		files.ServeHTTP(w, r)
	})
}

// browserFiles はブラウザ向けのプロジェクトの雛形(数えるだけのアプリ。試験は入口を「名前/本体」で読み込んで確かめる)
func browserFiles(name string, fresh bool) []struct{ name, body string } {
	r := strings.NewReplacer("@名前@", name)
	files := []struct{ name, body string }{
		{ConfigName, "名前 とは 「" + name + "」\n版 とは 「0.1.0」\n入口 とは 「本体」\n対象 とは 「" + BrowserTarget + "」\n"},
		{".gitignore", gitignoreTemplate},
		{"本体" + compiler.SourceSuffix, browserEntryTemplate},
		{filepath.Join(PublicDir, "index.html"), r.Replace(browserIndexTemplate)},
		{filepath.Join(PublicDir, "見た目.css"), browserCSSTemplate},
	}
	if fresh {
		files = append(files, struct{ name, body string }{filepath.Join(TestDir, "例"+compiler.SourceSuffix), r.Replace(browserTestTemplate)})
	}
	return files
}

// browserEntryTemplate はブラウザ向けの雛形の入口(モデル・更新・描画の3つでアプリを作り、「app」として出す)
const browserEntryTemplate = `# ブラウザで動く画面です。kumu 実行 で作って、http://localhost:8000/ を開きます
# 画面は「モデル」(今の様子)・「更新」(知らせでモデルを変える)・「描画」(モデルから画面を作る)の3つで書きます
「ブラウザ」 を 読み込んで 使う

# モデル: 数えた回数
# 知らせ: ボタンを押したときにアプリへ届くもの
合図 とは 増加 か 減少 か 零化 です

合図 を 数 で 回数更新する は 数 を 返す
増加 を n で 回数更新する とは n + 1 です
減少 を n で 回数更新する とは n - 1 です
零化 を n で 回数更新する とは 0 です

例えば 増加 を 1 で 回数更新する は 2 です

数 を 回数描画する は 頁部品 の リスト を 返す
n を 回数描画する とは 以下の【画面】です
  見出し 「数えます」
  文.回数 「回数: 」 + （n を 文字列化する）
  段.操作
    ボタン 「−1」 → 減少
    ボタン 「+1」 → 増加
    ボタン 「0 にする」 → 零化
      @disabled もし n = 0 ならば 「真」 そうでなければ 「偽」
以上です

アプリ作成する は 頁アプリ を 返す
アプリ作成する とは 0 から 回数更新すること へ 回数描画すること より 頁アプリ作成する です

以下は外部に出す関数です
  アプリ作成する は 「app」
以上です
`

// browserIndexTemplate は 公開/index.html の雛形(作った .wasm を読み込み役で動かす)
const browserIndexTemplate = `<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@名前@</title>
<link rel="stylesheet" href="見た目.css">
</head>
<body>
<div id="suru-app"></div>
<script type="module">
import { start } from "./suru-browser.js";
start("@名前@.wasm", document.getElementById("suru-app"));
</script>
</body>
</html>
`

const browserCSSTemplate = `body { font-family: system-ui, sans-serif; max-width: 40em; margin: 2em auto; padding: 0 16px; }
.回数 { font-size: 2rem; }
.操作 { display: flex; gap: 8px; }
button { font: inherit; padding: 6px 14px; }
`

// browserTestTemplate はブラウザ向けの雛形の試験(更新と描画は、ブラウザなしでこの計算機で確かめる)
const browserTestTemplate = `「試験」 を 読み込んで 使う
「ブラウザ」 を 読み込んで 使う
「標準」 を 読み込んで 使う
「@名前@/本体」 を 読み込んで 使う

更新試験する は 真偽 の 動作
更新試験する とは 以下の手順です
  （増加 を 41 で 回数更新する） を 42 に 一致確認する
  （零化 を 42 で 回数更新する） を 0 に 一致確認する
  以上です

描画試験する は 真偽 の 動作
描画試験する とは 以下の手順です
  頁 とは （3 を 回数描画する） を 頁文字列化する
  （頁 が 「回数: 3」 を 含有である） を 確認する
  以上です
`
