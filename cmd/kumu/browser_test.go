// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package main

import (
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/suru-lang/suru/cmd/internal/browser"
	"github.com/suru-lang/suru/cmd/internal/native"
)

func TestBrowserProject(t *testing.T) {
	if native.FindCC() == "" {
		t.Skip("【画面】を展開できない")
	}
	native.InstallExpander()
	t.Setenv("XDG_CACHE_HOME", t.TempDir())
	dir := t.TempDir()
	k, _, errb := newKumu(dir)
	if rc := k.run([]string{"新規", "計数", "--対象", "browser"}); rc != 0 {
		t.Fatalf("新規 --対象 browser が失敗: %s", errb)
	}
	if !strings.Contains(errb.String(), "http://localhost:8000/") {
		t.Errorf("案内が違う: %s", errb)
	}
	root := filepath.Join(dir, "計数")
	for _, f := range []string{"組.suru", "本体.suru", "公開/index.html", "公開/見た目.css", "試験/例.suru", ".gitignore"} {
		if _, err := os.Stat(filepath.Join(root, f)); err != nil {
			t.Errorf("雛形に %s がない", f)
		}
	}
	p, err := FindProject(root)
	if err != nil || p.Target != BrowserTarget || p.Entry != "本体" {
		t.Fatalf("組.suru が違う: %+v %v", p, err)
	}
	// 「ブラウザ」とも書ける
	if p, err := ParseConfig("名前 とは 「a」\n対象 とは 「ブラウザ」\n", root); err != nil || p.Target != BrowserTarget {
		t.Errorf("対象 「ブラウザ」: %+v %v", p, err)
	}
	// 試験はこの計算機で動かす(wasi-sdk は要らない)
	k, out, errb := newKumu(root)
	if rc := k.run([]string{"試験"}); rc != 0 || !strings.Contains(out.String(), "不合格 0") {
		t.Fatalf("試験: rc=%d %s %s", rc, out, errb)
	}
	// 書き込めない
	k, _, errb = newKumu(root)
	if rc := k.run([]string{"書き込む"}); rc != 1 || !strings.Contains(errb.String(), "書き込めません") {
		t.Errorf("書き込む が止まらない: rc=%d %s", rc, errb)
	}
	if _, err := browser.FindSDK(); err != nil {
		t.Skip("wasi-sdk がない")
	}
	k, _, errb = newKumu(root)
	if rc := k.run([]string{"作る", "-O0"}); rc != 0 {
		t.Fatalf("作る: %s", errb)
	}
	web := filepath.Join(root, "出力", "ブラウザ")
	for _, f := range []string{"計数.wasm", "suru-browser.js", "index.html", "見た目.css"} {
		if _, err := os.Stat(filepath.Join(web, f)); err != nil {
			t.Errorf("出力/ブラウザ/ に %s がない", f)
		}
	}
	// 変わっていなければ作り直さない
	errb.Reset()
	if rc := k.run([]string{"作る", "-O0"}); rc != 0 || errb.Len() != 0 {
		t.Errorf("作る(2回目): rc=%d %s", rc, errb)
	}
	// 手元のサーバーは .wasm を application/wasm で返す
	srv := httptest.NewServer(browserHandler(web))
	defer srv.Close()
	res, err := srv.Client().Get(srv.URL + "/" + "%E8%A8%88%E6%95%B0.wasm")
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 200 || res.Header.Get("Content-Type") != "application/wasm" {
		t.Errorf("wasm の返し方が違う: %d %s", res.StatusCode, res.Header.Get("Content-Type"))
	}
}
