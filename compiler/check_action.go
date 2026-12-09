// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 動作(手順・連鎖・した 結果)の型。Python 版の相手は suru_lang/check.py。

import (
	"strings"
)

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
	c.addConstraint(&Constraint{T: m, Line: line, Message: message, Op: "bind", Extra: []Type{elem, k, out}}, env)
	return out
}

func (c *Checker) notMonad(m Type, k *Constraint) {
	c.fail(k.Line, strings.ReplaceAll(k.Message, "{t}", show1(m)))
}

func (c *Checker) solveBind(m Type, k *Constraint, env *TEnv) bool {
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

func (c *Checker) solveItem(t Type, k *Constraint, env *TEnv) bool {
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

func (c *Checker) solveFlatten(kt Type, k *Constraint, env *TEnv) bool {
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

func (c *Checker) solveMap(m Type, k *Constraint, env *TEnv) bool {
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

func (c *Checker) solveWrap(v Type, k *Constraint, env *TEnv) bool {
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

func (c *Checker) inferDo(stmts []Node, i int, env *TEnv, line Pos) Type {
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
		k := c.inferDo(stmts, i, local, line)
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
		return c.inferDo(stmts, i+1, local, line)
	}
	v := c.infer(s, env)
	sl := firstLine(s)
	if sl.Line == 0 {
		sl = line
	}
	c.checkActionList(v, sl)
	if i+1 == len(stmts) {
		out := newTVar()
		c.addConstraint(&Constraint{T: v, Line: sl, Op: "wrap", Extra: []Type{out}}, env)
		return out
	}
	k := c.inferDo(stmts, i+1, env, line)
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
// exportedVars は読み込んだファイルから見える名前(suru_lang/check.py の exported_vars と同じ)。実行するときと同じく、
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
	k := c.inferDo(stmts, i, local, line)
	if isAct {
		return c.bind(m, value, k, r.Line, "{t}は動作ではありません", env)
	}
	return k
}
