// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics
//
// 追加の許可(GPL 第7条): このコンパイラが出力する LLVM IR・オブジェクト・実行ファイルは、
// 出力の中にこのコンパイラ由来の部分が含まれていても、GPL の対象にはなりません。
// 出力は、元にした する のプログラムの作者が好きなライセンスで配れます。

package compiler

// 式を LLVM IR にする。Python 版の相手は suru_lang/compile.py。

import (
	"fmt"
	"math/big"
	"strings"
)

func (c *Compiler) emit(node Node, sc *scope, fg *fnGen) string {
	switch n := node.(type) {
	case *Num:
		return c.emitNum(n, fg)
	case *Str:
		return c.loadGlobal(c.strValue(n.Value), fg)
	case *Var:
		return c.varValue(n.Name, sc, fg, n.Line)
	case *ListLit:
		vals := c.emitAll(n.Items, sc, fg)
		arr := fg.array(vals)
		return fg.call("i64", "@rt_list", fmt.Sprintf("i64 %d, ptr %s", len(vals), arr))
	case *Prop:
		t := c.emit(n.Target, sc, fg)
		return fg.call("i64", "@rt_prop", fmt.Sprintf("i64 %s, ptr %s, i32 %d", t, c.stringConst(n.Name), posOf(n.Line)))
	case *Field:
		t := c.emit(n.Target, sc, fg)
		if n.Name == Result {
			return fg.call("i64", "@rt_field_result", fmt.Sprintf("i64 %s, i32 %d", t, posOf(n.Line)))
		}
		return fg.call("i64", "@rt_field", fmt.Sprintf("i64 %s, ptr %s, i32 %d", t, c.stringConst(n.Name), posOf(n.Line)))
	case *Each:
		t := c.emit(n.Target, sc, fg)
		return fg.call("i64", "@rt_each_check", fmt.Sprintf("i64 %s, i32 %d", t, posOf(n.Line)))
	case *Neg:
		t := c.emit(n.Operand, sc, fg)
		return fg.call("i64", "@rt_neg", fmt.Sprintf("i64 %s, i32 0", t))
	case *Not:
		return c.boolValue(c.truth(n, sc, fg, ""), fg)
	case *BinOp:
		return c.emitBinOp(n, sc, fg)
	case *If:
		return c.emitIf(n, sc, fg)
	case *Call:
		return c.emitCall(n, sc, fg)
	case *Ref:
		fn := c.varValue(n.Name, sc, fg, n.Line)
		vals := c.emitAll(argNodes(n.Args), sc, fg)
		arr := fg.array(vals)
		return fg.call("i64", "@rt_ref", fmt.Sprintf("i64 %s, i32 %d, ptr %s, ptr %s, ptr %s, i32 %d",
			fn, len(vals), c.particleTable(n.Args.Parts()), arr, c.stringConst(n.Name), posOf(n.Line)))
	case *Lambda:
		return c.closure("無名関数", n.Params, exprBody{n.Body}, sc, fg, true)
	case *Block:
		local := newScope(sc, fg)
		var defs []*Define
		for _, s := range n.Statements {
			if d, ok := s.(*Define); ok {
				defs = append(defs, d)
			}
		}
		c.localDefines(defs, local, fg)
		result := "0"
		for _, s := range n.Statements {
			if _, ok := s.(*Define); !ok {
				result = c.emit(s, local, fg)
			}
		}
		return result
	case *Construct:
		vals := c.emitAll(n.Items, sc, fg)
		arr := fg.array(vals)
		return fg.call("i64", "@rt_construct", fmt.Sprintf("ptr %s, i32 %d, ptr %s, i32 %d", c.stringConst(n.Ctor), len(vals), arr, posOf(n.Line)))
	case *NamedConstruct:
		return c.emitNamedConstruct(n, sc, fg)
	case *Update:
		t := c.emit(n.Target, sc, fg)
		var names []string
		var es []Node
		for _, f := range n.Fields {
			names = append(names, f.Name)
			es = append(es, f.Value)
		}
		vals := c.emitAll(es, sc, fg)
		arr := fg.array(vals)
		return fg.call("i64", "@rt_update", fmt.Sprintf("i64 %s, i32 %d, ptr %s, ptr %s, i32 %d", t, len(vals), c.pointerTable(names), arr, posOf(n.Line)))
	case *Match:
		return c.emitMatch(n, sc, fg)
	case *Chain:
		m := c.emit(n.Call, sc, fg)
		k := c.closure("続き", []Param{{Part: WO, Name: Hole}}, exprBody{n.Cont}, sc, fg, false)
		return fg.call("i64", "@rt_chain_then", fmt.Sprintf("i64 %s, i64 %s, i32 %d", m, k, posOf(n.Line)))
	case *Run:
		key := runKey(n)
		if sc.lookup(key) == nil && n.Unwrap {
			// 関数の本体の「した 中身」: 失敗(無)ならその値を関数から返す
			v := c.emit(n.Call, sc, fg)
			x := fg.call("i64", "@rt_unwrap", fmt.Sprintf("i64 %s, ptr %s, i32 %d", v, c.stringConst(callName(n.Call)), posOf(n.Line)))
			b := fg.tmp()
			fg.emit(fmt.Sprintf("%s = icmp eq i64 %s, 0", b, x))
			early, cont := fg.newLabel(), fg.newLabel()
			fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", b, early, cont))
			fg.start(early)
			t := fg.call("i64", "@rt_trace", fmt.Sprintf("i64 %s, ptr %s, i32 %d", v, c.stringConst(n.Fn), posOf(n.Line)))
			fg.emit("ret i64 " + t)
			fg.start(cont)
			return x
		}
		if sc.lookup(key) == nil {
			fg.call("void", "@rt_run_outside", fmt.Sprintf("i32 %d", posOf(n.Line)))
			fg.emit("unreachable")
			fg.start(fg.newLabel())
			return "0"
		}
		return c.varValue(key, sc, fg, n.Line)
	case *Do:
		v := c.emitDo(n.Statements, 0, newScope(sc, fg), fg, n.Line)
		return fg.call("i64", "@rt_do_result", "i64 "+v)
	}
	compileError(fmt.Sprintf("この書き方はまだコンパイルできません(%s)", typeNameOf(node)))
	return ""
}

func (c *Compiler) emitAll(ns []Node, sc *scope, fg *fnGen) []string {
	out := make([]string, len(ns))
	for i, x := range ns {
		out[i] = c.emit(x, sc, fg)
	}
	return out
}

func (c *Compiler) emitNum(n *Num, fg *fnGen) string {
	v := n.Value
	switch v.Kind {
	case NBool:
		b := 0
		if v.B {
			b = 1
		}
		return fg.call("i64", "@rt_bool", fmt.Sprintf("i32 %d", b))
	case NEmpty:
		return fg.call("i64", "@rt_list", "i64 0, ptr null")
	case NInt:
		if v.I.Cmp(intMin) < 0 || v.I.Cmp(intMax) > 0 {
			compileError(fmt.Sprintf("整数 %s は大きすぎます(コンパイルしたプログラムの整数は ±%s までです)", v.I.String(), intMax.String()))
		}
		r := new(big.Int).Lsh(v.I, 1)
		r.Or(r, big.NewInt(1))
		return r.String()
	}
	return c.loadGlobal(c.floatValue(v.F), fg)
}

func (c *Compiler) loadGlobal(g string, fg *fnGen) string {
	t := fg.tmp()
	fg.emit(t + " = load i64, ptr " + g)
	return t
}

func (c *Compiler) varValue(name string, sc *scope, fg *fnGen, line Pos) string {
	b := sc.lookup(name)
	if b == nil {
		g, ok := c.globalCache[name]
		if !ok {
			g = c.newGlobal("gc")
			c.globalCache[name] = g
		}
		return fg.call("i64", "@rt_global_cached", fmt.Sprintf("ptr %s, ptr %s, i32 %d", g, c.stringConst(name), posOf(line)))
	}
	switch b.kind {
	case "slot", "lfn":
		v := fg.loadSlot(b.owner, b.slot)
		if b.lazy {
			v = fg.call("i64", "@rt_force", "i64 "+v)
		}
		return v
	case "gval":
		v := c.loadGlobal(b.g, fg)
		return fg.call("i64", "@rt_force", "i64 "+v)
	}
	return c.loadGlobal(b.g, fg)
}

func (c *Compiler) emitBinOp(n *BinOp, sc *scope, fg *fnGen) string {
	if n.Op == KwKatsu || n.Op == KwMataha {
		return c.logic(n, sc, fg)
	}
	a := c.emit(n.Left, sc, fg)
	b := c.emit(n.Right, sc, fg)
	op := opIDs[n.Op]
	pos := posOf(n.Line)
	switch n.Op {
	case "+", "-", "*", "<", ">", "<=", ">=", "==", "!=":
	default:
		return fg.call("i64", "@rt_binop", fmt.Sprintf("i32 %d, i64 %s, i64 %s, i32 %d", op, a, b, pos))
	}
	both, fast, slow, join := fg.tmp(), fg.newLabel(), fg.newLabel(), fg.newLabel()
	x, cc := fg.tmp(), fg.tmp()
	fg.emit(fmt.Sprintf("%s = and i64 %s, %s", x, a, b))
	fg.emit(fmt.Sprintf("%s = and i64 %s, 1", both, x))
	fg.emit(fmt.Sprintf("%s = icmp ne i64 %s, 0", cc, both))
	fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", cc, fast, slow))
	fg.start(fast)
	var fastVal, fastLabel string
	if n.Op == "+" || n.Op == "-" || n.Op == "*" {
		var r string
		switch n.Op {
		case "+", "-":
			y := fg.tmp()
			fg.emit(fmt.Sprintf("%s = sub i64 %s, 1", y, b))
			r = fg.tmp()
			fn := "sadd"
			if n.Op == "-" {
				fn = "ssub"
			}
			fg.emit(fmt.Sprintf("%s = call {i64, i1} @llvm.%s.with.overflow.i64(i64 %s, i64 %s)", r, fn, a, y))
		default:
			xa, yb := fg.tmp(), fg.tmp()
			fg.emit(fmt.Sprintf("%s = sub i64 %s, 1", xa, a))
			fg.emit(fmt.Sprintf("%s = ashr i64 %s, 1", yb, b))
			r = fg.tmp()
			fg.emit(fmt.Sprintf("%s = call {i64, i1} @llvm.smul.with.overflow.i64(i64 %s, i64 %s)", r, xa, yb))
		}
		val, ovf := fg.tmp(), fg.tmp()
		fg.emit(fmt.Sprintf("%s = extractvalue {i64, i1} %s, 0", val, r))
		fg.emit(fmt.Sprintf("%s = extractvalue {i64, i1} %s, 1", ovf, r))
		if n.Op == "*" {
			v2 := fg.tmp()
			fg.emit(fmt.Sprintf("%s = or i64 %s, 1", v2, val))
			val = v2
		}
		ok := fg.newLabel()
		fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", ovf, slow, ok))
		fg.start(ok)
		fastVal, fastLabel = val, ok
	} else {
		pred := cmpPred[n.Op]
		cmp, z := fg.tmp(), fg.tmp()
		fg.emit(fmt.Sprintf("%s = icmp %s i64 %s, %s", cmp, pred, a, b))
		fg.emit(fmt.Sprintf("%s = zext i1 %s to i32", z, cmp))
		fastVal = fg.call("i64", "@rt_bool", "i32 "+z)
		fastLabel = fg.label
	}
	fg.emit("br label %" + join)
	fg.start(slow)
	slowVal := fg.call("i64", "@rt_binop", fmt.Sprintf("i32 %d, i64 %s, i64 %s, i32 %d", op, a, b, pos))
	fg.emit("br label %" + join)
	fg.start(join)
	res := fg.tmp()
	fg.emit(fmt.Sprintf("%s = phi i64 [%s, %%%s], [%s, %%%s]", res, fastVal, fastLabel, slowVal, slow))
	return res
}

// boolValue は i1 を真偽の値にする
func (c *Compiler) boolValue(b string, fg *fnGen) string {
	z := fg.tmp()
	fg.emit(fmt.Sprintf("%s = zext i1 %s to i32", z, b))
	return fg.call("i64", "@rt_bool", "i32 "+z)
}

// cmpPred は比較の演算子に対応する icmp の述語
var cmpPred = map[string]string{"<": "slt", ">": "sgt", "<=": "sle", ">=": "sge", "==": "eq", "!=": "ne"}

// truth は式の真偽を i1 で返す。what が "" なら「もし」の読み方(rt_truthy)、あれば真偽でないとエラー(rt_truth)。
// 整数の比較・「かつ」「または」・「ではない」は真偽の値を作らずに分岐できるようにする(#80)。Python 版の truth と同じ
func (c *Compiler) truth(n Node, sc *scope, fg *fnGen, what string) string {
	toI1 := func(v string) string {
		var t string
		if what == "" {
			t = fg.call("i32", "@rt_truthy", "i64 "+v)
		} else {
			t = fg.call("i32", "@rt_truth", fmt.Sprintf("i64 %s, ptr %s, i32 %d", v, c.stringConst(what), posOf(lineOf(n))))
		}
		b := fg.tmp()
		fg.emit(fmt.Sprintf("%s = icmp ne i32 %s, 0", b, t))
		return b
	}
	if nt, ok := n.(*Not); ok {
		b := c.truth(nt.Operand, sc, fg, Denai)
		x := fg.tmp()
		fg.emit(fmt.Sprintf("%s = xor i1 %s, true", x, b))
		return x
	}
	bo, ok := n.(*BinOp)
	if ok && (bo.Op == KwKatsu || bo.Op == KwMataha) {
		return c.logicI1(bo, sc, fg)
	}
	if !ok || cmpPred[bo.Op] == "" {
		return toI1(c.emit(n, sc, fg))
	}
	// 比較: 両方が整数なら icmp の結果でそのまま分岐する
	a := c.emit(bo.Left, sc, fg)
	b := c.emit(bo.Right, sc, fg)
	both, fast, slow, join := fg.tmp(), fg.newLabel(), fg.newLabel(), fg.newLabel()
	x, cc, cmp := fg.tmp(), fg.tmp(), fg.tmp()
	fg.emit(fmt.Sprintf("%s = and i64 %s, %s", x, a, b))
	fg.emit(fmt.Sprintf("%s = and i64 %s, 1", both, x))
	fg.emit(fmt.Sprintf("%s = icmp ne i64 %s, 0", cc, both))
	fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", cc, fast, slow))
	fg.start(fast)
	fg.emit(fmt.Sprintf("%s = icmp %s i64 %s, %s", cmp, cmpPred[bo.Op], a, b))
	fg.emit("br label %" + join)
	fg.start(slow)
	v := fg.call("i64", "@rt_binop", fmt.Sprintf("i32 %d, i64 %s, i64 %s, i32 %d", opIDs[bo.Op], a, b, posOf(bo.Line)))
	sv := toI1(v)
	fg.emit("br label %" + join)
	fg.start(join)
	r := fg.tmp()
	fg.emit(fmt.Sprintf("%s = phi i1 [%s, %%%s], [%s, %%%s]", r, cmp, fast, sv, slow))
	return r
}

func (c *Compiler) logic(n *BinOp, sc *scope, fg *fnGen) string {
	return c.boolValue(c.logicI1(n, sc, fg), fg)
}

// logicI1 は「かつ」「または」を i1 で返す: 左で決まれば右は計算しない
func (c *Compiler) logicI1(n *BinOp, sc *scope, fg *fnGen) string {
	ta := c.truth(n.Left, sc, fg, n.Op)
	done, right, join := fg.newLabel(), fg.newLabel(), fg.newLabel()
	stopOn := n.Op == KwMataha
	if stopOn {
		fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", ta, done, right))
	} else {
		fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", ta, right, done))
	}
	fg.start(done)
	fg.emit("br label %" + join)
	fg.start(right)
	tb := c.truth(n.Right, sc, fg, n.Op)
	l2 := fg.label
	fg.emit("br label %" + join)
	fg.start(join)
	r := fg.tmp()
	fg.emit(fmt.Sprintf("%s = phi i1 [%t, %%%s], [%s, %%%s]", r, stopOn, done, tb, l2))
	return r
}

func (c *Compiler) emitIf(n *If, sc *scope, fg *fnGen) string {
	b := c.truth(n.Cond, sc, fg, "")
	lt, le, lj := fg.newLabel(), fg.newLabel(), fg.newLabel()
	fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", b, lt, le))
	fg.start(lt)
	v1 := c.emit(n.Then, sc, fg)
	l1 := fg.label
	fg.emit("br label %" + lj)
	fg.start(le)
	v2 := c.emit(n.Otherwise, sc, fg)
	l2 := fg.label
	fg.emit("br label %" + lj)
	fg.start(lj)
	r := fg.tmp()
	fg.emit(fmt.Sprintf("%s = phi i64 [%s, %%%s], [%s, %%%s]", r, v1, l1, v2, l2))
	return r
}

func (c *Compiler) callArgs(args Args, sc *scope, fg *fnGen) ([]string, []string, []int) {
	var parts, vals []string
	var flags []int
	for _, a := range args {
		parts = append(parts, a.Part)
		if f, ok := a.Value.(*Field); ok && f.Name == Result {
			vals = append(vals, c.emit(f.Target, sc, fg))
			flags = append(flags, 2)
		} else if _, ok := a.Value.(*Each); ok {
			vals = append(vals, c.emit(a.Value, sc, fg))
			flags = append(flags, 1)
		} else {
			vals = append(vals, c.emit(a.Value, sc, fg))
			flags = append(flags, 0)
		}
	}
	return parts, vals, flags
}

func (c *Compiler) emitCall(n *Call, sc *scope, fg *fnGen) string {
	b := sc.lookup(n.Name)
	parts, vals, flags := c.callArgs(n.Args, sc, fg)
	anyFlag := false
	for _, f := range flags {
		if f != 0 {
			anyFlag = true
		}
	}
	pos := posOf(n.Line)
	if b != nil && (b.kind == "gfn" || b.kind == "lfn") && !anyFlag && eqStrings(sortedParts(parts), sortedParts(b.info.order)) {
		byPart := map[string]string{}
		for i, p := range parts {
			byPart[p] = vals[i]
		}
		up := "null"
		if b.kind != "gfn" {
			up = fg.frameOf(b.owner)
		}
		as := []string{"ptr " + up}
		for _, p := range b.info.order {
			as = append(as, "i64 "+byPart[p])
		}
		as = append(as, fmt.Sprintf("i32 %d", pos))
		if !(b.info.lib && pos != 0 && !InLibrary(n.Line)) {
			return fg.call("i64", b.info.direct, strings.Join(as, ", "))
		}
		// 自分のプログラムからライブラリの関数を呼ぶ: その中の実行時エラーは、ここの位置で出す(#154)
		old := fg.call("i32", "@rt_enter", fmt.Sprintf("i32 %d", pos))
		r := fg.call("i64", b.info.direct, strings.Join(as, ", "))
		fg.call("void", "@rt_leave", "i32 "+old)
		return r
	}
	fn := c.varValue(n.Name, sc, fg, n.Line)
	arr := fg.array(vals)
	pa := c.particleTable(parts)
	if anyFlag {
		fl := fmt.Sprintf("@fl.%d", c.nextID())
		fs := make([]string, len(flags))
		for i, x := range flags {
			fs[i] = fmt.Sprintf("i32 %d", x)
		}
		c.globals = append(c.globals, fmt.Sprintf("%s = private unnamed_addr constant [%d x i32] [%s]", fl, len(flags), strings.Join(fs, ", ")))
		return fg.call("i64", "@rt_call_ex", fmt.Sprintf("i64 %s, i32 %d, ptr %s, ptr %s, ptr %s, i32 %d", fn, len(vals), pa, arr, fl, pos))
	}
	return fg.call("i64", "@rt_call", fmt.Sprintf("i64 %s, i32 %d, ptr %s, ptr %s, i32 %d", fn, len(vals), pa, arr, pos))
}

func (c *Compiler) fail(msg string, line Pos, fg *fnGen) string {
	fg.call("void", "@rt_fail", fmt.Sprintf("ptr %s, i32 %d", c.stringConst(msg), posOf(line)))
	fg.emit("unreachable")
	fg.start(fg.newLabel())
	return "0"
}

func (c *Compiler) emitNamedConstruct(n *NamedConstruct, sc *scope, fg *fnGen) string {
	info, _ := c.ctx.Ctors.Get(n.Ctor)
	given := map[string]Node{}
	for _, f := range n.Fields {
		given[f.Name] = f.Value
	}
	for _, f := range n.Fields {
		if !contains(info.Fields, f.Name) {
			return c.fail("「"+n.Ctor+"」には「"+f.Name+"」というフィールドがありません", n.Line, fg)
		}
	}
	for _, f := range info.Fields {
		if _, ok := given[f]; !ok {
			return c.fail("「"+n.Ctor+"」の「"+f+"」が書かれていません", n.Line, fg)
		}
	}
	var es []Node
	for _, f := range info.Fields {
		es = append(es, given[f])
	}
	vals := c.emitAll(es, sc, fg)
	arr := fg.array(vals)
	return fg.call("i64", "@rt_construct", fmt.Sprintf("ptr %s, i32 %d, ptr %s, i32 %d", c.stringConst(n.Ctor), len(vals), arr, posOf(n.Line)))
}

func (c *Compiler) pattern(pat Node, v, fail string, sc *scope, fg *fnGen) {
	check := func(cond string) {
		cc := fg.tmp()
		fg.emit(fmt.Sprintf("%s = icmp ne i32 %s, 0", cc, cond))
		ok := fg.newLabel()
		fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", cc, ok, fail))
		fg.start(ok)
	}
	switch p := pat.(type) {
	case *PBind:
		k := fg.newSlot()
		fg.storeSlot(k, v)
		sc.set(p.Name, &binding{kind: "slot", owner: fg, slot: k})
	case *PValue:
		e := c.emit(p.Expr, sc, fg)
		check(fg.call("i32", "@rt_eq", fmt.Sprintf("i64 %s, i64 %s", e, v)))
	case *PSeq:
		check(fg.call("i32", "@rt_is_list_len", fmt.Sprintf("i64 %s, i64 %d", v, len(p.Items))))
		for i, q := range p.Items {
			x := fg.call("i64", "@rt_list_at", fmt.Sprintf("i64 %s, i64 %d", v, i))
			c.pattern(q, x, fail, sc, fg)
		}
	case *PCtor:
		check(fg.call("i32", "@rt_is_ctor", fmt.Sprintf("i64 %s, ptr %s", v, c.stringConst(p.Ctor))))
		nfields := len(p.Items)
		if info, ok := c.ctx.Ctors.Get(p.Ctor); ok {
			nfields = len(info.Fields)
		}
		items := p.Items
		if nfields < len(items) {
			items = items[:nfields]
		}
		for i, q := range items {
			x := fg.call("i64", "@rt_rec_at", fmt.Sprintf("i64 %s, i64 %d", v, i))
			c.pattern(q, x, fail, sc, fg)
		}
	case *PNamed:
		if p.HasCtor {
			check(fg.call("i32", "@rt_is_ctor", fmt.Sprintf("i64 %s, ptr %s", v, c.stringConst(p.Ctor))))
		}
		for _, f := range p.Fields {
			x := fg.call("i64", "@rt_named_get", fmt.Sprintf("i64 %s, ptr %s", v, c.stringConst(f.Name)))
			cc := fg.tmp()
			fg.emit(fmt.Sprintf("%s = icmp ne i64 %s, 0", cc, x))
			ok := fg.newLabel()
			fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", cc, ok, fail))
			fg.start(ok)
			c.pattern(f.Value, x, fail, sc, fg)
		}
	default:
		compileError(fmt.Sprintf("分からないパターン %s", typeNameOf(pat)))
	}
}

func (c *Compiler) emitMatch(n *Match, sc *scope, fg *fnGen) string {
	subj := c.emit(n.Subject, sc, fg)
	end := fg.newLabel()
	type res struct{ v, l string }
	var results []res
	for _, cs := range n.Cases {
		nxt := fg.newLabel()
		local := newScope(sc, fg)
		c.pattern(cs.Pat, subj, nxt, local, fg)
		if cs.Guard != nil {
			cc := c.truth(cs.Guard, local, fg, KwKatsu)
			ok := fg.newLabel()
			fg.emit(fmt.Sprintf("br i1 %s, label %%%s, label %%%s", cc, ok, nxt))
			fg.start(ok)
		}
		v := c.emit(cs.Body, local, fg)
		results = append(results, res{v, fg.label})
		fg.emit("br label %" + end)
		fg.start(nxt)
	}
	if n.Default != nil {
		v := c.emit(n.Default, sc, fg)
		results = append(results, res{v, fg.label})
		fg.emit("br label %" + end)
	} else {
		fg.call("void", "@rt_no_match", fmt.Sprintf("i64 %s, ptr %s, i32 %d", subj, c.stringConst(n.Fname), posOf(n.Line)))
		fg.emit("unreachable")
	}
	fg.start(end)
	if len(results) == 0 {
		fg.emit("unreachable")
		fg.start(fg.newLabel())
		return "0"
	}
	r := fg.tmp()
	parts := make([]string, len(results))
	for i, x := range results {
		parts[i] = fmt.Sprintf("[%s, %%%s]", x.v, x.l)
	}
	fg.emit(r + " = phi i64 " + strings.Join(parts, ", "))
	return r
}
