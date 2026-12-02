// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

import (
	"strings"
	"testing"
)

// wasm32 向けでは、外部の関数の「数」を 32 ビット(C の long・size_t の幅)で渡し、値を 64 ビットに広げる
func TestWasm32ExternWidth(t *testing.T) {
	src := "以下は外部の入出力動作です\n" +
		"  数 を 確保する は 「malloc」 で 番地 を 返します\n" +
		"  番地 を 位置取得する は 「ftell」 で 数 を 返します\n" +
		"以上です\n" +
		"p とは 16 を 確保する\n" +
		"p を 位置取得する\n"
	ir, err := CompileSource(src, t.TempDir(), "a.suru", false)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(ir, "declare ptr @malloc(i64)") || !strings.Contains(ir, "declare i64 @ftell(ptr)") {
		t.Fatal("手元向けでは「数」は i64 のままです")
	}
	Wasm32 = true
	defer func() { Wasm32 = false }()
	ir, err = CompileSource(src, t.TempDir(), "a.suru", false)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"declare ptr @malloc(i32)", "declare i32 @ftell(ptr)", "trunc i64", "sext i32"} {
		if !strings.Contains(ir, want) {
			t.Fatalf("wasm32 向けの IR に %q がありません", want)
		}
	}
}
