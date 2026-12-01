// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

import (
	"fmt"
	"path/filepath"
	"sort"
	"strings"
)

// --- 型の検査(suru_check.py と同じ) ---

func implKey(trait, typeName, method string) string {
	return "\x00" + trait + "\x00" + typeName + "\x00" + method
}

func displayName(name string) string {
	i := strings.LastIndex(name, "\x00")
	return name[i+1:]
}

// isTupleOf は t が n 個の要素の「と」の型(要素ごとに型の決まったリスト)か
func isTupleOf(t Type, n int) bool {
	r, ok := prune(t).(*TCon)
	return ok && r.Name == TupleType && len(r.Args) == n
}

func isAction(t Type) bool {
	r := prune(t)
	if v, ok := r.(*TVar); ok {
		return v.Pure
	}
	c, ok := r.(*TCon)
	return ok && c.Name == "動作"
}

func pruneIsRecord(t Type) bool {
	r := prune(t)
	c, ok := r.(*TCon)
	if !ok {
		return false
	}
	switch c.Name {
	case "数", "文字列", "真偽", "リスト", "動作", "番地", "バイト列", CShapeType:
		return false
	}
	return true
}

// --- 依存関係 ---

func referencedNames(node Node, out *orderedSet) {
	if node == nil {
		return
	}
	switch n := node.(type) {
	case *Var:
		out.add(n.Name)
	case *Call:
		out.add(n.Name)
	case *Ref:
		out.add(n.Name)
	}
	switch n := node.(type) {
	case *Do, *Chain, *Run:
		out.add(BindName)
		out.add(UnitName)
	case *Field:
		if n.Name == Result {
			out.add(MapName)
			out.add(BindName)
			out.add(UnitName)
		}
	}
	for _, c := range node.Children() {
		referencedNames(c, out)
	}
}

type orderedSet struct {
	m     map[string]bool
	order []string
}

func newOrderedSet() *orderedSet { return &orderedSet{m: map[string]bool{}} }
func (s *orderedSet) add(x string) {
	if !s.m[x] {
		s.m[x] = true
		s.order = append(s.order, x)
	}
}

func sccs(defs []*Define, aliases map[string][]string) [][]*Define {
	names := map[string]*Define{}
	for _, d := range defs {
		names[d.Name] = d
	}
	graph := map[string][]string{}
	for _, d := range defs {
		rs := newOrderedSet()
		refs := newOrderedSet()
		referencedNames(d.Body, rs)
		for _, n := range rs.order {
			refs.add(n)
			for _, a := range aliases[n] {
				refs.add(a)
			}
		}
		var g []string
		for _, n := range refs.order {
			if _, ok := names[n]; ok {
				g = append(g, n)
			}
		}
		graph[d.Name] = g
	}
	index := map[string]int{}
	low := map[string]int{}
	var stack []string
	on := map[string]bool{}
	var out [][]*Define
	counter := 0
	var visit func(v string)
	visit = func(v string) {
		index[v] = counter
		low[v] = counter
		counter++
		stack = append(stack, v)
		on[v] = true
		for _, w := range graph[v] {
			if _, ok := index[w]; !ok {
				visit(w)
				if low[w] < low[v] {
					low[v] = low[w]
				}
			} else if on[w] {
				if index[w] < low[v] {
					low[v] = index[w]
				}
			}
		}
		if low[v] == index[v] {
			var comp []*Define
			for {
				w := stack[len(stack)-1]
				stack = stack[:len(stack)-1]
				delete(on, w)
				comp = append(comp, names[w])
				if w == v {
					break
				}
			}
			out = append(out, comp)
		}
	}
	for _, d := range defs {
		if _, ok := index[d.Name]; !ok {
			visit(d.Name)
		}
	}
	return out
}

// --- 自分の型の形 ---

type fieldKey struct{ T, F string }

var selfType = &TCon{Name: "\x00自身"}

// tvarKey はフィールドの型を書いた型の、型の引数(甲・乙 …)の印
const tvarKey = "\x00"

type Shapes struct {
	keys      map[string][]fieldKey
	keyOrder  []string
	ph        map[fieldKey]*TVar
	phOrder   []fieldKey
	recursive map[fieldKey]Type
	// declared はフィールドの型を書いた型(「番号 は 数 で … の 組」)のフィールドの型の書き方。
	// この型の引数はフィールドではなく、書いた 甲・乙 …(出てきた順)で、keys には {型名, tvarKey + 甲} を置く
	declared     map[fieldKey]Node
	declaredVars map[string][]string
}

func newShapes(ctx *ParseContext) *Shapes {
	s := &Shapes{keys: map[string][]fieldKey{}, ph: map[fieldKey]*TVar{}, recursive: map[fieldKey]Type{},
		declared: map[fieldKey]Node{}, declaredVars: map[string][]string{}}
	for _, c := range ctx.Ctors.Keys() {
		info, _ := ctx.Ctors.Get(c)
		ks, ok := s.keys[info.Type]
		if !ok {
			s.keyOrder = append(s.keyOrder, info.Type)
		}
		if fts, has := ctx.FieldTypes[info.Type]; has {
			if !ok {
				var vs []string
				for _, ft := range fts {
					vs = typeVarNamesOf(ft.Type, vs)
				}
				s.declaredVars[info.Type] = vs
				ks = []fieldKey{}
				for _, v := range vs {
					ks = append(ks, fieldKey{info.Type, tvarKey + v})
				}
				for _, ft := range fts {
					s.declared[fieldKey{info.Type, ft.Name}] = ft.Type
				}
				s.keys[info.Type] = ks
			}
			continue
		}
		for _, f := range info.Fields {
			k := fieldKey{info.Type, f}
			found := false
			for _, x := range ks {
				if x == k {
					found = true
				}
			}
			if !found {
				ks = append(ks, k)
			}
		}
		s.keys[info.Type] = ks
	}
	for _, t := range s.keyOrder {
		for _, k := range s.keys[t] {
			s.ph[k] = newTVar()
			s.phOrder = append(s.phOrder, k)
		}
	}
	return s
}

// typeVarNamesOf は型の書き方 te の中の 甲・乙 … を、出てきた順に out に足す
func typeVarNamesOf(te Node, out []string) []string {
	switch x := te.(type) {
	case *TypeVarName:
		if !contains(out, x.Name) {
			out = append(out, x.Name)
		}
	case *TypeFun:
		for _, p := range x.Params {
			out = typeVarNamesOf(p.Type, out)
		}
		out = typeVarNamesOf(x.Result, out)
	case *TypeName:
		for _, a := range x.Args {
			out = typeVarNamesOf(a, out)
		}
	}
	return out
}

func (s *Shapes) params(tname string) []fieldKey {
	var out []fieldKey
	for _, k := range s.keys[tname] {
		if _, ok := s.recursive[k]; !ok {
			out = append(out, k)
		}
	}
	return out
}

func (s *Shapes) isUser(t Type) bool {
	c, ok := t.(*TCon)
	if !ok {
		return false
	}
	_, has := s.keys[c.Name]
	return has && len(c.Args) == len(s.params(c.Name))
}

func indexKey(ks []fieldKey, k fieldKey) int {
	for i, x := range ks {
		if x == k {
			return i
		}
	}
	return -1
}

func (s *Shapes) findRecursion(v *TVar, t Type) bool {
	for _, n := range typeNodes(t, nil) {
		if _, decl := s.declaredVars[n.Name]; !s.isUser(n) || decl {
			continue
		}
		ps := s.params(n.Name)
		for i, a := range n.Args {
			if !ftv(a, nil).has(v) {
				continue
			}
			mapping := map[*TVar]Type{}
			for j, b := range n.Args {
				rb := prune(b)
				if bv, ok := rb.(*TVar); ok && j != i && bv != v {
					mapping[bv] = s.ph[ps[j]]
				}
			}
			s.recursive[ps[i]] = template(a, n, v, t, mapping)
			// 同じ値のほかのフィールドに、そろえられる同じ型がもう入っていれば、それも自分自身を中に持つ
			// (やり直す回数を減らす。「木 の 木」のように型の引数が違う同じ型は入れ子の別の型なので除く)
			for j, b := range n.Args {
				if j == i {
					continue
				}
				for _, m := range typeNodes(b, nil) {
					if m.Name == n.Name && compatible(m, n) {
						s.recursive[ps[j]] = template(b, n, newTVar(), newTVar(), mapping)
						break
					}
				}
			}
			return true
		}
	}
	return false
}

// compatible は a と b をそろえられそうか(型変数は何にでもそろうとみなす。何も決めない)
func compatible(a, b Type) bool {
	a, b = prune(a), prune(b)
	if a == b {
		return true
	}
	if _, ok := a.(*TVar); ok {
		return true
	}
	if _, ok := b.(*TVar); ok {
		return true
	}
	if ac, ok := a.(*TCon); ok {
		bc, ok := b.(*TCon)
		if !ok || ac.Name != bc.Name || len(ac.Args) != len(bc.Args) {
			return false
		}
		for i := range ac.Args {
			if !compatible(ac.Args[i], bc.Args[i]) {
				return false
			}
		}
		return true
	}
	if af, ok := a.(*TFun); ok {
		bf, ok := b.(*TFun)
		if !ok || len(af.Params) != len(bf.Params) {
			return false
		}
		for i := range af.Params {
			if !compatible(af.Params[i].T, bf.Params[i].T) {
				return false
			}
		}
		return compatible(af.Result, bf.Result)
	}
	return false
}

func (s *Shapes) learnUsual(instances []*TCon) bool {
	found := false
	for _, tname := range s.keyOrder {
		ps := s.params(tname)
		var mine []*TCon
		for _, x := range instances {
			if x.Name == tname && len(x.Args) == len(ps) {
				mine = append(mine, x)
			}
		}
		usual := make([]Type, len(ps))
		for j := range ps {
			var tys []Type
			for _, x := range mine {
				tys = append(tys, prune(x.Args[j]))
			}
			ok := len(tys) > 0
			for _, x := range tys {
				if ftv(x, nil).len() > 0 {
					ok = false
				}
			}
			if ok {
				for _, x := range tys[1:] {
					if !teq(tys[0], x) {
						ok = false
					}
				}
			}
			if ok {
				usual[j] = substT(tys[0], map[*TVar]Type{})
				found = true
			}
		}
		ts.usual[tname] = usual
	}
	return found
}

func typeNodes(t Type, out []*TCon) []*TCon {
	t = prune(t)
	switch x := t.(type) {
	case *TCon:
		out = append(out, x)
		for _, a := range x.Args {
			out = typeNodes(a, out)
		}
	case *TFun:
		for _, p := range x.Params {
			out = typeNodes(p.T, out)
		}
		out = typeNodes(x.Result, out)
	}
	return out
}

func template(a Type, node *TCon, v *TVar, t Type, mapping map[*TVar]Type) Type {
	fresh := map[*TVar]Type{}
	seen := false
	var build func(x Type) Type
	build = func(x Type) Type {
		x = prune(x)
		if xc, ok := x.(*TCon); ok && (xc == node || xc.Name == node.Name) {
			// 同じ型は同じ型の引数で中に持つ(別の型の引数のまま覚えると、後でフィールドがまた再帰するものに
			// なって型の引数の数が変わったとき、そろわなくなる)
			return selfType
		}
		if xv, ok := x.(*TVar); ok && xv == v {
			if seen {
				return newTVar()
			}
			seen = true
			return build(t)
		}
		switch y := x.(type) {
		case *TVar:
			if m, ok := mapping[y]; ok {
				return m
			}
			if f, ok := fresh[y]; ok {
				return f
			}
			f := newTVar()
			fresh[y] = f
			return f
		case *TCon:
			if len(y.Args) == 0 {
				return y
			}
			args := make([]Type, len(y.Args))
			for i, b := range y.Args {
				args[i] = build(b)
			}
			return &TCon{y.Name, args}
		case *TFun:
			ps := make([]TParam, len(y.Params))
			for i, p := range y.Params {
				ps[i] = TParam{p.Part, build(p.T)}
			}
			return &TFun{Params: ps, Result: build(y.Result), Real: y.Real, Strict: y.Strict}
		}
		return x
	}
	return build(a)
}

func fill(t Type, mapping map[*TVar]Type, self Type) Type {
	if t == Type(selfType) {
		return self
	}
	switch x := t.(type) {
	case *TVar:
		if m, ok := mapping[x]; ok {
			return m
		}
		return x
	case *TCon:
		if len(x.Args) == 0 {
			return x
		}
		args := make([]Type, len(x.Args))
		for i, a := range x.Args {
			args[i] = fill(a, mapping, self)
		}
		return &TCon{x.Name, args}
	case *TFun:
		ps := make([]TParam, len(x.Params))
		for i, p := range x.Params {
			ps[i] = TParam{p.Part, fill(p.T, mapping, self)}
		}
		return &TFun{Params: ps, Result: fill(x.Result, mapping, self), Real: x.Real, Strict: x.Strict}
	}
	return t
}

// --- 検査 ---

type traitInfo struct {
	methods  []Sig // 名前 → 引数(宣言の順、既定の実装は後)
	defaults map[string]bool
}

func (t *traitInfo) method(name string) ([]Param, bool) {
	for _, s := range t.methods {
		if s.Name == name {
			return s.Params, true
		}
	}
	return nil, false
}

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

func (c *Checker) err(line Pos, msg string) *SuruError {
	if line.Line == 0 {
		line = c.line
	}
	return &SuruError{Message: msg, Line: line}
}

func (c *Checker) fail(line Pos, msg string) { panic(c.err(line, msg)) }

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

func (c *Checker) post(k *Constraint, env *TEnv) {
	c.pending = append(c.pending, k)
	c.solve(env)
}

func (c *Checker) implType(trait, tname, method string, env *TEnv) Type {
	v := env.lookup(implKey(trait, tname, method))
	if v == nil {
		return nil
	}
	return prune(c.inst(v, Pos{}, ""))
}

func (c *Checker) coercePure(cv Type, t *TCon, env *TEnv) bool {
	if !c.impls[[2]string{Monad, t.Name}][UnitName] {
		return true
	}
	impl := c.implType(Monad, t.Name, UnitName, env)
	if impl == nil {
		return false
	}
	if f, ok := impl.(*TFun); ok && len(f.Params) > 0 {
		// 多相にした後の型変数に触れるかもしれないので、環境の自由な型変数の覚えを捨てる
		ts.genEpoch++
		c.unifyOr(cv, f.Params[0].T, c.line, func(sa, sb string) string {
			return "「" + UnitName + "」(" + t.Name + "の実装)には" + sb + "が必要ですが、" + sa + "が渡されています"
		})
		c.unifyOr(t, f.Result, c.line, func(sa, sb string) string {
			return "「" + UnitName + "」の値の型が合いません(" + sa + " と " + sb + ")"
		})
	}
	return true
}

func (c *Checker) discharge(k *Constraint, env *TEnv) bool {
	if k.Op != "" {
		var result bool
		m := catchMismatch(func() {
			r := prune(k.T)
			switch k.Op {
			case "bind":
				result = c.onBind(r, k, env)
			case "map":
				result = c.onMap(r, k, env)
			case "wrap":
				result = c.onWrap(r, k, env)
			case "flatten":
				result = c.onFlatten(r, k, env)
			case "item":
				result = c.onItem(r, k, env)
			}
		})
		if m != nil {
			c.fail(k.Line, "動作の結果の型が合いません("+show1(k.T)+")")
		}
		return result
	}
	r := prune(k.T)
	name := "関数"
	if tc, ok := r.(*TCon); ok {
		name = tc.Name
	}
	if k.Trait == "" {
		if !contains(k.Kinds, name) {
			c.fail(k.Line, k.Message+"です("+show1(r)+"になっています)")
		}
		return true
	}
	methods, ok := c.impls[[2]string{k.Trait, name}]
	if !ok {
		c.fail(k.Line, show1(r)+"は性質「"+k.Trait+"」を持っていません(「"+k.Method+"」が使えません)")
	}
	var key string
	if methods[k.Method] {
		key = implKey(k.Trait, name, k.Method)
	} else if c.traits[k.Trait].defaults[k.Method] {
		key = implKey(k.Trait, "", k.Method)
	} else {
		return true
	}
	v := env.lookup(key)
	if v == nil {
		return false
	}
	impl := prune(c.inst(v, Pos{}, ""))
	f, ok := impl.(*TFun)
	if !ok {
		return true
	}
	params := map[string]Type{}
	for _, p := range f.Params {
		params[p.Part] = p.T
	}
	for _, p := range k.FType.Params {
		if pt, ok := params[p.Part]; ok {
			part := p.Part
			c.unifyOr(p.T, pt, k.Line, func(sa, sb string) string {
				return "「" + k.Method + "」(" + show1(r) + "の実装)の「" + part + "」には" + sb + "が必要ですが、" + sa + "が渡されています"
			})
		}
	}
	c.unifyOr(k.FType.Result, f.Result, k.Line, func(sa, sb string) string {
		return "「" + k.Method + "」(" + show1(r) + "の実装)の値の型が合いません(" + sb + " と " + sa + ")"
	})
	return true
}

func (c *Checker) traitFun(name string, line Pos) *TFun {
	trait := c.methodTrait[name]
	sig, _ := c.traits[trait].method(name)
	t := newTVar()
	dispatch := ""
	if len(sig) > 0 {
		dispatch = sig[0].Part
	}
	for _, p := range sig {
		if p.Part == WO {
			dispatch = WO
			break
		}
	}
	var params []TParam
	for _, p := range sig {
		if p.Part == dispatch {
			if !p.List {
				params = append(params, TParam{p.Part, t})
			} else {
				params = append(params, TParam{p.Part, lst(t)})
			}
		} else {
			params = append(params, TParam{p.Part, newTVar()})
		}
	}
	ftype := &TFun{Params: params, Result: newTVar()}
	if len(sig) > 0 {
		c.pending = append(c.pending, &Constraint{T: t, Line: line, Trait: trait, Method: name, FType: ftype})
	}
	return ftype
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

// --- 式 ---

func (c *Checker) infer(node Node, env *TEnv) Type {
	if l := lineOf(node); l.Line != 0 {
		c.line = l
	}
	switch n := node.(type) {
	case *Num:
		switch n.Value.Kind {
		case NBool:
			return BOOL
		case NEmpty:
			return lst(newTVar())
		}
		return NUM
	case *Str:
		return STR
	case *Var:
		t := c.inferVar(n, env)
		c.note(n.Line, n.Name, t, false)
		return t
	case *ListLit:
		var items []listItem
		for _, item := range n.Items {
			items = append(items, listItem{c.infer(item, env), firstLine(item)})
		}
		return c.listType(items)
	case *Prop:
		t := c.infer(n.Target, env)
		if n.Name == "長さ" {
			c.needKind(t, []string{"文字列", "リスト"}, n.Line, "「の 長さ」の前は文字列かリスト")
			return NUM
		}
		elem := newTVar()
		c.expect(t, lst(elem), n.Line, "「の "+n.Name+"」の前")
		if n.Name == "残り" {
			return lst(elem)
		}
		return elem
	case *Each:
		t := c.infer(n.Target, env)
		c.expect(t, lst(newTVar()), n.Line, "「の それぞれ」の前")
		return t
	case *Neg:
		c.expect(c.infer(n.Operand, env), NUM, c.line, "「-」の後")
		return NUM
	case *Not:
		c.expect(c.infer(n.Operand, env), BOOL, n.Line, "「でない」の前")
		return BOOL
	case *BinOp:
		return c.inferBinOp(n, env)
	case *If:
		line := firstLine(n)
		if line.Line == 0 {
			line = c.line
		}
		c.expect(c.infer(n.Cond, env), BOOL, line, "「もし」の条件")
		a := c.infer(n.Then, env)
		b := c.infer(n.Other, env)
		ol := firstLine(n.Other)
		if ol.Line == 0 {
			ol = line
		}
		c.unifyOr(a, b, ol, func(sa, sb string) string {
			return "「ならば」と「そうでなければ」の値の型が違います(" + sa + " と " + sb + ")"
		})
		return a
	case *Block:
		var defs []*Define
		for _, s := range n.Statements {
			if d, ok := s.(*Define); ok {
				defs = append(defs, d)
			}
		}
		local := c.inferDefs(defs, env, nil)
		var result Type = newTVar()
		for _, s := range n.Statements {
			if _, ok := s.(*Define); !ok {
				result = c.infer(s, local)
			}
		}
		return result
	case *Lambda:
		local := newTEnv(env)
		var params []TParam
		for _, p := range n.Params {
			// 「a と b を 受け取って」の a・b は別々の型でよい(#150)
			var declared Type
			if p.List {
				items := make([]Type, len(p.Names))
				for k := range items {
					items[k] = newTVar()
				}
				declared = &TCon{Name: TupleType, Args: items}
			}
			params = append(params, TParam{p.Part, c.bindParam(p, local, declared)})
		}
		result := newTVar()
		c.exits = append(c.exits, &exitCtx{kind: "関数", t: result})
		c.unifyOr(result, c.infer(n.Body, local), n.Line, func(sa, sb string) string {
			return "無名関数の値の型が合いません(" + sa + " と " + sb + ")"
		})
		c.exits = c.exits[:len(c.exits)-1]
		return &TFun{Params: params, Result: result, Real: true}
	case *Call:
		return c.inferCall(n, env)
	case *Ref:
		return c.inferRef(n, env)
	case *Construct:
		return c.inferConstruct(n, env)
	case *NamedConstruct:
		result := c.ctorType(n.Ctor)
		info, _ := c.ctx.Ctors.Get(n.Ctor)
		for _, f := range n.Fields {
			if !contains(info.Fields, f.Name) {
				c.fail(n.Line, "「"+n.Ctor+"」には「"+f.Name+"」というフィールドがありません")
			}
			fname := f.Name
			c.unifyOr(c.infer(f.Value, env), c.ctorField(result, n.Ctor, f.Name), n.Line, func(sa, sb string) string {
				return "「" + n.Ctor + "」の「" + fname + "」は" + sb + "ですが、" + sa + "が渡されています"
			})
		}
		return result
	case *Update:
		t := c.infer(n.Target, env)
		for _, f := range n.Fields {
			ft := c.fieldOf(t, f.Name, n.Line)
			fname := f.Name
			c.unifyOr(c.infer(f.Value, env), ft, n.Line, func(sa, sb string) string {
				return "「" + fname + "」は" + sb + "ですが、" + sa + "が渡されています"
			})
		}
		return t
	case *Field:
		t := c.infer(n.Target, env)
		return c.fieldOf(t, n.Name, n.Line)
	case *Match:
		return c.inferMatch(n, env)
	case *Run:
		t := env.lookup(runKey(n))
		if t == nil && n.Unwrap {
			return c.inferRunUnwrap(n, env)
		}
		if t == nil {
			c.fail(n.Line, "「した 結果」は手順の文の中で使ってください(関数の本体や条件分岐の枝の中では、そこを「手順（…）」で囲みます)")
		}
		return t.(Type)
	case *Chain:
		m := c.infer(n.Call, env)
		elem := newTVar()
		c.monadElem(m, elem, env)
		local := newTEnv(env)
		local.set(Hole, elem)
		c.exits = append(c.exits, &exitCtx{kind: "なし"})
		k := c.infer(n.Cont, local)
		c.exits = c.exits[:len(c.exits)-1]
		return c.bind(m, elem, k, n.Line, "「してから」の前の値({t})は動作ではありません(純粋な値なら「して」を使います)", env)
	case *Do:
		ex := &exitCtx{kind: "手順", t: newTVar()}
		c.exits = append(c.exits, ex)
		t := c.doType(n.Statements, 0, newTEnv(env), n.Line)
		c.exits = c.exits[:len(c.exits)-1]
		if ex.used {
			c.unifyOr(t, act(ex.t), n.Line, func(sa, sb string) string {
				return "「した 中身」を使う手順の値は" + sb + "になりますが、" + sa + "になっています"
			})
		}
		if n.IO {
			c.unifyOr(t, act(newTVar()), n.Line, func(sa, sb string) string {
				return "「入出力手順」の値は動作でなければなりませんが、" + sa + "になっています(動作でない連鎖には「手順」を使ってください)"
			})
		}
		return t
	case *Sequel:
		return c.infer(n.Expr, env)
	}
	return newTVar()
}

func (c *Checker) inferVar(n *Var, env *TEnv) Type {
	v := env.lookup(n.Name)
	if p, ok := v.(*PrimRef); ok {
		return primFuns[p.Name]()
	}
	if v != nil {
		return c.inst(v, n.Line, "")
	}
	if info, ok := c.ctx.Ctors.Get(n.Name); ok && len(info.Fields) == 0 {
		return c.ctorType(n.Name)
	}
	c.unknownName(n.Name, env, n.Line)
	return nil
}

func (c *Checker) inferBinOp(n *BinOp, env *TEnv) Type {
	a := c.infer(n.Left, env)
	b := c.infer(n.Right, env)
	op := n.Op
	for i, x := range []Type{a, b} {
		if isAction(x) {
			side := "右"
			if i == 0 || x == a {
				side = "左"
			}
			c.fail(n.Line, "「"+op+"」の"+side+"が動作("+show1(x)+")です。動作の結果で計算するときは「…してから」か「… の 結果 を …」を使ってください")
		}
	}
	if hint := decimalOpHint(op, a, b); hint != "" {
		c.fail(n.Line, hint)
	}
	switch op {
	case KwKatsu, KwMataha:
		c.expect(a, BOOL, n.Line, "「"+op+"」の左")
		c.expect(b, BOOL, n.Line, "「"+op+"」の右")
		return BOOL
	case "==", "!=":
		c.unifyOr(a, b, n.Line, func(sa, sb string) string {
			return sa + " と " + sb + " は比べられません(同じ型どうしで比べてください)"
		})
		return BOOL
	case "<", ">", "<=", ">=":
		c.unifyOr(a, b, n.Line, func(sa, sb string) string {
			return "「" + op + "」の両側の型が違います(" + sa + " と " + sb + ")。同じ型どうしで比べてください"
		})
		c.needKind(a, []string{"数", "文字列"}, n.Line, "「"+op+"」で比べられるのは数・文字列")
		return BOOL
	case "+":
		c.unifyOr(a, b, n.Line, func(sa, sb string) string {
			return "「+」の両側の型が違います(" + sa + " と " + sb + ")。数を文字列につなぐときは「x を 文字列化する」を使ってください"
		})
		c.needKind(a, []string{"数", "文字列", "リスト"}, n.Line, "「+」で足せるのは数・文字列・リスト")
		return a
	}
	c.expect(a, NUM, n.Line, "「"+op+"」の左")
	c.expect(b, NUM, n.Line, "「"+op+"」の右")
	return NUM
}

// decimalOpFuncs は、十進数(「十進」の 十進)に演算子を使ったときに案内する関数(Python 版の DECIMAL_OP_FUNCS と同じ)
var decimalOpFuncs = map[string]string{
	"+":  "a に b を 十進加算する",
	"-":  "a から b を 十進減算する",
	"*":  "a に b を 十進乗算する",
	"/":  "a を b で 桁数 へ 端数方式 に 十進除算する",
	"<":  "a を b で 十進比較する",
	">":  "a を b で 十進比較する",
	"<=": "a を b で 十進比較する",
	">=": "a を b で 十進比較する",
}

func isDecimalType(t Type) bool {
	tc, ok := prune(t).(*TCon)
	return ok && len(tc.Args) == 0 && (tc.Name == "十進" || strings.HasSuffix(tc.Name, "内の十進"))
}

// decimalOpHint は、十進数に「+」などを使ったときのエラーの文(そうでなければ "")
func decimalOpHint(op string, a, b Type) string {
	f, ok := decimalOpFuncs[op]
	if !ok || !(isDecimalType(a) || isDecimalType(b)) {
		return ""
	}
	return "十進数には「" + op + "」を使えません。「十進」の関数で「" + f + "」のように書きます(「1.5」 を 十進にする のように、数は文字列から十進数にします)"
}

func (c *Checker) needKind(t Type, kinds []string, line Pos, message string) {
	k := &Constraint{T: t, Line: line, Kinds: kinds, Message: message}
	if _, ok := prune(t).(*TVar); ok {
		c.pending = append(c.pending, k)
	} else {
		c.discharge(k, newTEnv(nil))
	}
}

// --- 呼び出し ---

type typedArg struct {
	part string
	t    Type
}

type typedArgs []typedArg

func (a typedArgs) get(p string) (Type, bool) {
	for _, x := range a {
		if x.part == p {
			return x.t, true
		}
	}
	return nil, false
}

func (a typedArgs) must(p string) Type { t, _ := a.get(p); return t }

func (c *Checker) inferCall(n *Call, env *TEnv) Type {
	var args typedArgs
	each := false
	type lift struct {
		m, elem Type
		line    Pos
	}
	var lifted []lift
	type listArg struct {
		t     Type
		items []listItem
	}
	var listed []listArg // 「a と b」の引数
	for _, a := range n.Args {
		if e, ok := a.Value.(*Each); ok {
			t := c.infer(e.Target, env)
			elem := newTVar()
			c.expect(t, lst(elem), e.Line, "「の それぞれ」の前")
			args = append(args, typedArg{a.Part, elem})
			each = true
		} else if f, ok := a.Value.(*Field); ok && f.Name == Result && !c.hasField(Result) {
			m := c.infer(f.Target, env)
			elem := newTVar()
			c.monadElem(m, elem, env)
			args = append(args, typedArg{a.Part, elem})
			l := f.Line
			if l.Line == 0 {
				l = n.Line
			}
			lifted = append(lifted, lift{m, elem, l})
		} else if l, ok := a.Value.(*ListLit); ok && c.tupleParam(n.Name, a.Part, env) {
			// 「「a」 と 3 を 一項目にする」: 引数の型が「文字列 と 数」と宣言されていれば要素ごとに合わせる
			var items []listItem
			for _, item := range l.Items {
				items = append(items, listItem{c.infer(item, env), firstLine(item)})
			}
			t := newTVar()
			args = append(args, typedArg{a.Part, t})
			listed = append(listed, listArg{t, items})
		} else {
			args = append(args, typedArg{a.Part, c.infer(a.Value, env)})
		}
	}
	result := c.callType(n.Name, args, n.Line, env)
	for _, l := range listed {
		c.matchList(l.t, l.items)
	}
	if c.record {
		ps := make([]TParam, len(args))
		for i, a := range args {
			ps[i] = TParam{a.part, a.t}
		}
		c.note(n.Line, n.Name, &TFun{Params: ps, Result: result}, false)
	}
	if each {
		result = lst(result)
	}
	for idx := len(lifted) - 1; idx >= 0; idx-- {
		l := lifted[idx]
		if idx == len(lifted)-1 {
			out := newTVar()
			c.post(&Constraint{T: l.m, Line: l.line, Message: "{t}は性質「" + Mappable + "」を持っていません(「の 結果」が使えません)",
				Op: "map", Extra: []Type{l.elem, result, out}}, env)
			result = out
		} else {
			result = c.bind(l.m, l.elem, result, l.line, "{t}は性質「"+Monad+"」を持っていません(「の 結果」が使えません)", env)
		}
	}
	return result
}

// declaredTuple は t が「文字列 と 数」(要素ごとに型の決まったリスト)ならその型
func declaredTuple(t Type) (*TCon, bool) {
	if t == nil {
		return nil, false
	}
	d, ok := prune(t).(*TCon)
	return d, ok && d.Name == TupleType
}

// listItem はリストに書いた要素の型と行
type listItem struct {
	t    Type
	line Pos
}

// listType は要素の型のリストの型
func (c *Checker) listType(items []listItem) Type {
	elem := newTVar()
	for _, it := range items {
		c.unifyOr(elem, it.t, it.line, func(sa, sb string) string {
			return "リストの要素の型がそろっていません(" + sa + " と " + sb + ")。違う型の値をまとめるときは、組か選択肢のある型を使ってください" +
				"(関数の引数なら、型の宣言で「文字列 と 数 を …」のように要素ごとの型を書けます)"
		})
	}
	return lst(elem)
}

// matchList は引数に書いた「a と b」を、関数の引数の型 t に合わせる
func (c *Checker) matchList(t Type, items []listItem) {
	if r, ok := declaredTuple(t); ok && len(r.Args) == len(items) {
		for k, it := range items {
			k := k
			c.unifyOr(r.Args[k], it.t, it.line, func(sa, sb string) string {
				return fmt.Sprintf("「と」でつないだ%d番目の値は%sのはずですが、%sです", k+1, sa, sb)
			})
		}
		return
	}
	line := c.line
	if len(items) > 0 {
		line = items[0].line
	}
	c.unifyOr(t, c.listType(items), line, func(sa, sb string) string {
		return "「と」でつないだ値の型が合いません(" + sa + " と " + sb + ")"
	})
}

// tupleParam は関数 name の引数 part の型が「文字列 と 数」(要素ごとに型の決まったリスト)と宣言されているか
func (c *Checker) tupleParam(name, part string, env *TEnv) bool {
	var t Type
	switch v := env.lookup(name).(type) {
	case *Scheme:
		t = v.T
	case Type:
		t = v
	default:
		return false
	}
	f, ok := prune(t).(*TFun)
	if !ok {
		return false
	}
	for _, p := range f.Params {
		if p.Part == part {
			_, ok := declaredTuple(p.T)
			return ok
		}
	}
	return false
}

func (c *Checker) callType(name string, args typedArgs, line Pos, env *TEnv) Type {
	v := env.lookup(name)
	if p, ok := v.(*PrimRef); ok {
		c.env = env
		return primCalls[p.Name](c, args, line)
	}
	if v != nil {
		t := prune(c.inst(v, line, name))
		if f, ok := t.(*TFun); ok {
			if _, isScheme := v.(*Scheme); !isScheme && !c.monoNames[name] {
				f.Strict = true // 受け取った関数を助詞を付けて呼ぶ
			}
			return c.callFun(name, f, args, line)
		}
		return newTVar()
	}
	if _, ok := c.methodTrait[name]; ok {
		result := c.callFun(name, c.traitFun(name, line), args, line)
		c.solve(env)
		return result
	}
	if typer, ok := builtinCalls[name]; ok {
		c.env = env
		return typer(c, args, line)
	}
	c.unknownName(name, env, line)
	return nil
}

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
	e := c.err(line, "「"+displayName(name)+"」は定義されていません"+c.unknownHint(name, env))
	e.Fixes = c.unknownFixes(name, env)
	panic(e)
}

// unknownFixes は定義のない名前のエラーの直し方の候補(--json の fixes、#267。suru_check.py の unknown_fixes と同じ)。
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

// closestName は打ち間違いと思われる名前に一番近い名前(suru_check.py の closest_name と同じ)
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

// checkHidden は、読み込んだファイルの非公開の名前を使っていれば「定義されていません」にする
// (分からない名前はふつう実行時にエラーになるが、非公開の名前は動かす前に知らせる #118)
func (c *Checker) checkHidden(name string, env *TEnv, line Pos) {
	if m, ok := env.hiddenIn(name); ok {
		c.fail(line, "「"+name+"」は定義されていません(「"+m+"」で非公開とされています)")
	}
}

func (c *Checker) callFun(name string, t *TFun, args typedArgs, line Pos) Type {
	params := map[string]bool{}
	for _, p := range t.Params {
		params[p.Part] = true
	}
	for _, a := range args {
		if !params[a.part] {
			c.fail(line, "「"+name+"」は「"+a.part+"」の引数を受け取りません")
		}
	}
	for _, p := range t.Params {
		at, ok := args.get(p.Part)
		if !ok {
			c.fail(line, "「"+name+"」には「"+p.Part+"」の引数が必要です")
		}
		c.arg(at, p.T, line, name, p.Part)
	}
	return t.Result
}

func (c *Checker) arg(actual, expected Type, line Pos, name, part string) {
	c.unifyOr(actual, expected, line, func(sa, sb string) string {
		return "「" + name + "」の「" + part + "」には" + sb + "が必要ですが、" + sa + "が渡されています"
	})
}

func (c *Checker) funValue(name string, env *TEnv, line Pos) Type {
	v := env.lookup(name)
	if p, ok := v.(*PrimRef); ok {
		return primFuns[p.Name]()
	}
	if v != nil {
		return c.inst(v, line, name)
	}
	if _, ok := c.methodTrait[name]; ok {
		return c.traitFun(name, line)
	}
	if sig, ok := builtinFuns[name]; ok {
		return sig()
	}
	c.unknownName(name, env, line)
	return nil
}

func (c *Checker) inferRef(n *Ref, env *TEnv) Type {
	t := prune(c.funValue(n.Name, env, n.Line))
	c.note(n.Line, n.Name, t, false)
	if len(n.Args) == 0 {
		return t
	}
	var given typedArgs
	for _, a := range n.Args {
		given = append(given, typedArg{a.Part, c.infer(a.Value, env)})
	}
	f, ok := t.(*TFun)
	if !ok {
		return newTVar()
	}
	params := map[string]Type{}
	for _, p := range f.Params {
		params[p.Part] = p.T
	}
	for _, g := range given {
		pt, ok := params[g.part]
		if !ok {
			c.fail(n.Line, "「"+n.Name+"」は「"+g.part+"」の引数を受け取りません")
		}
		c.arg(g.t, pt, n.Line, n.Name, g.part)
	}
	var rest []TParam
	for _, p := range f.Params {
		if _, ok := given.get(p.Part); !ok {
			rest = append(rest, p)
		}
	}
	return &TFun{Params: rest, Result: f.Result, Real: f.Real}
}

func (c *Checker) apply(fn Type, values []Type, line Pos, what string) Type {
	t := prune(fn)
	if _, ok := t.(*TVar); ok {
		r := newTVar()
		var ps []TParam
		for _, v := range values {
			ps = append(ps, TParam{WO, v})
		}
		c.unify(t, &TFun{Params: ps, Result: r})
		return r
	}
	f, ok := t.(*TFun)
	if !ok {
		c.fail(line, what+"には関数が必要ですが、"+show1(t)+"になっています")
	}
	if len(values) > len(f.Params) {
		c.fail(line, what+"の関数"+show1(t)+"に渡す値が多すぎます")
	}
	for i, v := range values {
		c.unifyOr(v, f.Params[i].T, line, func(sa, sb string) string {
			return what + "の関数は" + sb + "を受け取りますが、" + sa + "が渡されます"
		})
	}
	rest := f.Params[len(values):]
	if len(rest) > 0 {
		return &TFun{Params: rest, Result: f.Result, Real: f.Real}
	}
	return f.Result
}

// --- 組 ---

func (c *Checker) freshType(tname string) *TCon {
	ps := c.shapes.params(tname)
	args := make([]Type, len(ps))
	for i := range ps {
		args[i] = newTVar()
	}
	t := &TCon{tname, args}
	c.instances = append(c.instances, t)
	return t
}

func (c *Checker) ctorType(ctor string) *TCon {
	info, _ := c.ctx.Ctors.Get(ctor)
	return c.freshType(info.Type)
}

func (c *Checker) fieldType(t *TCon, key fieldKey, seen map[fieldKey]bool) Type {
	sh := c.shapes
	ps := sh.params(key.T)
	if i := indexKey(ps, key); i >= 0 {
		return t.Args[i]
	}
	if te, ok := sh.declared[key]; ok {
		tvars := &tvarMap{m: map[string]*TVar{}, bound: map[string]Type{}}
		for i, v := range sh.declaredVars[key.T] {
			tvars.bound[v] = t.Args[i]
		}
		return c.typeOfOwn(te, tvars, c.line, key.T, t)
	}
	tmpl := sh.recursive[key]
	mapping := map[*TVar]Type{}
	for _, v := range ftv(tmpl, nil).order {
		var other *fieldKey
		for _, k := range sh.phOrder {
			if sh.ph[k] == v {
				kk := k
				other = &kk
				break
			}
		}
		if other != nil && other.T == key.T && !seen[*other] {
			ns := map[fieldKey]bool{key: true}
			for k := range seen {
				ns[k] = true
			}
			mapping[v] = c.fieldType(t, *other, ns)
		} else {
			mapping[v] = newTVar()
		}
	}
	return fill(tmpl, mapping, t)
}

func (c *Checker) ctorField(t Type, ctor, f string) Type {
	info, _ := c.ctx.Ctors.Get(ctor)
	return c.fieldType(prune(t).(*TCon), fieldKey{info.Type, f}, nil)
}

func (c *Checker) hasField(name string) bool {
	for _, k := range c.ctx.Ctors.Keys() {
		info, _ := c.ctx.Ctors.Get(k)
		if contains(info.Fields, name) {
			return true
		}
	}
	return false
}

func (c *Checker) fieldOf(t Type, name string, line Pos) Type {
	r := prune(t)
	types := newOrderedSet()
	for _, k := range c.ctx.Ctors.Keys() {
		info, _ := c.ctx.Ctors.Get(k)
		if contains(info.Fields, name) {
			types.add(info.Type)
		}
	}
	if rc, ok := r.(*TCon); ok {
		if !types.m[rc.Name] || !c.shapes.isUser(rc) {
			_, hasMonad := c.impls[[2]string{Monad, rc.Name}]
			if name == Result && (monadTypes[rc.Name] || hasMonad) {
				c.fail(line, "「の 結果」は「入力 の 結果 を 数値にする」のように呼び出しの引数に書いてください")
			}
			c.fail(line, show1(rc)+"には「"+name+"」というフィールドがありません")
		}
		return c.fieldType(rc, fieldKey{rc.Name, name}, nil)
	}
	if rv, ok := r.(*TVar); ok && rv.Pure && name == Result {
		c.fail(line, "「の 結果」は「入力 の 結果 を 数値にする」のように呼び出しの引数に書いてください")
	}
	if len(types.order) == 1 {
		c.expect(t, c.freshType(types.order[0]), line, "「の "+name+"」の前")
		return c.fieldOf(t, name, line)
	}
	return newTVar()
}

func (c *Checker) inferConstruct(n *Construct, env *TEnv) Type {
	info, _ := c.ctx.Ctors.Get(n.Ctor)
	fields := info.Fields
	var items []Type
	for _, i := range n.Items {
		items = append(items, c.infer(i, env))
	}
	if len(items) == 1 && len(fields) >= 2 {
		elem := newTVar()
		c.expect(items[0], lst(elem), n.Line, "「"+n.Ctor+"」に渡す値")
		items = make([]Type, len(fields))
		for i := range items {
			items[i] = elem
		}
	}
	if len(items) != len(fields) {
		c.fail(n.Line, fmt.Sprintf("「%s」には%d個の値が必要です(渡されたのは%d個)", n.Ctor, len(fields), len(items)))
	}
	result := c.ctorType(n.Ctor)
	for i, f := range fields {
		fname := f
		c.unifyOr(items[i], c.ctorField(result, n.Ctor, f), n.Line, func(sa, sb string) string {
			return "「" + n.Ctor + "」の「" + fname + "」は" + sb + "ですが、" + sa + "が渡されています"
		})
	}
	return result
}

// --- 場合分け ---

func (c *Checker) inferMatch(n *Match, env *TEnv) Type {
	var parts []Type
	var subject Type
	listSubject := false
	if l, ok := n.Subject.(*ListLit); ok {
		listSubject = true
		for _, i := range l.Items {
			parts = append(parts, c.infer(i, env))
		}
	} else {
		subject = c.infer(n.Subject, env)
	}
	result := newTVar()
	for _, cs := range n.Cases {
		local := newTEnv(env)
		if ps, ok := cs.Pat.(*PSeq); ok && listSubject && len(ps.Items) == len(parts) {
			for i, p := range ps.Items {
				c.bindPattern(p, parts[i], local, n.Line)
			}
		} else {
			if subject == nil {
				subject = c.infer(n.Subject, env)
			}
			c.bindPattern(cs.Pat, subject, local, n.Line)
		}
		if cs.Guard != nil {
			c.expect(c.infer(cs.Guard, local), BOOL, n.Line, "「かつ」の条件")
		}
		bl := lineOf(cs.Body)
		if bl.Line == 0 {
			bl = n.Line
		}
		c.unifyOr(c.infer(cs.Body, local), result, bl, func(sa, sb string) string {
			return "場合ごとの値の型がそろっていません(" + sb + " と " + sa + ")"
		})
	}
	if n.Default != nil {
		c.unifyOr(c.infer(n.Default, env), result, n.Line, func(sa, sb string) string {
			return "「そうでなければ」の値の型がほかの場合と違います(" + sb + " と " + sa + ")"
		})
	}
	return result
}

func patMismatch(sa, sb string) string {
	return "パターンの型が合いません(" + sa + " の値を " + sb + " のパターンで調べています)"
}

func (c *Checker) bindPattern(pat Node, t Type, env *TEnv, line Pos) {
	switch p := pat.(type) {
	case *PBind:
		env.set(p.Name, t)
	case *PValue:
		c.unifyOr(t, c.infer(p.Expr, env), line, patMismatch)
	case *PCtor:
		ct := c.ctorType(p.Ctor)
		c.unifyOr(t, ct, p.Line, patMismatch)
		info, _ := c.ctx.Ctors.Get(p.Ctor)
		for i, f := range info.Fields {
			if i >= len(p.Items) {
				break
			}
			c.bindPattern(p.Items[i], c.ctorField(ct, p.Ctor, f), env, p.Line)
		}
	case *PNamed:
		if p.HasCtor {
			ct := c.ctorType(p.Ctor)
			c.unifyOr(t, ct, p.Line, patMismatch)
			for _, f := range p.Fields {
				c.bindPattern(f.Value, c.ctorField(ct, p.Ctor, f.Name), env, p.Line)
			}
			return
		}
		allList := true
		for _, f := range p.Fields {
			if f.Name != "先頭" && f.Name != "残り" {
				allList = false
			}
		}
		if allList && !pruneIsRecord(t) {
			elem := newTVar()
			c.unifyOr(t, lst(elem), p.Line, patMismatch)
			for _, f := range p.Fields {
				if f.Name == "先頭" {
					c.bindPattern(f.Value, elem, env, p.Line)
				} else {
					c.bindPattern(f.Value, lst(elem), env, p.Line)
				}
			}
			return
		}
		for _, f := range p.Fields {
			c.bindPattern(f.Value, c.fieldOf(t, f.Name, p.Line), env, p.Line)
		}
	case *PSeq:
		elem := newTVar()
		c.unifyOr(t, lst(elem), line, patMismatch)
		for _, q := range p.Items {
			c.bindPattern(q, elem, env, line)
		}
	}
}

// --- 動作 ---

func (c *Checker) monadElem(m, elem Type, env *TEnv) {
	r := prune(m)
	if rv, ok := r.(*TVar); ok && rv.Pure {
		c.unify(elem, rv.C)
		return
	}
	rc, ok := r.(*TCon)
	if !ok {
		return
	}
	if monadTypes[rc.Name] {
		c.unify(elem, rc.Args[0])
		return
	}
	if env == nil {
		return
	}
	for _, tm := range [][2]string{{Monad, BindName}, {Mappable, MapName}} {
		if !c.impls[[2]string{tm[0], rc.Name}][tm[1]] {
			continue
		}
		impl := c.implType(tm[0], rc.Name, tm[1], env)
		if f, ok := impl.(*TFun); ok {
			params := map[string]Type{}
			for _, p := range f.Params {
				params[p.Part] = p.T
			}
			fp, _ := prune(params["で"]).(*TFun)
			if wo, ok := params[WO]; ok && fp != nil && len(fp.Params) > 0 {
				catchMismatch(func() {
					c.unify(wo, rc)
					c.unify(fp.Params[0].T, elem)
				})
			}
		}
		return
	}
}

func (c *Checker) bind(m, elem, k Type, line Pos, message string, env *TEnv) Type {
	out := newTVar()
	c.post(&Constraint{T: m, Line: line, Message: message, Op: "bind", Extra: []Type{elem, k, out}}, env)
	return out
}

func (c *Checker) notMonad(m Type, k *Constraint) {
	c.fail(k.Line, strings.ReplaceAll(k.Message, "{t}", show1(m)))
}

func (c *Checker) onBind(m Type, k *Constraint, env *TEnv) bool {
	elem, kk, out := k.Extra[0], k.Extra[1], k.Extra[2]
	if mv, ok := m.(*TVar); ok && mv.Pure {
		c.unify(elem, mv.C)
		c.unify(out, kk)
		return true
	}
	mc, ok := m.(*TCon)
	if !ok || basicTypes[mc.Name] {
		c.notMonad(m, k)
	}
	if mc.Name == "動作" {
		c.unify(elem, mc.Args[0])
		b := newTVar()
		c.unify(out, act(b))
		c.pending = append(c.pending, &Constraint{T: kk, Line: k.Line, Op: "flatten", Extra: []Type{b}})
		return true
	}
	if mc.Name == "リスト" {
		c.unify(elem, mc.Args[0])
		b := newTVar()
		c.unifyOr(kk, lst(b), k.Line, func(sa, sb string) string {
			return "リストを連鎖するときは、続きもリストを返す必要があります(" + sa + "が返ります)"
		})
		c.unify(out, lst(b))
		return true
	}
	if _, ok := c.impls[[2]string{Monad, mc.Name}]; !ok {
		c.notMonad(m, k)
	}
	impl := c.implType(Monad, mc.Name, BindName, env)
	if impl == nil {
		return false
	}
	c.useImpl(impl, m, elem, kk, out, BindName, k.Line)
	return true
}

func (c *Checker) useImpl(impl Type, m, elem, k, out Type, method string, line Pos) {
	f, ok := impl.(*TFun)
	if !ok {
		return
	}
	params := map[string]Type{}
	for _, p := range f.Params {
		params[p.Part] = p.T
	}
	tname := prune(m).(*TCon).Name
	if wo, ok := params[WO]; ok {
		c.unifyOr(m, wo, line, func(sa, sb string) string {
			return "「" + method + "」(" + tname + "の実装)の「を」には" + sb + "が必要ですが、" + sa + "が渡されています"
		})
	}
	if de, ok := params["で"]; ok {
		c.unifyOr(&TFun{Params: []TParam{{WO, elem}}, Result: k}, de, line, func(sa, sb string) string {
			return "「" + method + "」(" + tname + "の実装)の「で」には" + sb + "が必要ですが、" + sa + "が渡されています"
		})
	}
	c.unifyOr(out, f.Result, line, func(sa, sb string) string {
		return "「" + method + "」(" + tname + "の実装)の値の型が合いません(" + sa + " と " + sb + ")"
	})
}

func (c *Checker) onItem(t Type, k *Constraint, env *TEnv) bool {
	item := k.Extra[0]
	tc, ok := t.(*TCon)
	if ok && tc.Name == "文字列" {
		c.unifyOr(item, STR, k.Line, func(sa, sb string) string {
			return k.Message + "の要素には" + sb + "が必要ですが、" + sa + "になっています"
		})
	} else if ok && tc.Name == "リスト" {
		c.unifyOr(item, tc.Args[0], k.Line, func(sa, sb string) string {
			return k.Message + "の要素には" + sb + "が必要ですが、" + sa + "になっています"
		})
	} else {
		c.fail(k.Line, k.Message+"の「"+k.Method+"」は文字列かリストです("+show1(t)+"になっています)")
	}
	return true
}

func (c *Checker) onFlatten(kt Type, k *Constraint, env *TEnv) bool {
	b := k.Extra[0]
	if kv, ok := kt.(*TVar); ok && kv.Pure {
		c.unify(b, kv.C)
	} else if kc, ok := kt.(*TCon); ok && kc.Name == "動作" {
		c.unify(b, kc.Args[0])
	} else {
		c.unify(b, kt)
	}
	return true
}

func (c *Checker) onMap(m Type, k *Constraint, env *TEnv) bool {
	elem, r, out := k.Extra[0], k.Extra[1], k.Extra[2]
	if mv, ok := m.(*TVar); ok && mv.Pure {
		c.unify(elem, mv.C)
		c.unify(out, newPureVar(r))
		return true
	}
	if mc, ok := m.(*TCon); ok {
		if monadTypes[mc.Name] {
			c.unify(elem, mc.Args[0])
			c.unify(out, &TCon{mc.Name, []Type{r}})
			return true
		}
		if _, ok := c.impls[[2]string{Mappable, mc.Name}]; ok {
			impl := c.implType(Mappable, mc.Name, MapName, env)
			if impl == nil {
				return false
			}
			c.useImpl(impl, m, elem, r, out, MapName, k.Line)
			return true
		}
		if _, ok := c.impls[[2]string{Monad, mc.Name}]; ok {
			c.pending = append(c.pending, &Constraint{T: m, Line: k.Line, Message: k.Message, Op: "bind", Extra: []Type{elem, newPureVar(r), out}})
			return true
		}
	}
	c.notMonad(m, k)
	return false
}

func (c *Checker) onWrap(v Type, k *Constraint, env *TEnv) bool {
	out := k.Extra[0]
	isM := false
	if vv, ok := v.(*TVar); ok && vv.Pure {
		isM = true
	} else if vc, ok := v.(*TCon); ok {
		_, has := c.impls[[2]string{Monad, vc.Name}]
		isM = monadTypes[vc.Name] || has
	}
	if isM {
		c.unify(out, v)
	} else {
		c.unify(out, newPureVar(v))
	}
	return true
}

func (c *Checker) doType(stmts []Node, i int, env *TEnv, line Pos) Type {
	s := stmts[i]
	for _, r := range collectRuns(s, nil) {
		key := runKey(r)
		if env.lookup(key) != nil {
			continue
		}
		if r.Unwrap {
			return c.doUnwrapType(stmts, i, env, line, r, key)
		}
		m := c.infer(r.Call, env)
		elem := newTVar()
		c.monadElem(m, elem, env)
		local := newTEnv(env)
		local.set(key, Type(elem))
		k := c.doType(stmts, i, local, line)
		name := ""
		if call, ok := r.Call.(*Call); ok {
			name = call.Name
		}
		name = strings.TrimSuffix(name, Suru)
		return c.bind(m, elem, k, r.Line, "「"+name+"した 結果」: {t}は動作ではありません", env)
	}
	if d, ok := s.(*Define); ok {
		local := c.inferDefs([]*Define{d}, env, nil)
		c.checkStoredAction(d, local, stmts[i+1:])
		if i+1 == len(stmts) {
			return newTVar()
		}
		return c.doType(stmts, i+1, local, line)
	}
	v := c.infer(s, env)
	sl := firstLine(s)
	if sl.Line == 0 {
		sl = line
	}
	c.checkActionList(v, sl)
	if i+1 == len(stmts) {
		out := newTVar()
		c.post(&Constraint{T: v, Line: sl, Op: "wrap", Extra: []Type{out}}, env)
		return out
	}
	k := c.doType(stmts, i+1, env, line)
	return c.bind(v, newTVar(), k, sl, "手順の途中の文の値({t})は動作ではありません", env)
}

// unwrapTypes は「した 中身」が使える型(成否・有無)
var unwrapTypes = []string{"成否", "有無"}

// callName は「…した」の呼び出しの名前(「する」を除く)
func callName(n Node) string {
	if call, ok := n.(*Call); ok {
		return strings.TrimSuffix(call.Name, Suru)
	}
	return ""
}

// unwrapType は「した 中身」: value(成否・有無)の中の値の型。失敗は target(返す先の型)として返す
func (c *Checker) unwrapType(value, target Type, call Node, line Pos) Type {
	return c.unwrapTypeNamed(value, target, call, line, callName(call))
}

// hasEach は「xs の それぞれ を f する」のように「の それぞれ」の引数を持つ呼び出しか
func hasEach(call Node) bool {
	if cl, ok := call.(*Call); ok {
		for _, a := range cl.Args {
			if _, ok := a.Value.(*Each); ok {
				return true
			}
		}
	}
	return false
}

// unwrapTypeNamed は「した 中身」の中の値の型。「xs の それぞれ を f した 中身」なら value は成否(有無)のリストで、中の値のリストになる
func (c *Checker) unwrapTypeNamed(value, target Type, call Node, line Pos, name string) Type {
	if hasEach(call) {
		elem := newTVar()
		c.expect(value, lst(elem), line, "「それぞれ … した 中身」の前")
		return lst(c.unwrapTypeNamed(elem, target, nil, line, name))
	}
	kind := unwrapTypes[0]
	for _, t := range []Type{prune(value), prune(target)} {
		if tc, ok := t.(*TCon); ok && (tc.Name == unwrapTypes[0] || tc.Name == unwrapTypes[1]) {
			kind = tc.Name
			break
		}
	}
	inner := newTVar()
	var rest []Type
	if kind == unwrapTypes[0] {
		rest = []Type{newTVar()}
	}
	c.unifyOr(value, &TCon{kind, append([]Type{inner}, rest...)}, line, func(sa, sb string) string {
		return "「" + name + "した 中身」: " + sa + "は成否でも有無でもありません"
	})
	c.unifyOr(target, &TCon{kind, append([]Type{newTVar()}, rest...)}, line, func(sa, sb string) string {
		return "「" + name + "した 中身」の失敗を返す先の値は" + sa + "です(" + sb + "を返す関数か手順の中で使ってください)"
	})
	return inner
}

// inferRunUnwrap は関数の本体の中の「した 中身」(手順の文の中のものは doUnwrapType で扱う)
func (c *Checker) inferRunUnwrap(n *Run, env *TEnv) Type {
	kind := "なし"
	var top *exitCtx
	if len(c.exits) > 0 {
		top = c.exits[len(c.exits)-1]
		kind = top.kind
	}
	if kind == "手順" {
		c.fail(n.Line, "「した 中身」は手順の文の中では条件分岐の枝の中に書けません(そこを「手順（…）」で囲みます)")
	}
	if kind != "関数" {
		c.fail(n.Line, "「した 中身」の失敗を返す先がありません(成否か有無を返す関数か手順の中で使ってください)")
	}
	return c.unwrapType(c.infer(n.Call, env), top.t, n.Call, n.Line)
}

// doUnwrapType は手順の文の中の「した 中身」: 動作なら行ってから、その結果(成否・有無)の中の値を使う
// exportedVars は読み込んだファイルから見える名前(suru_check.py の exported_vars と同じ)。実行するときと同じく、
// そのファイルが読み込んだ名前(「読み込んで 使う」の名前や lib/ の組み込み)も、自分の定義と一緒に見える
// (sc の親は checkUnit の local)
func exportedVars(sc *TEnv) map[string]any {
	out := map[string]any{}
	if sc.parent != nil {
		for k, v := range sc.parent.vars {
			out[k] = v
		}
	}
	for k, v := range sc.vars {
		out[k] = v
	}
	return out
}

// actionListMessage は手順の文の値が動作のリストのときのエラー(#151)
const actionListMessage = "この文は動作のリストを作るだけで、行いません。" +
	"行うには「を 実行する」を付けてください(例: （xs の それぞれ を 表示する） を 実行する)"

// checkStoredAction は、手順の局所の名前に動作そのもの(「した 結果」の書き忘れ)が入っていて、
// それを組に入れていたら、定義の行でエラーにする(#168)
func (c *Checker) checkStoredAction(d *Define, env *TEnv, rest []Node) {
	if d.IsFunction || len(d.Params) > 0 {
		return
	}
	switch d.Body.(type) {
	case *Lambda, *Ref:
		return
	}
	var t Type
	switch v := env.vars[d.Name].(type) {
	case *Scheme:
		t = v.T
	case Type:
		t = v
	default:
		return
	}
	if r, ok := prune(t).(*TCon); !ok || r.Name != "動作" {
		return
	}
	if ctor, field, ok := c.findStored(d.Name, rest); ok {
		c.fail(d.Line, storedActionMessage(d.Name, ctor, field, firstCallName(d.Body)))
	}
}

// findStored は、nodes の中で名前 name をそのまま組の項目に入れているところ(形の名前, 項目の名前)。
// 同じ名前を定義し直したら、その後は見ない
func (c *Checker) findStored(name string, nodes []Node) (string, string, bool) {
	for _, n := range nodes {
		if d, ok := n.(*Define); ok && d.Name == name && len(d.Params) == 0 {
			return c.findStored(name, nn(d.Body))
		}
		if ctor, field, ok := c.findStoredIn(name, n); ok {
			return ctor, field, true
		}
	}
	return "", "", false
}

func (c *Checker) findStoredIn(name string, node Node) (string, string, bool) {
	isName := func(e Node) bool { v, ok := e.(*Var); return ok && v.Name == name }
	switch n := node.(type) {
	case nil:
		return "", "", false
	case *Construct:
		info, _ := c.ctx.Ctors.Get(n.Ctor)
		for k, item := range n.Items {
			if isName(item) {
				field := ""
				if k < len(info.Fields) {
					field = info.Fields[k]
				}
				return n.Ctor, field, true
			}
		}
	case *NamedConstruct:
		for _, f := range n.Fields {
			if isName(f.Value) {
				return n.Ctor, f.Name, true
			}
		}
	case *Update:
		for _, f := range n.Fields {
			if isName(f.Value) {
				return "", f.Name, true
			}
		}
	}
	return c.findStored(name, node.Children())
}

// firstCallName は式の中で最初に出てくる関数の呼び出しの名前(「する」を除く)。なければ空
func firstCallName(node Node) string {
	if node == nil {
		return ""
	}
	if call, ok := node.(*Call); ok {
		return strings.TrimSuffix(call.Name, Suru)
	}
	for _, ch := range node.Children() {
		if n := firstCallName(ch); n != "" {
			return n
		}
	}
	return ""
}

// storedActionMessage は手順の局所の名前に入った動作を組に入れたときのエラー(#168)
func storedActionMessage(name, ctor, field, call string) string {
	where := "「" + field + "」"
	if ctor != "" {
		where = "「" + ctor + "」の" + where
	}
	run := "…した 結果"
	if call != "" {
		run = "…を " + call + "した 結果"
	}
	return "「" + name + "」には動作そのものが入っていて、行われていません(それを" + where + "に入れています)。" +
		"動作を行った結果を使うなら「" + name + " とは " + run + "」と書いてください。" +
		"動作のまま入れるなら、" + where + "に直接書いてください"
}

// checkActionList は、手順の文の値が動作のリストなら、行われないのでエラーにする
func (c *Checker) checkActionList(t Type, line Pos) {
	if r, ok := prune(t).(*TCon); ok && r.Name == "リスト" && len(r.Args) > 0 {
		if e, ok := prune(r.Args[0]).(*TCon); ok && e.Name == "動作" {
			c.fail(line, actionListMessage)
		}
	}
}

func (c *Checker) doUnwrapType(stmts []Node, i int, env *TEnv, line Pos, r *Run, key string) Type {
	top := c.exits[len(c.exits)-1]
	top.used = true
	m := c.infer(r.Call, env)
	pm := prune(m)
	value := m
	isAct := false
	if tc, ok := pm.(*TCon); ok && tc.Name == "動作" {
		isAct = true
		value = tc.Args[0]
	}
	local := newTEnv(env)
	local.set(key, c.unwrapType(value, top.t, r.Call, r.Line))
	k := c.doType(stmts, i, local, line)
	if isAct {
		return c.bind(m, value, k, r.Line, "{t}は動作ではありません", env)
	}
	return k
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
