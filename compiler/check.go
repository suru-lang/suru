// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 型の検査の本体(Checker・定義の型・解く順)。Python 版の相手は suru_lang/check.py。

import (
	"fmt"
	"sort"
	"strings"
)

type Checker struct {
	monoNames   map[string]bool // 今推論している定義の名前(引数と区別する)
	ctx         *ParseContext
	shapes      *Shapes
	instances   []*TCon
	traits      map[string]*traitInfo
	methodTrait map[string]string
	impls       map[[2]string]map[string]bool
	showImpls   map[string]bool
	aliases     map[string][]string
	pending     []*Constraint
	line        Pos
	env         *TEnv
	base        *TEnv
	checked     map[string]*TEnv
	// エディター向け(Analyze): 名前を使ったところと定義したところの型を覚える
	record bool
	file   string // 調べている読み込んだファイル(本体なら "")
	uses   []Use
	// 「した 中身」の失敗を返す先(一番内側が最後)
	exits []*exitCtx
	// 一番外で見つけた間違い(#262)
	errors []*SuruError
}

// exitCtx は「した 中身」の失敗を返す先: kind は 関数(t は値の型)・手順(t は結果の型)・なし
type exitCtx struct {
	kind string
	t    Type
	used bool
}

func newChecker(ctx *ParseContext, shapes *Shapes) *Checker {
	ts.deferred = nil
	return &Checker{ctx: ctx, shapes: shapes, traits: map[string]*traitInfo{}, methodTrait: map[string]string{},
		impls: map[[2]string]map[string]bool{}, showImpls: map[string]bool{}, aliases: map[string][]string{},
		env: newTEnv(nil)}
}

func (c *Checker) errorAt(line Pos, msg string) *SuruError {
	if line.Line == 0 {
		line = c.line
	}
	return &SuruError{Message: msg, Line: line}
}

func (c *Checker) fail(line Pos, msg string) { panic(c.errorAt(line, msg)) }

// catchMismatch は f の中の型の不一致を返す(Restart や SuruError はそのまま)
func catchMismatch(f func()) (m *mismatch) {
	defer func() {
		if r := recover(); r != nil {
			if mm, ok := r.(*mismatch); ok {
				m = mm
				return
			}
			panic(r)
		}
	}()
	f()
	return nil
}

func (c *Checker) unify(a, b Type) {
	m := catchMismatch(func() { unify(a, b) })
	if m == nil {
		return
	}
	if m.occurs && c.shapes.findRecursion(m.v, m.t) {
		panic(restart{})
	}
	panic(&mismatch{particle: m.particle})
}

func (c *Checker) unifyOr(a, b Type, line Pos, message func(sa, sb string) string) {
	if m := catchMismatch(func() { c.unify(a, b) }); m != nil {
		s := show(a, b)
		note := ""
		if m.particle {
			note = "(受け取る関数は、助詞を付けて呼ばれるので、残りの引数の助詞もそろえてください)"
		}
		c.fail(line, message(s[0], s[1])+note)
	}
}

func (c *Checker) expect(actual, expected Type, line Pos, what string) {
	c.unifyOr(actual, expected, line, func(sa, sb string) string {
		return what + "には" + sb + "が必要ですが、" + sa + "になっています"
	})
}

// --- プログラム ---

func (c *Checker) checkProgram(program []Node) {
	c.base = newTEnv(nil)
	c.checked = map[string]*TEnv{}
	// lib/ のファイルそのものを調べるときは、そのファイルの組み込みも見える
	var prims map[string]any
	if bs := mainLibPrimitives(c.ctx.Path); bs != nil {
		prims = map[string]any{}
		for _, b := range bs {
			prims[b.Name] = &PrimRef{b.Name}
		}
	}
	// 一番外の定義と文で見つけた間違いは、ここに集めて最後にまとめて出す(互いに関係しないものを一度に。#262)
	c.errors = nil
	env := c.checkUnitTop(program, prims, true)
	for _, s := range program {
		if _, ok := s.(*Define); ok || isTopLevelOnly(s) {
			continue
		}
		c.line = firstLine(s)
		c.attemptTop(func() {
			c.infer(s, env)
			c.solve(env)
		})
	}
	c.attemptTop(func() { c.solve(env) })
	if len(c.errors) > 0 {
		panic(c.collected())
	}
}

// maxErrors は型の検査で一度に出す間違いの数の上限(#262)
const maxErrors = 20

// attemptTop は f を行い、間違いがあれば覚えて true を返す。その間に足した型の条件は捨て(後の間違いの元にしないため)、
// 途中で止まった「した 中身」の行き先などは戻す
func (c *Checker) attemptTop(f func()) bool {
	before := map[*Constraint]bool{}
	for _, k := range c.pending {
		before[k] = true
	}
	exits, mono := len(c.exits), c.monoNames
	err := try(f)
	if err == nil {
		return false
	}
	c.exits, c.monoNames = c.exits[:exits], mono
	var rest []*Constraint
	for _, k := range c.pending {
		if before[k] {
			rest = append(rest, k)
		}
	}
	c.pending = rest
	c.noteError(err)
	return true
}

// noteError は見つけた間違いを覚える。同じ行の同じ間違いは1つにし、多すぎるときは maxErrors で打ち切る
func (c *Checker) noteError(err *SuruError) {
	for _, e := range c.errors {
		if e.Line == err.Line && e.Message == err.Message {
			return
		}
	}
	c.errors = append(c.errors, err)
	if len(c.errors) >= maxErrors {
		panic(c.collected())
	}
}

// collected は集めた間違いの最初のものに、残りを Others として付けたもの
func (c *Checker) collected() *SuruError {
	first := c.errors[0]
	first.Others = append([]*SuruError{}, c.errors[1:]...)
	return first
}

func (c *Checker) checkUnit(program []Node, prims map[string]any) *TEnv {
	return c.checkUnitTop(program, prims, false)
}

// checkUnitTop は checkUnit と同じ。top(調べるファイルそのもの)なら、間違いのあった定義を飛ばして続ける
func (c *Checker) checkUnitTop(program []Node, prims map[string]any, top bool) *TEnv {
	local := newTEnv(c.base)
	for k, v := range prims {
		local.set(k, v)
	}
	for _, s := range program {
		if imp, ok := s.(*Import); ok {
			sc := c.checkModule(imp.Module, imp.Line)
			for name := range imp.Module.Private {
				if local.hidden == nil {
					local.hidden = map[string]string{}
				}
				local.hidden[imp.Module.Name+ModuleSep+name] = imp.Module.Name
				if imp.Open {
					local.hidden[name] = imp.Module.Name
				}
			}
			for name, v := range exportedVars(sc) {
				if !strings.HasPrefix(name, "\x00") && !strings.Contains(name, ModuleSep) && !imp.Module.Private[name] {
					local.set(imp.Module.Name+ModuleSep+name, v)
					if imp.Open {
						local.set(name, v)
					}
				}
			}
		}
	}
	var defs []*Define
	for _, s := range program {
		if d, ok := s.(*Define); ok {
			defs = append(defs, d)
		}
	}
	for _, s := range program {
		decl, ok := s.(*TraitDecl)
		if !ok {
			continue
		}
		info := &traitInfo{defaults: map[string]bool{}}
		set := func(name string, params []Param) {
			for i := range info.methods {
				if info.methods[i].Name == name {
					info.methods[i].Params = params
					return
				}
			}
			info.methods = append(info.methods, Sig{name, params})
		}
		for _, sg := range decl.Sigs {
			set(sg.Name, sg.Params)
		}
		for _, d := range decl.Defaults {
			set(d.Name, d.Params)
			info.defaults[d.Name] = true
		}
		c.traits[decl.Name] = info
		for _, m := range info.methods {
			c.methodTrait[m.Name] = decl.Name
		}
		for _, d := range decl.Defaults {
			defs = append(defs, renamed(d, implKey(decl.Name, "", d.Name)))
		}
	}
	for _, s := range program {
		impl, ok := s.(*TraitImpl)
		if !ok {
			continue
		}
		names := map[string]bool{}
		for _, d := range impl.Defs {
			names[d.Name] = true
		}
		c.impls[[2]string{impl.Trait, impl.TypeName}] = names
		for _, d := range impl.Defs {
			key := implKey(impl.Trait, impl.TypeName, d.Name)
			if impl.Trait == Showable {
				c.showImpls[key] = true
			}
			defs = append(defs, renamed(d, key))
		}
	}
	for _, d := range defs {
		if strings.HasPrefix(d.Name, "\x00") {
			k := displayName(d.Name)
			c.aliases[k] = append(c.aliases[k], d.Name)
		}
	}
	sigs := c.collectSigs(program, defs)
	sc := c.inferDefsTop(defs, local, sigs, top)
	for name, v := range sc.vars {
		if strings.HasPrefix(name, "\x00") {
			c.base.set(name, v)
		}
	}
	return sc
}

func (c *Checker) checkModule(m *Module, line Pos) *TEnv {
	if sc, ok := c.checked[m.Path]; ok {
		return sc
	}
	var sc *TEnv
	err := try(func() {
		var prims map[string]any
		if bs := mainLibPrimitives(m.Path); bs != nil {
			prims = map[string]any{}
			for _, b := range bs {
				prims[b.Name] = &PrimRef{b.Name}
			}
		}
		savedFile := c.file
		c.file = m.Path
		defer func() { c.file = savedFile }()
		sc = c.checkUnit(m.Program, prims)
		c.checked[m.Path] = sc
		for n, v := range prims {
			if _, ok := sc.vars[n]; !ok {
				sc.set(n, v)
			}
		}
		c.solve(sc)
	})
	if err != nil {
		panic(moduleError(err, m.Name, m.Path, line))
	}
	return sc
}

func renamed(d *Define, name string) *Define {
	return &Define{name, d.Params, d.Body, d.IsFunction, d.Line, d.Test, d.Example}
}

func (c *Checker) inst(v any, line Pos, name string) Type {
	s, ok := v.(*Scheme)
	if !ok {
		return v.(Type)
	}
	start := len(c.pending)
	t := s.instantiate(&c.pending)
	if line.Line != 0 {
		for _, k := range c.pending[start:] {
			k.Line = line
			if len(k.Kinds) > 0 && name != "" && !strings.Contains(k.Message, "に渡した値: ") {
				k.Message = "「" + displayName(name) + "」に渡した値: " + k.Message
			}
		}
	}
	return t
}

func (c *Checker) inferDefs(defs []*Define, env *TEnv, sigs map[string]*TypeSig) *TEnv {
	return c.inferDefsTop(defs, env, sigs, false)
}

// inferDefsTop は inferDefs と同じ。top(調べるファイルそのものの一番外)なら、間違いのあった定義(互いに呼び合う組)は
// どんな型にもなる名前にして続ける(使うところで同じ間違いを重ねて出さないため。#262)
func (c *Checker) inferDefsTop(defs []*Define, env *TEnv, sigs map[string]*TypeSig, top bool) *TEnv {
	scope := newTEnv(env)
	for _, comp := range sccs(defs, c.aliases) {
		if !top {
			c.inferComp(comp, scope, sigs)
			continue
		}
		if c.attemptTop(func() { c.inferComp(comp, scope, sigs) }) {
			for _, d := range comp {
				a := newTVar()
				a.gen = true
				scope.set(d.Name, &Scheme{[]*TVar{a}, a, nil})
			}
		}
	}
	return scope
}

// inferComp は互いに呼び合う定義の組を推論して、scope に多相な型を付ける
func (c *Checker) inferComp(comp []*Define, scope *TEnv, sigs map[string]*TypeSig) {
	mono := map[string]*TVar{}
	savedMono := c.monoNames
	c.monoNames = map[string]bool{}
	for k := range savedMono {
		c.monoNames[k] = true
	}
	for _, d := range comp {
		mono[d.Name] = newTVar()
		c.monoNames[d.Name] = true
	}
	inner := newTEnv(scope)
	for k, v := range mono {
		inner.set(k, v)
	}
	type decl struct {
		t     Type
		tvars *tvarMap
	}
	declared := map[string]decl{}
	var declOrder []string
	for _, d := range comp {
		if sg, ok := sigs[d.Name]; ok {
			t, tv := c.declaredType(sg)
			declared[d.Name] = decl{t, tv}
			declOrder = append(declOrder, d.Name)
		}
	}
	for _, name := range declOrder {
		if !sigs[name].HasParams {
			c.unify(mono[name], declared[name].t)
		}
	}
	type head struct {
		local *TEnv
		t     *TFun
	}
	heads := map[string]head{}
	for _, d := range comp {
		if d.IsFunction {
			var want Type
			if dt, ok := declared[d.Name]; ok {
				want = dt.t
			}
			l, t := c.functionHead(d, inner, mono[d.Name], want)
			heads[d.Name] = head{l, t}
		}
	}
	for _, name := range declOrder {
		if h, ok := heads[name]; ok {
			c.applySig(sigs[name], declared[name].t.(*TFun), h.t)
		}
	}
	for _, d := range comp {
		c.line = d.Line
		var hp *head
		if h, ok := heads[d.Name]; ok {
			hp = &h
		}
		var t Type
		if hp != nil {
			t = c.inferDefine(d, inner, hp.local, hp.t, sigs[d.Name])
		} else {
			t = c.inferDefine(d, inner, nil, nil, sigs[d.Name])
		}
		_, isDecl := declared[d.Name]
		dd := d
		if isDecl && !d.IsFunction {
			c.unifyOr(mono[d.Name], t, d.Line, func(sa, sb string) string {
				return "「" + displayName(dd.Name) + "」は" + sa + "と宣言されていますが、" + sb + "になっています"
			})
		} else {
			c.unifyOr(mono[d.Name], t, d.Line, func(sa, sb string) string {
				return "「" + displayName(dd.Name) + "」の型が合いません(" + sa + " と " + sb + ")"
			})
		}
	}
	c.solve(inner)
	c.monoNames = savedMono
	for _, name := range declOrder {
		c.checkRigid(sigs[name], declared[name].tvars)
	}
	for _, d := range comp {
		c.note(d.Line, d.Name, mono[d.Name], true)
	}
	outerFree := scope.freeVars()
	taken := map[*Constraint]bool{}
	for _, d := range comp {
		t := mono[d.Name]
		quantified := newVarSet()
		for _, v := range ftv(t, nil).order {
			if !outerFree.has(v) {
				quantified.add(v)
			}
		}
		var mine []*Constraint
		for {
			mine = nil
			for _, k := range c.pending {
				tv := k.typeVars()
				for _, v := range tv.order {
					if quantified.has(v) {
						mine = append(mine, k)
						break
					}
				}
			}
			more := newVarSet()
			for _, k := range mine {
				for _, v := range k.typeVars().order {
					if !outerFree.has(v) && !quantified.has(v) {
						more.add(v)
					}
				}
			}
			if more.len() == 0 {
				break
			}
			for _, v := range more.order {
				quantified.add(v)
			}
		}
		for _, k := range mine {
			taken[k] = true
		}
		for _, v := range quantified.order {
			v.gen = true
		}
		scope.set(d.Name, &Scheme{append([]*TVar{}, quantified.order...), t, mine})
	}
	var rest []*Constraint
	for _, k := range c.pending {
		if !taken[k] {
			rest = append(rest, k)
		}
	}
	c.pending = rest
}

// --- 型の条件 ---

func (c *Checker) removePending(k *Constraint) bool {
	for i, x := range c.pending {
		if x == k {
			c.pending = append(c.pending[:i:i], c.pending[i+1:]...)
			return true
		}
	}
	return false
}

func (c *Checker) inPending(k *Constraint) bool {
	for _, x := range c.pending {
		if x == k {
			return true
		}
	}
	return false
}

func (c *Checker) solve(env *TEnv) {
	progress := true
	for progress {
		progress = false
		snapshot := append([]*Constraint{}, c.pending...)
		for _, k := range snapshot {
			r := prune(k.T)
			if v, ok := r.(*TVar); ok && !(k.Op != "" && v.Pure) {
				continue
			}
			if !c.inPending(k) {
				continue
			}
			c.removePending(k)
			if c.discharge(k, env) {
				progress = true
			} else {
				c.pending = append(c.pending, k)
			}
		}
		items := append([]pureDeferred{}, ts.deferred...)
		for _, item := range items {
			if c.coercePure(item.c, item.t, env) {
				for i, x := range ts.deferred {
					if x == item {
						ts.deferred = append(ts.deferred[:i:i], ts.deferred[i+1:]...)
						break
					}
				}
				progress = true
			}
		}
	}
}

// --- 型の宣言 ---

func (c *Checker) collectSigs(program []Node, defs []*Define) map[string]*TypeSig {
	names := map[string]*Define{}
	for _, d := range defs {
		names[d.Name] = d
	}
	sigs := map[string]*TypeSig{}
	for _, s := range program {
		sg, ok := s.(*TypeSig)
		if !ok {
			continue
		}
		if _, ok := sigs[sg.Name]; ok {
			c.fail(sg.Line, "「"+sg.Name+"」の型が2回宣言されています")
		}
		if _, ok := c.methodTrait[sg.Name]; ok {
			c.fail(sg.Line, "「"+sg.Name+"」は性質の関数なので、型は性質の宣言で決まります")
		}
		d, ok := names[sg.Name]
		if !ok {
			c.fail(sg.Line, "「"+sg.Name+"」の型を宣言していますが、一番外にその定義がありません")
		}
		if sg.HasParams != d.IsFunction {
			what := "値"
			if d.IsFunction {
				what = "関数"
			}
			c.fail(sg.Line, "「"+sg.Name+"」は"+what+"なので、型の宣言の書き方が違います")
		}
		if sg.HasParams {
			want := sortedParts(paramParts(d.Params))
			var gp []string
			for _, p := range sg.Params {
				gp = append(gp, p.Part)
			}
			got := sortedParts(gp)
			if !eqStrings(want, got) {
				g, w := joinDot(got), joinDot(want)
				if g == "" {
					g = "なし"
				}
				if w == "" {
					w = "なし"
				}
				c.fail(sg.Line, "「"+sg.Name+"」の型の宣言の助詞("+g+")が定義の助詞("+w+")と違います")
			}
		}
		sigs[sg.Name] = sg
	}
	return sigs
}

type tvarMap struct {
	m     map[string]*TVar
	order []string
	bound map[string]Type // 決まった型にする 甲・乙 …(フィールドの型を書いた型の、型の引数)
}

func (t *tvarMap) get(name string) *TVar {
	if v, ok := t.m[name]; ok {
		return v
	}
	v := newTVar()
	t.m[name] = v
	t.order = append(t.order, name)
	return v
}

func (c *Checker) declaredType(sg *TypeSig) (Type, *tvarMap) {
	tvars := &tvarMap{m: map[string]*TVar{}}
	result := c.typeOf(sg.Result, tvars, sg.Line)
	if !sg.HasParams {
		return result, tvars
	}
	var ps []TParam
	for _, p := range sg.Params {
		ps = append(ps, TParam{p.Part, c.typeOf(p.Type, tvars, sg.Line)})
	}
	return &TFun{Params: ps, Result: result}, tvars
}

func (c *Checker) typeOf(te Node, tvars *tvarMap, line Pos) Type {
	return c.typeOfOwn(te, tvars, line, "", nil)
}

// typeOfOwn は型の書き方から型を作る。ownName・own はフィールドの型の中の、その型自身(型名とその型の値の型)
func (c *Checker) typeOfOwn(te Node, tvars *tvarMap, line Pos, ownName string, own Type) Type {
	switch x := te.(type) {
	case *TypeVarName:
		if b, ok := tvars.bound[x.Name]; ok {
			return b
		}
		return tvars.get(x.Name)
	case *TypeFun:
		var ps []TParam
		for _, p := range x.Params {
			ps = append(ps, TParam{p.Part, c.typeOfOwn(p.Type, tvars, line, ownName, own)})
		}
		return &TFun{Params: ps, Result: c.typeOfOwn(x.Result, tvars, line, ownName, own), Real: true}
	}
	tn := te.(*TypeName)
	if own != nil && tn.Name == ownName && len(tn.Args) == 0 {
		return own // 「左 は 木」: 同じ型の引数の、その型自身
	}
	var args []Type
	for _, a := range tn.Args {
		args = append(args, c.typeOfOwn(a, tvars, line, ownName, own))
	}
	if tn.Name == TupleType {
		return &TCon{Name: TupleType, Args: args}
	}
	if numAliases[tn.Name] {
		return NUM
	}
	if basicTypes[tn.Name] {
		return &TCon{Name: tn.Name}
	}
	if monadTypes[tn.Name] {
		return &TCon{tn.Name, []Type{args[0]}}
	}
	if tn.Name == CShapeType {
		return &TCon{CShapeType, []Type{args[0]}}
	}
	if _, ok := c.shapes.keys[tn.Name]; !ok {
		return newTVar()
	}
	inst := c.freshType(tn.Name)
	var keys []fieldKey
	for _, k := range c.shapes.keys[tn.Name] {
		if _, ok := c.shapes.recursive[k]; !ok {
			keys = append(keys, k)
		}
	}
	if len(args) > len(keys) {
		if vs, ok := c.shapes.declaredVars[tn.Name]; ok {
			names := joinDot(vs)
			if len(vs) == 0 {
				names = "甲・乙 …"
			}
			c.fail(line, fmt.Sprintf("「%s」がとる型の引数は%d個です(フィールドの型に書いた%s)", tn.Name, len(keys), names))
		}
		var fs []string
		for _, k := range keys {
			fs = append(fs, k.F)
		}
		c.fail(line, fmt.Sprintf("「%s」がとる型の引数は%d個です(フィールド: %s)", tn.Name, len(keys), joinDot(fs)))
	}
	for i, a := range args {
		if i >= len(keys) {
			break
		}
		k := keys[i]
		c.unifyOr(c.fieldType(inst, k, nil), a, line, func(sa, sb string) string {
			return "「" + tn.Name + "」の「" + strings.TrimLeft(k.F, tvarKey) + "」は" + sa + "なので、" + sb + "にはできません"
		})
	}
	return inst
}

func (c *Checker) applySig(sg *TypeSig, declared *TFun, head *TFun) {
	params := map[string]Type{}
	for _, p := range head.Params {
		params[p.Part] = p.T
	}
	for _, p := range declared.Params {
		part := p.Part
		c.unifyOr(params[p.Part], p.T, sg.Line, func(sa, sb string) string {
			return "「" + sg.Name + "」の「" + part + "」は" + sb + "と宣言されていますが、定義では" + sa + "です"
		})
	}
	c.unifyOr(head.Result, declared.Result, sg.Line, func(sa, sb string) string {
		return "「" + sg.Name + "」の値は" + sb + "と宣言されていますが、定義では" + sa + "です"
	})
}

func (c *Checker) checkRigid(sg *TypeSig, tvars *tvarMap) {
	seen := map[*TVar]string{}
	for _, name := range tvars.order {
		r := prune(tvars.m[name])
		rv, ok := r.(*TVar)
		if !ok || rv.Pure {
			c.fail(sg.Line, "「"+sg.Name+"」の型の宣言の「"+name+"」は、定義では"+show1(r)+"に決まります(どんな型でもよいときだけ甲・乙 … を使います)")
		}
		if prev, ok := seen[rv]; ok {
			c.fail(sg.Line, "「"+sg.Name+"」の型の宣言の「"+prev+"」と「"+name+"」は、定義では同じ型になります")
		}
		seen[rv] = name
	}
}

func (c *Checker) functionHead(d *Define, env *TEnv, mono Type, declared Type) (*TEnv, *TFun) {
	local := newTEnv(env)
	want := map[string]Type{}
	if f, ok := declared.(*TFun); ok {
		for _, p := range f.Params {
			want[p.Part] = p.T
		}
	}
	var params []TParam
	for _, p := range d.Params {
		params = append(params, TParam{p.Part, c.bindParam(p, local, want[p.Part])})
	}
	t := &TFun{Params: params, Result: newTVar(), Real: true}
	if mono != nil {
		c.unify(mono, t)
	}
	return local, t
}

func (c *Checker) inferDefine(d *Define, env *TEnv, local *TEnv, t *TFun, sg *TypeSig) Type {
	if !d.IsFunction {
		return c.infer(d.Body, env)
	}
	if t == nil {
		local, t = c.functionHead(d, env, nil, nil)
	}
	c.exits = append(c.exits, &exitCtx{kind: "関数", t: t.Result})
	result := c.infer(d.Body, local)
	c.exits = c.exits[:len(c.exits)-1]
	if sg != nil {
		c.unifyOr(t.Result, result, d.Line, func(sa, sb string) string {
			return "「" + displayName(d.Name) + "」の値は" + sa + "と宣言されていますが、" + sb + "になっています"
		})
	}
	c.unifyOr(t.Result, result, d.Line, func(sa, sb string) string {
		return "「" + displayName(d.Name) + "」の値の型が合いません(" + sa + " と " + sb + ")"
	})
	if c.showImpls[d.Name] {
		c.expect(result, STR, d.Line, "「"+ToString+"」の値")
	}
	if isPredicate(d.Name) {
		c.expect(result, BOOL, d.Line, "述語「"+d.Name+"」の値")
	}
	return &TFun{Params: t.Params, Result: result, Real: true}
}

// bindParam は関数の引数(「a」か「a と b」)に型を付ける。
// 「a と b」の型が「文字列 と JSON」と宣言されていれば、a・b に別々の型を付ける
func (c *Checker) bindParam(p Param, env *TEnv, declared Type) Type {
	if !p.List {
		t := newTVar()
		env.set(p.Name, t)
		return t
	}
	if d, ok := declaredTuple(declared); ok && len(d.Args) == len(p.Names) {
		items := make([]Type, len(p.Names))
		for k, n := range p.Names {
			items[k] = newTVar()
			env.set(n, items[k])
		}
		return &TCon{Name: TupleType, Args: items}
	}
	elem := newTVar()
	for _, n := range p.Names {
		env.set(n, elem)
	}
	return lst(elem)
}

// --- 入口 ---

// TypeCheck は型を調べる。間違いがあれば *SuruError で panic する
func TypeCheck(program []Node, ctx *ParseContext) {
	if err := typeCheck(program, ctx, false, nil); err != nil {
		panic(err)
	}
}

// typeCheck は型を調べて、最初の間違いを返す。done があれば、最後に使った検査器を渡す
// (型の表示が ts.usual に左右されるので、片付ける前に呼ぶ)
func typeCheck(program []Node, ctx *ParseContext, record bool, done func(*Checker)) *SuruError {
	shapes := newShapes(ctx)
	attempt := func() (*SuruError, *Checker) {
		var checker *Checker
		for n := 0; n < 100; n++ {
			checker = newChecker(ctx, shapes)
			checker.record = record
			restarted := false
			var serr *SuruError
			func() {
				defer func() {
					if r := recover(); r != nil {
						switch x := r.(type) {
						case restart:
							restarted = true
						case *SuruError:
							serr = x
						default:
							panic(r)
						}
					}
				}()
				checker.checkProgram(program)
			}()
			if restarted {
				continue
			}
			return serr, checker
		}
		return nil, checker
	}
	ts.usual = map[string][]Type{}
	first, checker := attempt()
	if first == nil {
		if done != nil {
			done(checker)
		}
		return nil
	}
	if shapes.learnUsual(checker.instances) {
		second, checker2 := attempt()
		if done != nil {
			done(checker2)
		}
		ts.usual = map[string][]Type{}
		if second != nil {
			return second
		}
		return first
	}
	if done != nil {
		done(checker)
	}
	return first
}

var _ = sort.Strings
