// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

// Package browser は、する のプログラムをブラウザで動く WebAssembly(.wasm)にする(suruc --対象 browser)。
// プログラムは共有ライブラリと同じ形(main なし、出す関数を呼ぶ)で作り、頁の読み込み役 suru-browser.js が
// 「app」として出した 頁アプリ(lib/ブラウザ.suru)を呼ぶ。道具は wasi-sdk(clang と WASI の C ライブラリ)。
package browser

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	suru "github.com/suru-lang/suru"
	"github.com/suru-lang/suru/cmd/internal/native"
	"github.com/suru-lang/suru/compiler"
)

// Names は --対象 に書ける名前
var Names = []string{"browser", "ブラウザ"}

// IsTarget は --対象 の名前がブラウザ向けか
func IsTarget(name string) bool {
	for _, n := range Names {
		if name == n {
			return true
		}
	}
	return false
}

// AppSymbol は頁アプリを出す C の名前(読み込み役はこの名前の関数を呼ぶ)
const AppSymbol = "app"

const triple = "wasm32-wasip1"

// 実行時ライブラリを WebAssembly 向けに作る引数。スレッド・シグナルは WASI の空の代わりを使い、
// 「試行する」の setjmp・longjmp は WebAssembly の例外で作る(どのブラウザも対応している)
var runtimeFlags = []string{"-DSURU_LIB", "-D_WASI_EMULATED_SIGNAL", "-D_WASI_EMULATED_PTHREAD", "-mllvm", "-wasm-enable-sjlj"}

// 読み込み役が使う、実行時ライブラリの補助の関数
var helperSymbols = []string{
	"rt_lib_init", "rt_lib_last_error", "rt_lib_free", "rt_lib_release", "rt_lib_type", "rt_lib_show",
	"rt_lib_len", "rt_lib_get", "rt_lib_field", "rt_lib_to_int", "rt_lib_to_double", "rt_lib_to_bool",
	"rt_lib_to_string", "rt_lib_from_int", "rt_lib_from_double", "rt_lib_from_bool", "rt_lib_from_string",
	"rt_lib_list", "rt_lib_call", "malloc", "free",
}

// SDK は wasi-sdk の場所
type SDK struct{ Dir string }

// Clang は wasi-sdk の clang の道
func (s SDK) Clang() string { return filepath.Join(s.Dir, "bin", "clang") }

// FindSDK は wasi-sdk を探す($WASI_SDK_PATH、/opt/wasi-sdk、~/wasi-sdk、Homebrew)
func FindSDK() (SDK, error) {
	var dirs []string
	if d := os.Getenv("WASI_SDK_PATH"); d != "" {
		dirs = append(dirs, d)
	}
	dirs = append(dirs, "/opt/wasi-sdk")
	if home, err := os.UserHomeDir(); err == nil {
		dirs = append(dirs, filepath.Join(home, "wasi-sdk"))
	}
	dirs = append(dirs, "/opt/homebrew/opt/wasi-sdk/share/wasi-sdk", "/usr/local/opt/wasi-sdk/share/wasi-sdk")
	for _, d := range dirs {
		if _, err := os.Stat(filepath.Join(d, "bin", "clang")); err == nil {
			if _, err := os.Stat(filepath.Join(d, "share", "wasi-sysroot")); err == nil {
				return SDK{Dir: d}, nil
			}
		}
	}
	return SDK{}, fmt.Errorf("ブラウザ向けに作るには wasi-sdk(https://github.com/WebAssembly/wasi-sdk)が要ります。" +
		"リリースの wasi-sdk-25.0 などを展開して、そのフォルダを環境変数 WASI_SDK_PATH に書いてください" +
		"(/opt/wasi-sdk と ~/wasi-sdk にあれば、書かなくても見つけます)")
}

// CheckApp は IR が頁アプリを「app」として出しているかを確かめる
func CheckApp(ir string) error {
	for _, e := range compiler.Exports(ir) {
		if e.Symbol == AppSymbol {
			return nil
		}
	}
	return fmt.Errorf("ブラウザ向けのプログラムは、頁アプリを作る関数を「%s」として出します:\n"+
		"  以下は外部に出す関数です\n    アプリ作成する は 「%s」\n  以上です\n"+
		"(「ブラウザ」の 頁アプリ作成する で作ります。README_jp.md の「ブラウザで動かす」)", AppSymbol, AppSymbol)
}

func runtimeObject(sdk SDK) (string, error) {
	sum := sha256.Sum256(append(append([]byte{}, suru.Runtime...), []byte(sdk.Dir+"\x00"+strings.Join(runtimeFlags, " "))...))
	digest := hex.EncodeToString(sum[:])[:16]
	dir := native.CacheDir()
	obj := filepath.Join(dir, "suru_rt_wasm-"+digest+".o")
	if _, err := os.Stat(obj); err == nil {
		return obj, nil
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	src := filepath.Join(dir, "suru_rt_wasm-"+digest+".c")
	if err := os.WriteFile(src, suru.Runtime, 0o644); err != nil {
		return "", err
	}
	tmp := fmt.Sprintf("%s.%d.tmp", obj, os.Getpid())
	args := append(append([]string{"--target=" + triple}, runtimeFlags...), "-O2", "-w", "-c", "-x", "c", src, "-o", tmp)
	if out, err := exec.Command(sdk.Clang(), args...).CombinedOutput(); err != nil {
		return "", fmt.Errorf("実行時ライブラリを WebAssembly 向けにコンパイルできませんでした:\n%s", out)
	}
	return obj, os.Rename(tmp, obj)
}

// linkFlags は IR の外部のライブラリのうち、WebAssembly でリンクするもの(c は WASI の C ライブラリに入っている)
func linkFlags(ir string) ([]string, error) {
	var flags []string
	for _, line := range strings.Split(ir, "\n") {
		if !strings.HasPrefix(line, ";") {
			break
		}
		if !strings.HasPrefix(line, compiler.LinkMark) {
			continue
		}
		lib := strings.TrimPrefix(line, compiler.LinkMark)
		switch lib {
		case "c", "m", "pthread", "dl", "rt":
		default:
			return nil, fmt.Errorf("ブラウザ向けのプログラムでは、外部の「%s」を読み込めません(使えるのは C の標準のライブラリ「c」「m」だけです)", lib)
		}
	}
	return flags, nil
}

// Build は llPath の IR を out(.wasm)にし、同じフォルダに読み込み役 suru-browser.js を書く。
// html が空でなく、そのファイルがまだなければ、頁の雛形も書く。作ったファイルの道を返す
func Build(llPath, out, html, opt string) ([]string, error) {
	irb, err := os.ReadFile(llPath)
	if err != nil {
		return nil, err
	}
	ir := string(irb)
	if err := CheckApp(ir); err != nil {
		return nil, err
	}
	extra, err := linkFlags(ir)
	if err != nil {
		return nil, err
	}
	sdk, err := FindSDK()
	if err != nil {
		return nil, err
	}
	rt, err := runtimeObject(sdk)
	if err != nil {
		return nil, err
	}
	if !strings.HasSuffix(out, ".wasm") {
		out += ".wasm"
	}
	args := []string{"--target=" + triple, opt, "-w", "-mexec-model=reactor", llPath, rt, "-o", out}
	for _, s := range append(compiler.ExportSymbols(ir), helperSymbols...) {
		args = append(args, "-Wl,--export="+s)
	}
	args = append(args, extra...)
	args = append(args, "-lwasi-emulated-signal", "-lwasi-emulated-pthread", "-lsetjmp", "-Wl,-z,stack-size=16777216", "-Wl,--strip-debug")
	if b, err := exec.Command(sdk.Clang(), args...).CombinedOutput(); err != nil {
		return nil, fmt.Errorf("WebAssembly にできませんでした:\n%s", b)
	}
	made := []string{out}
	js := filepath.Join(filepath.Dir(out), "suru-browser.js")
	if err := os.WriteFile(js, suru.BrowserJS, 0o644); err != nil {
		return nil, err
	}
	made = append(made, js)
	if html != "" {
		if _, err := os.Stat(html); os.IsNotExist(err) {
			if err := os.WriteFile(html, []byte(Page(filepath.Base(out), strings.TrimSuffix(filepath.Base(out), ".wasm"))), 0o644); err != nil {
				return nil, err
			}
			made = append(made, html)
		}
	}
	return made, nil
}

// Page は .wasm を動かす頁の雛形
func Page(wasm, title string) string {
	return `<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>` + title + `</title>
</head>
<body>
<div id="suru-app"></div>
<script type="module">
import { start } from "./suru-browser.js";
start(` + "`" + wasm + "`" + `, document.getElementById("suru-app"));
</script>
</body>
</html>
`
}
