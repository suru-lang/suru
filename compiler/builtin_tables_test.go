// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 組み込み関数の一覧が合っているかの試験(#298 段階3)。
// Go 版は、型の検査(check_builtins.go)と読み込みの検査(loadcheck.go)に組み込みの一覧を持っている。
// 名前と助詞(と、省けるか)が実行時(runtime/suru_rt.c)の表と同じかを確かめる。
// Python 版は tests/parity/test_builtin_tables.py が同じ表と比べる。

import (
	"fmt"
	"os"
	"regexp"
	"sort"
	"strings"
	"testing"
)

var cParticles = map[string]string{"WO": "を", "NI": "に", "DE": "で", "KARA": "から", "HE": "へ", "YORI": "より", "GA": "が"}

// traitCalls は性質(型クラス)の関数。型の検査は組み込みとして調べるが、実行時の表にはない
var traitCalls = map[string]bool{"文字列化する": true, "結果にする": true, "写像する": true, "連鎖する": true}

// cBuiltinTables は runtime/suru_rt.c の BUILTINS と STD_PRIMITIVES(名前 → 「助詞:必須か」を並べた文字列)
func cBuiltinTables(t *testing.T) map[string]map[string]string {
	data, err := os.ReadFile("../runtime/suru_rt.c")
	if err != nil {
		t.Fatal(err)
	}
	src := string(data)
	parts := map[string][]string{}
	for _, m := range regexp.MustCompile(`\b(P\d_[A-Z_]+)\[\] = \{([^}]*)\}`).FindAllStringSubmatch(src, -1) {
		for _, x := range strings.Split(m[2], ",") {
			parts[m[1]] = append(parts[m[1]], cParticles[strings.TrimPrefix(strings.TrimSpace(x), "P_")])
		}
	}
	reqs := map[string][]bool{}
	for _, m := range regexp.MustCompile(`\b(R_[A-Z0-9_]+)\[\] = \{([^}]*)\}`).FindAllStringSubmatch(src, -1) {
		for _, x := range strings.Split(m[2], ",") {
			reqs[m[1]] = append(reqs[m[1]], strings.TrimSpace(x) == "1")
		}
	}
	row := regexp.MustCompile(`\{"([^"]+)", (\d+), (\w+), (\w+), \w+\}`)
	out := map[string]map[string]string{}
	for _, table := range []string{"BUILTINS", "STD_PRIMITIVES"} {
		head := "static const BuiltinDef " + table + "[] = {"
		body := src[strings.Index(src, head):]
		body = body[:strings.Index(body, "\n};")]
		rows := map[string]string{}
		for _, m := range row.FindAllStringSubmatch(body, -1) {
			var ps []partReq
			for k, p := range parts[m[3]] {
				ps = append(ps, partReq{p, m[4] == "NULL" || reqs[m[4]][k]})
			}
			if fmt.Sprint(len(ps)) != m[2] {
				t.Fatalf("%s: 助詞の数が %s ではありません", m[1], m[2])
			}
			rows[m[1]] = partsKey(ps)
		}
		out[table] = rows
	}
	return out
}

func partsKey(ps []partReq) string {
	var keys []string
	for _, p := range ps {
		keys = append(keys, fmt.Sprintf("%s:%v", p.part, p.required))
	}
	sort.Strings(keys)
	return strings.Join(keys, " ")
}

func compareTables(t *testing.T, what string, got, want map[string]string) {
	t.Helper()
	for name, w := range want {
		g, ok := got[name]
		switch {
		case !ok:
			t.Errorf("%s: 「%s」がありません", what, name)
		case w != "" && g != w:
			t.Errorf("%s: 「%s」の助詞が %q(実行時は %q)", what, name, g, w)
		}
	}
	for name := range got {
		if _, ok := want[name]; !ok {
			t.Errorf("%s: 「%s」は実行時の表にありません", what, name)
		}
	}
}

func TestBuiltinTypesMatchRuntime(t *testing.T) {
	c := cBuiltinTables(t)
	calls := map[string]string{}
	for name, ps := range builtinParts {
		if !traitCalls[name] {
			calls[name] = partsKey(ps)
		}
	}
	compareTables(t, "型の検査の組み込み", calls, c["BUILTINS"])
	prims := map[string]string{}
	for name, ps := range primParts {
		prims[name] = partsKey(ps)
	}
	compareTables(t, "型の検査の標準ライブラリの組み込み", prims, c["STD_PRIMITIVES"])
	for name := range traitCalls {
		if _, ok := builtinParts[name]; !ok {
			t.Errorf("性質の関数「%s」が型の検査にありません", name)
		}
	}
}

func TestLoadCheckNamesMatchRuntime(t *testing.T) {
	c := cBuiltinTables(t)
	names := func(rows map[string]string) map[string]string {
		out := map[string]string{}
		for name := range rows {
			out[name] = ""
		}
		return out
	}
	calls := map[string]string{}
	for _, name := range builtinNames {
		calls[name] = ""
	}
	compareTables(t, "読み込みの検査の組み込み", calls, names(c["BUILTINS"]))
	prims := map[string]string{}
	for _, list := range [][]builtinInfo{stdPrimitives, netPrimitives, threadPrimitives, preludePrimitives} {
		for _, b := range list {
			prims[b.Name] = ""
		}
	}
	compareTables(t, "読み込みの検査の標準ライブラリの組み込み", prims, names(c["STD_PRIMITIVES"]))
}
