// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 知らない名前のときの手がかり(近い名前・足りない読み込み)。Python 版の相手は suru_lang/check.py。

import (
	"path/filepath"
	"sort"
	"strings"
)

// unknownName は、どこにも定義のない名前のエラーにする(打ち間違いを動かす前に知らせる #149)
func (c *Checker) unknownName(name string, env *TEnv, line Pos) {
	ctor := c.ctorHint(name)
	if m, ok := env.hiddenIn(name); ok {
		if ctor != "" {
			ctor = "。" + ctor
		}
		c.fail(line, "「"+name+"」は定義されていません(「"+m+"」で非公開とされています)"+ctor)
	}
	if ctor != "" {
		c.fail(line, "「"+name+"」は定義されていません("+ctor+")")
	}
	e := c.errorAt(line, "「"+displayName(name)+"」は定義されていません"+c.unknownHint(name, env))
	e.Fixes = c.unknownFixes(name, env)
	panic(e)
}

// unknownFixes は定義のない名前のエラーの直し方の候補(--json の fixes、#267。suru_lang/check.py の unknown_fixes と同じ)。
// 動詞は活用しても語幹は同じなので、「する」「である」で終わる名前どうしは語幹を置きかえる
func (c *Checker) unknownFixes(name string, env *TEnv) []Fix {
	if strings.ContainsAny(name, "+-*/%^<>=＋－＊／×÷") {
		return nil
	}
	if lib := missingLib(name); lib != "" {
		return []Fix{{Kind: "先頭", New: "「" + lib + "」 を 読み込んで 使う\n"}}
	}
	close := c.unknownClose(name, env)
	if close == "" {
		return nil
	}
	old, repl := displayName(name), close
	for _, suffix := range []string{"する", "である"} {
		if strings.HasSuffix(old, suffix) && strings.HasSuffix(repl, suffix) {
			old, repl = strings.TrimSuffix(old, suffix), strings.TrimSuffix(repl, suffix)
			break
		}
	}
	if old == "" {
		return nil
	}
	return []Fix{{Kind: "置換", Old: old, New: repl}}
}

// ctorHint は形の名前に「にする」を付けて関数として使ったときの案内(#155)
func (c *Checker) ctorHint(name string) string {
	if base, ok := strings.CutSuffix(name, "にする"); ok {
		for _, k := range c.ctx.Ctors.keys {
			if k == base || ShortTypeName(k) == base {
				return "「" + base + "」は形の名前で、関数ではありません。関数として渡すときは「（x を 受け取って x の " + base + " を 返すこと）」と書きます"
			}
		}
	}
	return ""
}

// unknownHint は定義のない名前のエラーに付ける案内(演算子の詰め書き・読み込み忘れ・近い名前)
func (c *Checker) unknownHint(name string, env *TEnv) string {
	if strings.ContainsAny(name, "+-*/%^<>=＋－＊／×÷") {
		return "(演算子の前後に空白を入れてください。詰めて書くと1つの名前になります)"
	}
	if lib := missingLib(name); lib != "" {
		return "(「" + lib + "」 を 読み込んで 使う と書くと使えます)"
	}
	if close := c.unknownClose(name, env); close != "" {
		return "(「" + close + "」のことですか)"
	}
	return ""
}

// missingLib は、組み込みの名前を読み込んでいない lib/ のファイル(「標準」など)が持っていれば、そのファイルの名前
func missingLib(name string) string {
	for _, lib := range []string{StdPath, NetPath, ThreadPath} {
		for _, b := range libPrimitives(lib) {
			if b.Name == name {
				base := filepath.Base(strings.TrimPrefix(lib, embeddedLibPrefix))
				return strings.TrimSuffix(base, SourceSuffix)
			}
		}
	}
	return ""
}

// unknownClose は打ち間違いと思われる名前に一番近い、見える名前(なければ "")
func (c *Checker) unknownClose(name string, env *TEnv) string {
	known := map[string]bool{}
	for k := range builtinCalls {
		known[k] = true
	}
	for k := range builtinFuns {
		known[k] = true
	}
	for k := range c.methodTrait {
		known[k] = true
	}
	for _, k := range c.ctx.Ctors.keys {
		known[k] = true
	}
	for e := env; e != nil; e = e.parent {
		for k := range e.vars {
			if !strings.HasPrefix(k, "\x00") {
				known[k] = true
			}
		}
	}
	return closestName(name, known)
}

// editDistance は文字ごとの編集距離(足す・消す・置きかえる)
func editDistance(a, b string) int {
	ra, rb := []rune(a), []rune(b)
	prev := make([]int, len(rb)+1)
	for j := range prev {
		prev[j] = j
	}
	for i, ca := range ra {
		cur := make([]int, len(rb)+1)
		cur[0] = i + 1
		for j, cb := range rb {
			d := prev[j]
			if ca != cb {
				d++
			}
			cur[j+1] = min(prev[j+1]+1, cur[j]+1, d)
		}
		prev = cur
	}
	return prev[len(rb)]
}

// closestName は打ち間違いと思われる名前に一番近い名前(suru_lang/check.py の closest_name と同じ)
func closestName(name string, known map[string]bool) string {
	keys := make([]string, 0, len(known))
	for k := range known {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	n := len([]rune(name))
	limit := max(1, n/3)
	best, bestD := "", limit+1
	for _, k := range keys {
		kn := len([]rune(k))
		if k == name || kn-n > limit || n-kn > limit {
			continue
		}
		if d := editDistance(name, k); d < bestD {
			best, bestD = k, d
		}
	}
	return best
}
