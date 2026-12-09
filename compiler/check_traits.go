// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 性質(トレイト)の実装の決め方。Python 版の相手は suru_lang/check.py。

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

func (c *Checker) addConstraint(k *Constraint, env *TEnv) {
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
				result = c.solveBind(r, k, env)
			case "map":
				result = c.solveMap(r, k, env)
			case "wrap":
				result = c.solveWrap(r, k, env)
			case "flatten":
				result = c.solveFlatten(r, k, env)
			case "item":
				result = c.solveItem(r, k, env)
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
