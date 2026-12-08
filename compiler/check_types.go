// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 自分の型の形(型の引数・自分自身を中に持つフィールド)。Python 版の相手は suru_lang/check.py。

import (
	"strings"
)

// --- 型の検査(suru_lang/check.py と同じ) ---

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
