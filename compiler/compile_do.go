// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics
//
// 追加の許可(GPL 第7条): このコンパイラが出力する LLVM IR・オブジェクト・実行ファイルは、
// 出力の中にこのコンパイラ由来の部分が含まれていても、GPL の対象にはなりません。
// 出力は、元にした する のプログラムの作者が好きなライセンスで配れます。

package compiler

// 手順(した 結果)を LLVM IR にする。Python 版の相手は suru_lang/compile.py。

import (
	"fmt"
	"strings"
)

// --- 手順 ---

func runKey(r *Run) string { return fmt.Sprintf("\x00した結果%p", r) }

// collectRuns は文の中の「した 結果」を、先に行うものから順に集める
func collectRuns(node Node, out []*Run) []*Run {
	switch n := node.(type) {
	case nil:
		return out
	case *Lambda, *Do:
		return out
	case *Define:
		if !n.IsFunction {
			out = collectRuns(n.Body, out)
		}
		return out
	case *If:
		return collectRuns(n.Cond, out)
	case *Match:
		return collectRuns(n.Subject, out)
	case *Run:
		out = collectRuns(n.Call, out)
		return append(out, n)
	}
	for _, ch := range node.Children() {
		out = collectRuns(ch, out)
	}
	return out
}

// hasPureUnwrap は、関数の本体として計算するところ(無名関数・手順・関数の定義の中は除く)に「した 中身」があるか
func hasPureUnwrap(node Node) bool {
	switch n := node.(type) {
	case nil:
		return false
	case *Lambda, *Do:
		return false
	case *Define:
		return !n.IsFunction && hasPureUnwrap(n.Body)
	case *Run:
		return n.Unwrap || hasPureUnwrap(n.Call)
	}
	for _, ch := range node.Children() {
		if hasPureUnwrap(ch) {
			return true
		}
	}
	return false
}

// isTopUnwrapDo は一番外に書いた手順で「した 中身」を使うものか(その結果が失敗ならエラーで終わる)
func isTopUnwrapDo(s Node) bool {
	d, ok := s.(*Do)
	if !ok {
		return false
	}
	for _, st := range d.Statements {
		for _, r := range collectRuns(st, nil) {
			if r.Unwrap {
				return true
			}
		}
	}
	return false
}

func (c *Compiler) emitDo(stmts []Node, i int, sc *scope, fg *fnGen, line Pos) string {
	s := stmts[i]
	var runs []*Run
	for _, r := range collectRuns(s, nil) {
		if sc.lookup(runKey(r)) == nil {
			runs = append(runs, r)
		}
	}
	if len(runs) > 0 {
		r := runs[0]
		m := c.emit(r.Call, sc, fg)
		key := runKey(r)
		rest := genBody(func(local *scope, kfg *fnGen) string { return c.emitDo(stmts, i, local, kfg, line) })
		k := c.closure("続き", []Param{{Part: WO, Name: key}}, rest, sc, fg, false)
		if r.Unwrap {
			name := c.stringConst(callName(r.Call))
			return fg.call("i64", "@rt_do_unwrap", fmt.Sprintf("i64 %s, i64 %s, ptr %s, ptr %s, i32 %d", m, k, name, c.stringConst(r.Fn), posOf(r.Line)))
		}
		name := ""
		if call, ok := r.Call.(*Call); ok {
			name = strings.TrimSuffix(call.Name, Suru)
			if !strings.HasSuffix(call.Name, Suru) {
				rs := []rune(call.Name)
				if len(rs) >= 2 {
					name = string(rs[:len(rs)-2])
				} else {
					name = ""
				}
			}
		}
		return fg.call("i64", "@rt_do_run", fmt.Sprintf("i64 %s, i64 %s, ptr %s, i32 %d", m, k, c.stringConst(name), posOf(r.Line)))
	}
	if d, ok := s.(*Define); ok {
		local := newScope(sc, fg)
		if d.IsFunction {
			c.localDefines([]*Define{d}, local, fg)
		} else {
			v := c.emit(d.Body, local, fg)
			k := fg.newSlot()
			fg.storeSlot(k, v)
			local.set(d.Name, &binding{kind: "slot", owner: fg, slot: k})
		}
		return c.emitDo(stmts, i+1, local, fg, line)
	}
	v := c.emit(s, sc, fg)
	if i == len(stmts)-1 {
		return v
	}
	after := genBody(func(local *scope, kfg *fnGen) string { return c.emitDo(stmts, i+1, local, kfg, line) })
	k := c.closure("続き", []Param{{Part: WO, Name: fmt.Sprintf("\x00捨てる%d", c.nextID())}}, after, sc, fg, false)
	sl := line
	if l, ok := s.(Lined); ok {
		sl = l.GetLine()
	}
	return fg.call("i64", "@rt_do_seq", fmt.Sprintf("i64 %s, i64 %s, i32 %d", v, k, posOf(sl)))
}
