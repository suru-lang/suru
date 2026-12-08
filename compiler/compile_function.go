// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics
//
// 追加の許可(GPL 第7条): このコンパイラが出力する LLVM IR・オブジェクト・実行ファイルは、
// 出力の中にこのコンパイラ由来の部分が含まれていても、GPL の対象にはなりません。
// 出力は、元にした する のプログラムの作者が好きなライセンスで配れます。

package compiler

// 関数・外部の関数・クロージャーを LLVM IR にする。Python 版の相手は suru_lang/compile.py。

import (
	"fmt"
	"strings"
)

// fnBody は関数の本体(式か、IR を作る関数)
type fnBody interface{}
type exprBody struct{ node Node }
type genBody func(local *scope, fg *fnGen) string

func (c *Compiler) genFunction(name string, params []Param, body fnBody, sc *scope, parent *fnGen, info *fnInfo, checkPred bool) {
	fg := newFnGen(c, parent)
	local := newScope(sc, fg)
	argnames := make([]string, len(params))
	for i := range params {
		argnames[i] = fmt.Sprintf("%%a%d", i)
	}
	for i, p := range params {
		a := argnames[i]
		if !p.List {
			k := fg.newSlot()
			fg.storeSlot(k, a)
			local.set(p.Name, &binding{kind: "slot", owner: fg, slot: k})
		} else {
			seq := fg.call("i64", "@rt_bind_seq", fmt.Sprintf("i64 %s, i64 %d, i32 %d, ptr %s, i32 %%pos", a, len(p.Names), partIDs[p.Part], c.stringConst(name)))
			for j, x := range p.Names {
				v := fg.call("i64", "@rt_list_at", fmt.Sprintf("i64 %s, i64 %d", seq, j))
				k := fg.newSlot()
				fg.storeSlot(k, v)
				local.set(x, &binding{kind: "slot", owner: fg, slot: k})
			}
		}
	}
	if eb, ok := body.(exprBody); ok {
		if ext, ok := eb.node.(*Extern); ok {
			body = c.externBody(name, params, ext)
		}
	}
	var r string
	switch b := body.(type) {
	case genBody:
		r = b(local, fg)
	case exprBody:
		r = c.emit(b.node, local, fg)
	}
	if checkPred && isPredicate(name) {
		r = fg.call("i64", "@rt_pred_check", fmt.Sprintf("i64 %s, ptr %s, i32 %%pos", r, c.stringConst(name)))
	}
	fg.emit("ret i64 " + r)
	var hb strings.Builder
	hb.WriteString("define internal i64 " + info.direct + "(ptr %up, ")
	for _, a := range argnames {
		hb.WriteString("i64 " + a + ", ")
	}
	hb.WriteString("i32 %pos)")
	c.functions = append(c.functions, fg.finish(hb.String()))
	w := []string{"define internal i64 " + info.wrapper + "(ptr %up, ptr %args, i32 %pos) {", "entry:"}
	var loads strings.Builder
	for i := range params {
		w = append(w, fmt.Sprintf("  %%p%d = getelementptr i64, ptr %%args, i64 %d", i, i))
		w = append(w, fmt.Sprintf("  %%v%d = load i64, ptr %%p%d", i, i))
		fmt.Fprintf(&loads, "i64 %%v%d, ", i)
	}
	w = append(w, fmt.Sprintf("  %%r = call i64 %s(ptr %%up, %si32 %%pos)", info.direct, loads.String()))
	w = append(w, "  ret i64 %r", "}")
	c.functions = append(c.functions, strings.Join(w, "\n"))
}

// externBody は外部の関数の本体: 引数を C の値にして呼び、値を戻す。値が動作なら、行ったときに呼ぶ動作を返す
func (c *Compiler) externBody(name string, params []Param, ext *Extern) genBody {
	if len(ext.Structs) > 0 {
		return c.cStructExtern(name, params, ext)
	}
	for _, lib := range ext.Libs {
		found := false
		for _, l := range c.linkLibs {
			found = found || l == lib
		}
		if !found {
			c.linkLibs = append(c.linkLibs, lib)
		}
	}
	ret := cIR(ext.Result)
	var ps []string
	if ext.CArgs == nil {
		for _, t := range ext.Params {
			ps = append(ps, cIR(t))
		}
	} else {
		for _, a := range ext.CArgs {
			if a.IsConst {
				ps = append(ps, cIR("i64"))
			} else {
				ps = append(ps, cIR(ext.Params[a.Param]))
			}
		}
	}
	if ext.Pointer == "" {
		decl := "declare " + ret + " @" + cSymbol(ext.Symbol) + "(" + strings.Join(ps, ", ") + ")"
		if prev, ok := c.ffiDecls[ext.Symbol]; ok && prev != decl {
			first := c.ffiWhere[ext.Symbol]
			raise(ext.Line, "外部の関数「"+ext.Symbol+"」が違う型で2回宣言されています"+
				"(もう1つは"+fileOf(first)+where(first)+")。"+
				"C の関数1つにつき、引数と値の型は1通りにそろえてください")
		}
		if _, ok := c.ffiDecls[ext.Symbol]; !ok {
			c.ffiWhere[ext.Symbol] = ext.Line
		}
		c.ffiDecls[ext.Symbol] = decl
	}
	fname := c.stringConst(name)
	call := func(sc *scope, fg *fnGen) string {
		var args []string
		fn := "@" + cSymbol(ext.Symbol)
		for i, p := range params {
			t := ext.Params[i]
			v := c.varValue(p.Name, sc, fg, ext.Line)
			if p.Name == ext.Pointer {
				fn = fg.call("ptr", "@rt_ffi_fnptr", fmt.Sprintf("i64 %s, ptr %s, i32 %d, i32 %%pos", v, fname, partIDs[p.Part]))
				continue
			}
			cv := fg.call(ffiIR[t], "@rt_ffi_"+t, fmt.Sprintf("i64 %s, ptr %s, i32 %d, i32 %%pos", v, fname, partIDs[p.Part]))
			if t == "i64" && Wasm32 {
				n := fg.tmp()
				fg.emit(n + " = trunc i64 " + cv + " to i32")
				cv = n
			}
			args = append(args, cIR(t)+" "+cv)
		}
		if ext.CArgs != nil {
			byParam := args
			args = nil
			for _, a := range ext.CArgs {
				if a.IsConst {
					args = append(args, fmt.Sprintf("%s %d", cIR("i64"), a.Const))
				} else {
					args = append(args, byParam[a.Param])
				}
			}
		}
		var r string
		if ext.MainThread {
			r = c.mainThreadCall(ret, fn, args, fg, ext.Line)
		} else {
			fg.call("void", "@rt_ffi_pre", "")
			r = fg.call(ret, fn, strings.Join(args, ", "))
			fg.call("void", "@rt_ffi_post", "")
		}
		switch ext.Result {
		case "void":
			return "1" // 数の 0
		case "i64":
			if Wasm32 {
				w := fg.tmp()
				fg.emit(w + " = sext i32 " + r + " to i64")
				r = w
			}
			return fg.call("i64", "@rt_ffi_from_i64", fmt.Sprintf("i64 %s, ptr %s, i32 %%pos", r, fname))
		case "f64":
			return fg.call("i64", "@rt_float", "double "+r)
		case "f32":
			d := fg.tmp()
			fg.emit(d + " = fpext float " + r + " to double")
			return fg.call("i64", "@rt_float", "double "+d)
		}
		return fg.call("i64", "@rt_ffi_from_"+ext.Result, ret+" "+r)
	}
	if !ext.Action {
		return call
	}
	return func(sc *scope, fg *fnGen) string {
		k := c.closure(name, []Param{{Part: WO, Name: fmt.Sprintf("\x00捨てる%d", c.nextID())}}, genBody(call), sc, fg, false)
		return fg.call("i64", "@rt_ffi_action", fmt.Sprintf("i64 %s, ptr %s, i32 %%pos", k, fname))
	}
}

// cIR は外部の関数を呼ぶときの C の型の LLVM IR の型(wasm32 向けなら「数」は 32 ビット。Wasm32 を見る)
func cIR(t string) string {
	if t == "i64" && Wasm32 {
		return "i32"
	}
	return ffiIR[t]
}

// mainThreadCall は主スレッドで呼ぶ: 関数の番地と引数を rt_ffi_mt_buf に置き、それを読んで呼ぶ関数を rt_ffi_main に渡す
func (c *Compiler) mainThreadCall(ret, fn string, args []string, fg *fnGen, line Pos) string {
	if len(args) > 38 {
		raise(line, "主スレッドで呼ぶ外部の関数の引数は 38 個までです")
	}
	buf := fg.call("ptr", "@rt_ffi_mt_buf", "")
	k := c.nextID()
	th := []string{fmt.Sprintf("define internal void @mt.%d(ptr %%b) {", k), "entry:"}
	fg.emit("store ptr " + fn + ", ptr " + buf)
	var targs []string
	for i, a := range args {
		sp := strings.SplitN(a, " ", 2)
		t, v := sp[0], sp[1]
		slot := fg.tmp()
		fg.emit(fmt.Sprintf("%s = getelementptr i64, ptr %s, i64 %d", slot, buf, i+2))
		fg.emit(fmt.Sprintf("store %s %s, ptr %s", t, v, slot))
		th = append(th, fmt.Sprintf("  %%s%d = getelementptr i64, ptr %%b, i64 %d", i, i+2))
		th = append(th, fmt.Sprintf("  %%a%d = load %s, ptr %%s%d", i, t, i))
		targs = append(targs, fmt.Sprintf("%s %%a%d", t, i))
	}
	th = append(th, "  %f = load ptr, ptr %b")
	if ret == "void" {
		th = append(th, "  call void %f("+strings.Join(targs, ", ")+")")
	} else {
		th = append(th, "  %r = call "+ret+" %f("+strings.Join(targs, ", ")+")")
		th = append(th, "  %rs = getelementptr i64, ptr %b, i64 1")
		th = append(th, "  store "+ret+" %r, ptr %rs")
	}
	th = append(th, "  ret void", "}")
	c.functions = append(c.functions, strings.Join(th, "\n"))
	fg.call("void", "@rt_ffi_pre", "")
	fg.call("void", "@rt_ffi_main", fmt.Sprintf("ptr @mt.%d, ptr %s", k, buf))
	fg.call("void", "@rt_ffi_post", "")
	if ret == "void" {
		return ""
	}
	slot := fg.tmp()
	fg.emit(fmt.Sprintf("%s = getelementptr i64, ptr %s, i64 1", slot, buf))
	r := fg.tmp()
	fg.emit(fmt.Sprintf("%s = load %s, ptr %s", r, ret, slot))
	return r
}

func (c *Compiler) newInfo(name string, params []Param) *fnInfo {
	k := c.nextID()
	return &fnInfo{name: name, order: paramParts(params), direct: fmt.Sprintf("@f.%d", k), wrapper: fmt.Sprintf("@g.%d", k)}
}

func (c *Compiler) makeFnValue(info *fnInfo, fg *fnGen, up string) string {
	return fg.call("i64", "@rt_make_fn", fmt.Sprintf("ptr %s, i32 %d, ptr %s, ptr %s, ptr %s",
		c.stringConst(info.name), len(info.order), c.particleTable(info.order), info.wrapper, up))
}

func (c *Compiler) closure(name string, params []Param, body fnBody, sc *scope, fg *fnGen, checkPred bool) string {
	info := c.newInfo(name, params)
	c.genFunction(name, params, body, sc, fg, info, checkPred)
	fg.escapes = true
	return c.makeFnValue(info, fg, "%fr")
}

func (c *Compiler) thunk(body Node, sc *scope, parent *fnGen) string {
	fg := newFnGen(c, parent)
	r := c.emit(body, newScope(sc, fg), fg)
	fg.emit("ret i64 " + r)
	name := fmt.Sprintf("@z.%d", c.nextID())
	c.functions = append(c.functions, fg.finish("define internal i64 "+name+"(ptr %up, ptr %args, i32 %pos)"))
	return name
}

func (c *Compiler) localDefines(defines []*Define, sc *scope, fg *fnGen) {
	for _, d := range defines {
		k := fg.newSlot()
		if d.IsFunction {
			info := c.newInfo(d.Name, d.Params)
			sc.set(d.Name, &binding{kind: "lfn", owner: fg, slot: k, info: info})
		} else {
			sc.set(d.Name, &binding{kind: "slot", owner: fg, slot: k, lazy: true})
		}
	}
	eager := map[*Define]bool{}
	var eagerOrder []*Define
	for _, d := range defines {
		if !d.IsFunction && hasPureUnwrap(d.Body) {
			eager[d] = true
			eagerOrder = append(eagerOrder, d)
			sc.set(d.Name, &binding{kind: "slot", owner: fg, slot: sc.vars[d.Name].slot})
		}
	}
	for _, d := range defines {
		b := sc.vars[d.Name]
		if eager[d] {
			continue
		}
		var v string
		if d.IsFunction {
			c.genFunction(d.Name, d.Params, exprBody{d.Body}, sc, fg, b.info, true)
			fg.escapes = true
			v = c.makeFnValue(b.info, fg, "%fr")
		} else {
			z := c.thunk(d.Body, sc, fg)
			fg.escapes = true
			v = fg.call("i64", "@rt_lazy", fmt.Sprintf("ptr %s, ptr %%fr", z))
		}
		fg.storeSlot(b.slot, v)
	}
	// 「した 中身」を使う値の定義は、使うときでなく、書いた順にここで計算する
	for _, d := range eagerOrder {
		fg.storeSlot(sc.vars[d.Name].slot, c.emit(d.Body, sc, fg))
	}
}
