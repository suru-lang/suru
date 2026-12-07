// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

import (
	"os"
	"runtime"
	"strings"
)

// Target は作るプログラムの対象(clang の --target に渡すもの)。環境変数 SURU_TARGET で、
// 手元と違う OS 向けに作れる(x86_64-w64-mingw32 など。試験に使う)。空なら手元と同じ
func Target() string { return strings.TrimSpace(os.Getenv("SURU_TARGET")) }

// TargetWindows は Windows 向けに作るか(手元が Windows か、SURU_TARGET が Windows のもの)
func TargetWindows() bool {
	t := Target()
	if t == "" {
		return runtime.GOOS == "windows"
	}
	return strings.Contains(t, "windows") || strings.Contains(t, "mingw")
}

// Wasm32 は wasm32(WebAssembly)向けに作るか(suruc --対象 browser と、ブラウザの中のコンパイラ cmd/suru-wasm が設定する)。
// wasm32 の C では long と size_t が 32 ビットなので、外部の関数の「数」を 32 ビットで渡し、受け取った値を 64 ビットに広げる
// (標準ライブラリの malloc・fread・fwrite・ftell・getcwd・read・write などの「数」は size_t か long)
var Wasm32 bool

// windowsNoLibs は Windows にはなく C の標準のライブラリに入っているものと、作るときに必ず入れる pthread
var windowsNoLibs = map[string]bool{"dl": true, "rt": true, "pthread": true}

// windowsWide は Windows 向けに作るとき、実行時ライブラリの rt_w_ の名前に付け替える外部の C の関数(#259)。
// Windows のこれらの関数は、道や命令の文字をシステムのコードページで読むので、日本語の名前のファイルを扱えない。
// 実行時ライブラリの rt_w_fopen などは UTF-8 を UTF-16 にして W の関数(_wfopen など)を呼ぶ(suru_lang/compile.py の WINDOWS_WIDE と同じ)
var windowsWide = map[string]bool{
	"fopen": true, "access": true, "unlink": true, "remove": true, "rename": true, "mkdir": true, "rmdir": true,
	"chdir": true, "opendir": true, "readdir": true, "closedir": true, "getcwd": true, "getenv": true,
	"system": true, "popen": true, "mkstemp": true, "stat": true,
}

// cSymbol は外部の関数を呼ぶときの C の名前(Windows 向けなら、道を扱うものは rt_w_ の名前)
func cSymbol(sym string) string {
	if windowsWide[sym] && TargetWindows() {
		return "rt_w_" + sym
	}
	return sym
}
