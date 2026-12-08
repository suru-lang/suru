// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics
//
// 追加の許可(GPL 第7条): このコンパイラが出力する LLVM IR・オブジェクト・実行ファイルは、
// 出力の中にこのコンパイラ由来の部分が含まれていても、GPL の対象にはなりません。
// 出力は、元にした する のプログラムの作者が好きなライセンスで配れます。

package compiler

// モジュールと外に出す関数の包み。Python 版の相手は suru_lang/compile.py。

import (
	"fmt"
	"strings"
)

// --- プログラムとファイル ---

func (c *Compiler) module(program []Node, path string) *scope {
	if sc, ok := c.modules[path]; ok {
		return sc
	}
	sc := newScope(nil, nil)
	c.modules[path] = sc
	ini := c.initFg
	for _, b := range mainLibPrimitives(path) {
		g := c.newGlobal("gp")
		v := ini.call("i64", "@rt_std", "ptr "+c.stringConst(b.Name))
		ini.emit(fmt.Sprintf("store i64 %s, ptr %s", v, g))
		sc.set(b.Name, &binding{kind: "gconst", g: g})
	}
	for _, s := range program {
		if imp, ok := s.(*Import); ok {
			sub := c.module(imp.Module.Program, imp.Module.Path)
			for _, name := range append([]string{}, sub.order...) {
				b := sub.vars[name]
				if !strings.Contains(name, ModuleSep) && !imp.Module.Private[name] {
					sc.set(imp.Module.Name+ModuleSep+name, b)
					if imp.Open {
						sc.set(name, b)
					}
				}
			}
		}
	}
	var defines []*Define
	for _, s := range program {
		if d, ok := s.(*Define); ok {
			defines = append(defines, d)
		}
	}
	for _, d := range defines {
		if d.IsFunction {
			info := c.newInfo(d.Name, d.Params)
			info.lib = InLibrary(d.Line)
			sc.set(d.Name, &binding{kind: "gfn", g: c.newGlobal("gf"), info: info})
		} else {
			sc.set(d.Name, &binding{kind: "gval", g: c.newGlobal("gv")})
		}
	}
	for _, d := range defines {
		b := sc.vars[d.Name]
		var v string
		if d.IsFunction {
			c.genFunction(d.Name, d.Params, exprBody{d.Body}, sc, nil, b.info, true)
			v = c.makeFnValue(b.info, ini, "null")
		} else {
			z := c.thunk(d.Body, sc, nil)
			v = ini.call("i64", "@rt_lazy", fmt.Sprintf("ptr %s, ptr null", z))
		}
		ini.emit(fmt.Sprintf("store i64 %s, ptr %s", v, b.g))
	}
	for _, s := range program {
		decl, ok := s.(*TraitDecl)
		if !ok {
			continue
		}
		ini.call("void", "@rt_trait", "ptr "+c.stringConst(decl.Name))
		type member struct {
			name   string
			params []Param
			d      *Define
		}
		var members []member
		for _, sg := range decl.Sigs {
			members = append(members, member{sg.Name, sg.Params, nil})
		}
		for _, d := range decl.Defaults {
			members = append(members, member{d.Name, d.Params, d})
		}
		for _, m := range members {
			deflt := "0"
			if m.d != nil {
				deflt = c.globalFunction(m.d, sc, ini)
			}
			wo := 0
			for k, p := range m.params {
				if p.Part == WO {
					wo = k
					break
				}
			}
			woList := 0
			if m.params[wo].List {
				woList = 1
			}
			parts := paramParts(m.params)
			ini.call("void", "@rt_trait_method", fmt.Sprintf("ptr %s, ptr %s, i32 %d, ptr %s, i32 %d, i32 %d, i64 %s",
				c.stringConst(decl.Name), c.stringConst(m.name), len(parts), c.particleTable(parts), wo, woList, deflt))
		}
	}
	for _, s := range program {
		impl, ok := s.(*TraitImpl)
		if !ok {
			continue
		}
		t, ty := c.stringConst(impl.Trait), c.stringConst(impl.TypeName)
		ini.call("void", "@rt_impl", fmt.Sprintf("ptr %s, ptr %s, ptr null, i64 0", t, ty))
		for _, d := range impl.Defs {
			v := c.globalFunction(d, sc, ini)
			ini.call("void", "@rt_impl", fmt.Sprintf("ptr %s, ptr %s, ptr %s, i64 %s", t, ty, c.stringConst(d.Name), v))
		}
	}
	return sc
}

// exportCodes は外部に出す関数の C の型 → rt_export に渡す型の字
// (y・L・D・S は番地と長さの2つで渡す。値なら長さを書く所の番地を最後の引数で受け取る。h は中を見ない手札、#208 段階3)
var exportCodes = map[string]string{"i64": "l", "i32": "i", "f64": "d", "f32": "f", "bool": "b", "str": "s", "ptr": "p", "void": "v",
	"bytes": "y", "list_i64": "L", "list_f64": "D", "list_str": "S", "val": "h"}

// exportSeq は番地と長さの2つで渡す型か
func exportSeq(t string) bool {
	return t == "bytes" || strings.HasPrefix(t, "list_")
}

// exportWrappers は「以下は外部に出す関数です」の関数を、C の呼び出し規約の関数として出す(#208)。
// 引数を i64 の並びに置いて rt_export に渡し、実行時ライブラリが値に直して呼ぶ(初期化・スレッド・エラーもそこで扱う)
func (c *Compiler) exportWrappers(program []Node, sc *scope) {
	for _, s := range program {
		e, ok := s.(*Export)
		if !ok {
			continue
		}
		b := sc.vars[e.Name]
		n := len(e.Params)
		var params []string
		codes := ""
		slots := 0
		for k, t := range e.Params {
			if exportSeq(t) {
				params = append(params, fmt.Sprintf("ptr %%a%d, i64 %%n%d", k, k))
				slots += 2
			} else {
				params = append(params, fmt.Sprintf("%s %%a%d", ffiIR[t], k))
				slots++
			}
			codes += exportCodes[t]
		}
		if exportSeq(e.Result) {
			params = append(params, "ptr %outlen")
			slots++
		}
		codes += exportCodes[e.Result]
		if e.Action {
			codes += "!"
		}
		c.exports = append(c.exports, e.Symbol+" "+codes+" "+e.Name)
		ret := "ptr"
		if !exportSeq(e.Result) {
			ret = ffiIR[e.Result]
		}
		lines := []string{fmt.Sprintf("define %s @%s(%s) {", ret, e.Symbol, strings.Join(params, ", ")), "entry:"}
		if slots == 0 {
			slots = 1
		}
		lines = append(lines, fmt.Sprintf("  %%s = alloca [%d x i64]", slots))
		j := 0
		for k, t := range e.Params {
			p := fmt.Sprintf("%%p%d", k)
			lines = append(lines, fmt.Sprintf("  %s = getelementptr [%d x i64], ptr %%s, i64 0, i64 %d", p, slots, j))
			j++
			switch {
			case exportSeq(t):
				q := fmt.Sprintf("%%q%d", k)
				lines = append(lines, fmt.Sprintf("  store ptr %%a%d, ptr %s", k, p),
					fmt.Sprintf("  %s = getelementptr [%d x i64], ptr %%s, i64 0, i64 %d", q, slots, j),
					fmt.Sprintf("  store i64 %%n%d, ptr %s", k, q))
				j++
			case t == "i64":
				lines = append(lines, fmt.Sprintf("  store i64 %%a%d, ptr %s", k, p))
			case t == "i32" || t == "bool":
				lines = append(lines, fmt.Sprintf("  %%x%d = sext i32 %%a%d to i64", k, k), fmt.Sprintf("  store i64 %%x%d, ptr %s", k, p))
			case t == "f64":
				lines = append(lines, fmt.Sprintf("  store double %%a%d, ptr %s", k, p))
			case t == "f32":
				lines = append(lines, fmt.Sprintf("  %%x%d = fpext float %%a%d to double", k, k), fmt.Sprintf("  store double %%x%d, ptr %s", k, p))
			default: // str・ptr
				lines = append(lines, fmt.Sprintf("  store ptr %%a%d, ptr %s", k, p))
			}
		}
		if exportSeq(e.Result) {
			lines = append(lines, fmt.Sprintf("  %%po = getelementptr [%d x i64], ptr %%s, i64 0, i64 %d", slots, j),
				"  store ptr %outlen, ptr %po")
		}
		lines = append(lines, fmt.Sprintf("  %%r = call i64 @rt_export(ptr %s, i32 %d, ptr %s, ptr %%s, ptr %s, i32 %d)",
			b.g, n, c.stringConst(codes), c.stringConst(e.Name), posOf(e.Line)))
		switch e.Result {
		case "void":
			lines = append(lines, "  ret void")
		case "i64":
			lines = append(lines, "  ret i64 %r")
		case "i32", "bool":
			lines = append(lines, "  %v = trunc i64 %r to i32", "  ret i32 %v")
		case "f64":
			lines = append(lines, "  %v = bitcast i64 %r to double", "  ret double %v")
		case "f32":
			lines = append(lines, "  %d = bitcast i64 %r to double", "  %v = fptrunc double %d to float", "  ret float %v")
		default:
			lines = append(lines, "  %v = inttoptr i64 %r to ptr", "  ret ptr %v")
		}
		c.functions = append(c.functions, strings.Join(lines, "\n")+"\n}")
	}
}

func (c *Compiler) globalFunction(d *Define, sc *scope, ini *fnGen) string {
	info := c.newInfo(d.Name, d.Params)
	c.genFunction(d.Name, d.Params, exprBody{d.Body}, sc, nil, info, true)
	return c.makeFnValue(info, ini, "null")
}
