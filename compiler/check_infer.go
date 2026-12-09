// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 式の型の推論。Python 版の相手は suru_lang/check.py。

import (
	"fmt"
	"strings"
)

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
		b := c.infer(n.Otherwise, env)
		ol := firstLine(n.Otherwise)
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
		t := c.inferDo(n.Statements, 0, newTEnv(env), n.Line)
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
			c.addConstraint(&Constraint{T: l.m, Line: l.line, Message: "{t}は性質「" + Mappable + "」を持っていません(「の 結果」が使えません)",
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
		c.checkArg(at, p.T, line, name, p.Part)
	}
	return t.Result
}

func (c *Checker) checkArg(actual, expected Type, line Pos, name, part string) {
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
		c.checkArg(g.t, pt, n.Line, n.Name, g.part)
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
