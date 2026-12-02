// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

//go:build js && wasm

// suru-wasm は、ブラウザの中で する のプログラムを LLVM IR にする(Go 版コンパイラを WebAssembly にしたもの)。
// 頁の JavaScript から suruCompile(ソース, 名前) を呼ぶと {ir} か {error, json} を返す。
// IR は頁の中の clang(WebAssembly 版)で実行時ライブラリといっしょに .wasm(WASI の実行ファイル)にする。
// 作り方: GOOS=js GOARCH=wasm go build -o suru.wasm ./cmd/suru-wasm
package main

import (
	"io/fs"
	"strings"
	"syscall/js"

	suru "github.com/suru-lang/suru"
	"github.com/suru-lang/suru/compiler"
)

func compile(this js.Value, args []js.Value) (result any) {
	source := args[0].String()
	name := "プログラム.suru"
	if len(args) > 1 && args[1].Type() == js.TypeString {
		name = args[1].String()
	}
	defer func() {
		if r := recover(); r != nil {
			result = map[string]any{"error": "コンパイラの中で問題が起きました: " + strings.TrimSpace(toString(r))}
		}
	}()
	ir, serr := compiler.CompileSource(source, "/", "/"+name, true)
	if serr != nil {
		return map[string]any{"error": serr.Error(), "json": compiler.ErrorJSON(serr, "コンパイル", name)}
	}
	for _, line := range strings.Split(ir, "\n") {
		if !strings.HasPrefix(line, ";") {
			break
		}
		if lib, ok := strings.CutPrefix(line, compiler.LinkMark); ok {
			switch lib {
			case "c", "m", "pthread", "dl", "rt":
			default:
				return map[string]any{"error": "ブラウザの中では、外部の「" + lib + "」を読み込めません(使えるのは C の標準のライブラリ「c」「m」だけです)"}
			}
		}
	}
	return map[string]any{"ir": ir, "cshim": compiler.CShimSource(ir)}
}

func toString(r any) string {
	if e, ok := r.(error); ok {
		return e.Error()
	}
	if s, ok := r.(string); ok {
		return s
	}
	return "不明"
}

func main() {
	sub, err := fs.Sub(suru.Lib, "lib")
	if err != nil {
		panic(err)
	}
	compiler.LibFS = sub
	compiler.Wasm32 = true
	js.Global().Set("suruCompile", js.FuncOf(compile))
	js.Global().Set("suruRuntimeSource", string(suru.Runtime))
	select {}
}
