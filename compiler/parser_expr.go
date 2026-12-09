// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 式と型の形(パターン)を読む。Python 版の相手は suru_lang/parser.py。

import (
	"sort"
	"strings"
)

func toPattern(node Node, line Pos) Param {
	var vs []Node
	if l, ok := node.(*ListLit); ok {
		vs = l.Items
	} else {
		vs = []Node{node}
	}
	for _, v := range vs {
		if vv, ok := v.(*Var); ok && !vv.Quoted && isAllHiragana(vv.Name) && vv.Name != "それぞれ" {
			panic(hiraganaNameError(vv.Name, vv.Line))
		}
	}
	if v, ok := node.(*Var); ok {
		return Param{Name: v.Name}
	}
	if l, ok := node.(*ListLit); ok {
		var names []string
		all := true
		for _, i := range l.Items {
			if v, ok := i.(*Var); ok {
				names = append(names, v.Name)
			} else {
				all = false
			}
		}
		if all {
			return Param{Names: names, List: true}
		}
	}
	raise(line, "引数の名前には名前か「名前 と 名前」しか書けません")
	return Param{}
}

func checkParams(params []Param, line Pos) {
	seen := map[string]bool{}
	for _, p := range params {
		names := p.Names
		if !p.List {
			names = []string{p.Name}
		}
		for _, n := range names {
			if seen[n] {
				raisef(line, "引数名「%s」が重複しています", n)
			}
			seen[n] = true
		}
	}
}

func patternBinders(pat Node) []string {
	switch p := pat.(type) {
	case *PBind:
		return []string{p.Name}
	case *PCtor:
		var out []string
		for _, q := range p.Items {
			out = append(out, patternBinders(q)...)
		}
		return out
	case *PSeq:
		var out []string
		for _, q := range p.Items {
			out = append(out, patternBinders(q)...)
		}
		return out
	case *PNamed:
		var out []string
		for _, f := range p.Fields {
			out = append(out, patternBinders(f.Value)...)
		}
		return out
	}
	return nil
}

func checkPattern(pat Node, line Pos) {
	names := patternBinders(pat)
	cnt := map[string]int{}
	for _, n := range names {
		cnt[n]++
	}
	for _, n := range names {
		if cnt[n] > 1 {
			raisef(line, "パターンの中で名前「%s」が2回使われています", n)
		}
	}
	var walk func(p Node)
	walk = func(p Node) {
		switch q := p.(type) {
		case *PCtor:
			info, _ := curCtx.Ctors.Get(q.Ctor)
			if len(q.Items) != len(info.Fields) {
				raisef(line, "「%s」のパターンには%d個の名前が必要です(書かれているのは%d個)", q.Ctor, len(info.Fields), len(q.Items))
			}
			for _, x := range q.Items {
				walk(x)
			}
		case *PSeq:
			for _, x := range q.Items {
				walk(x)
			}
		case *PNamed:
			for _, f := range q.Fields {
				if q.HasCtor {
					info, _ := curCtx.Ctors.Get(q.Ctor)
					if !contains(info.Fields, f.Name) {
						raisef(line, "「%s」には「%s」というフィールドがありません", q.Ctor, f.Name)
					}
				}
				walk(f.Value)
			}
		}
	}
	walk(pat)
}

func contains(xs []string, x string) bool {
	for _, y := range xs {
		if y == x {
			return true
		}
	}
	return false
}

func checkExhaustive(cases []Case, line Pos, fname string) {
	names := map[string]bool{}
	for _, c := range cases {
		if c.Guard != nil {
			continue
		}
		switch p := c.Pat.(type) {
		case *PCtor:
			names[p.Ctor] = true
			continue
		case *PNamed:
			if p.HasCtor && p.Ctor != "" {
				names[p.Ctor] = true
				continue
			}
		case *PValue:
			if v, ok := p.Expr.(*Var); ok && isNullary(v.Name) {
				names[v.Name] = true
				continue
			}
		}
		return
	}
	types := map[string]bool{}
	var tname string
	for n := range names {
		info, _ := curCtx.Ctors.Get(n)
		types[info.Type] = true
		tname = info.Type
	}
	if len(types) != 1 {
		return
	}
	all, _ := curCtx.Types.Get(tname)
	var missing []string
	for _, c := range all {
		if !names[c] {
			missing = append(missing, c)
		}
	}
	if len(missing) > 0 && fname != "" {
		raisef(line, "「%s」に「%s」の場合の定義がありません", fname, strings.Join(missing, "」「"))
	}
	if len(missing) > 0 {
		raisef(line, "「%s」の場合がありません(すべての形を書くか、最後に「そうでなければ …」を書いてください)", strings.Join(missing, "」「"))
	}
}

// --- 式の構文解析 ---

type ExprParser struct {
	tokens  []*Token
	pos     int
	stopSep bool
	inNamed bool
	noLogic bool
	// caseIndents は読んでいる場合分けの、場合の行の字下げ(外側から。分からなければ -1)
	caseIndents []*int
}

// sepIndent は i から続く区切りのうち、行の切れ目の区切りの字下げ(なければ -1)
func (p *ExprParser) sepIndent(i int) int {
	d := -1
	for i < len(p.tokens) && p.tokens[i].Kind == TokSep {
		if p.tokens[i].SepIndent > 0 {
			d = p.tokens[i].SepIndent - 1
		}
		i++
	}
	return d
}

// outerCaseHere は次が、外側の場合分けの場合と同じか浅い字下げの行か(この場合分けより浅いときだけ)
func (p *ExprParser) outerCaseHere(mine int) bool {
	d := p.sepIndent(p.pos)
	if d < 0 || mine < 0 || d >= mine {
		return false
	}
	for _, o := range p.caseIndents[:len(p.caseIndents)-1] {
		if *o >= 0 && d <= *o {
			return true
		}
	}
	return false
}

func newExprParser(tokens []*Token) *ExprParser { return &ExprParser{tokens: tokens} }

func (p *ExprParser) skip(i int) int {
	for i < len(p.tokens) && p.tokens[i].Kind == TokSep {
		i++
	}
	return i
}

func (p *ExprParser) peek(k int) *Token {
	i := p.skip(p.pos)
	for n := 0; n < k; n++ {
		i = p.skip(i + 1)
	}
	if i < len(p.tokens) {
		return p.tokens[i]
	}
	return nil
}

func (p *ExprParser) peek0() *Token { return p.peek(0) }

func (p *ExprParser) next() *Token {
	i := p.skip(p.pos)
	if i >= len(p.tokens) {
		var last Pos
		if len(p.tokens) > 0 {
			last = p.tokens[len(p.tokens)-1].Line
		}
		raise(last, "式が途中で終わっています")
	}
	p.pos = i + 1
	return p.tokens[i]
}

func (p *ExprParser) sepHere() bool {
	return p.pos < len(p.tokens) && p.tokens[p.pos].Kind == TokSep
}

func (p *ExprParser) sepStop() bool { return p.stopSep && p.sepHere() }

func (p *ExprParser) lastLine() Pos {
	if len(p.tokens) == 0 {
		return Pos{}
	}
	k := p.pos
	if k > len(p.tokens)-1 {
		k = len(p.tokens) - 1
	}
	return p.tokens[k].Line
}

// 書き方を案内するエラー(#155)
const (
	eachLambdaMessage = "「それぞれ」の後には「…する」で終わる関数の名前を書きます" +
		"(無名関数を使うときは「xs を （x を 受け取って … を 返すこと） で 写像する」と書きます)"
	matchCallMessage = "「もし 値 が」の場合分けで値に呼び出しを書くときは、括弧で囲んでください" +
		"(「もし （s を JSON解析する） が」のように書きます)"
	provisoIndentMessage = "「ただし」は、付け足す定義の行と同じ字下げで書いてください(字下げした行は前の行の続きとして読みます)"
)

func (p *ExprParser) parseAll() Node {
	e := p.expr()
	if t := p.peek0(); t != nil {
		if t.Kind == TokRp {
			raise(t.Line, "対応する「(」のない「)」があります")
		}
		if isKw(t, KwIjou) {
			raise(t.Line, "対応する「もし 値 が」の場合分けか「以下の手順です」のない「"+KwIjou+"」があります")
		}
		if isKw(t, KwProviso) && p.sepIndent(p.pos) >= 0 {
			raise(t.Line, provisoIndentMessage) // 字下げした行の頭の「ただし」
		}
		raise(t.Line, "余分な「"+t.Value()+"」があります")
	}
	return e
}

func (p *ExprParser) expr() Node {
	if isKw(p.peek0(), KwIf) {
		ifTok := p.next()
		start := p.pos
		if m := p.matchRest(ifTok.Line); m != nil {
			return m
		}
		p.pos = start
		cond := p.expr()
		t := p.next()
		if !isKw(t, KwThen) {
			if _, ok := cond.(*Call); ok && isKw(t, KwGa) {
				raise(t.Line, matchCallMessage)
			}
			raise(t.Line, "「もし」の後に「ならば」が必要です")
		}
		then := p.expr()
		t = p.next()
		if !isKw(t, KwElse) {
			raise(t.Line, "「ならば」の後に「そうでなければ」が必要です")
		}
		other := p.expr()
		return &If{cond, then, other}
	}
	return p.logicChain()
}

func (p *ExprParser) logicChain() Node {
	left := p.andChain()
	for isKw(p.peek0(), KwMataha) && !p.sepStop() && !p.noLogic {
		t := p.next()
		left = &BinOp{KwMataha, left, p.andChain(), t.Line}
	}
	return left
}

func (p *ExprParser) andChain() Node {
	left := p.pipeline(nil, false)
	for isKw(p.peek0(), KwKatsu) && !p.sepStop() && !p.noLogic {
		t := p.next()
		left = &BinOp{KwKatsu, left, p.pipeline(nil, false), t.Line}
	}
	return left
}

func (p *ExprParser) callAhead(k int, stops ...string) bool {
	i := p.skip(p.pos)
	for n := 0; n < k; n++ {
		i = p.skip(i + 1)
	}
	depth := 0
	stopSet := setOf(append(stops, KwThen, KwElse, KwTowa)...)
	for i < len(p.tokens) {
		t := p.tokens[i]
		switch {
		case t.Kind == TokLp:
			depth++
		case t.Kind == TokRp:
			depth--
			if depth < 0 {
				return false
			}
		case depth == 0:
			if t.Kind == TokPeriod || (t.Kind == TokKw && stopSet[t.S]) {
				return false
			}
			if t.Kind == TokSep && p.stopSep {
				return false
			}
			if t.Kind == TokCall {
				return true
			}
		}
		i++
	}
	return false
}

func (p *ExprParser) pipeline(piped Node, hasPiped bool) Node {
	for {
		var args Args
		for {
			t := p.peek0()
			if t == nil || t.Kind == TokRp || t.Kind == TokPeriod || (t.Kind == TokKw && continuationKeywords[t.S]) {
				break
			}
			var value Node
			if t.Kind == TokCall && t.Form == Shita {
				p.next()
				res := p.peek0()
				if res == nil || res.Kind != TokWord || (res.S != Result && res.S != Content) {
					raise(t.Line, "「"+strings.TrimSuffix(t.S, Suru)+"した」の後には「結果」か「中身」を書いてください")
				}
				p.next()
				if hasPiped {
					args = mergePiped(args, piped, WO)
				}
				value = &Run{&Call{t.S, args, t.Line}, t.Line, res.S == Content, ""}
				args, piped, hasPiped = nil, nil, false
			} else if t.Kind == TokCall && t.Form != Koto {
				break
			} else if t.Kind == TokCall {
				p.next()
				if !isPart(p.peek0(), "") {
					if hasPiped {
						key := WO
						if isPredicate(t.S) {
							key = GA
						}
						args = mergePiped(args, piped, key)
					}
					return &Ref{t.S, args, t.Line}
				}
				value = &Ref{t.S, nil, t.Line}
			} else if isKw(t, KwLambda) {
				p.next()
				if hasPiped {
					raise(t.Line, "「して」の後に「受け取って」は書けません")
				}
				value = p.lambdaRest(args, t.Line)
				args = nil
			} else {
				value = p.listExpr()
			}
			part := p.peek0()
			if isKw(part, KwGa) && p.predicateAhead(1) {
				part = tok(TokPart, GA, part.Line)
			}
			if isPart(part, "") {
				if part.S == WO && isKw(p.peek(1), KwReturn) {
					if len(args) > 0 || hasPiped {
						raise(part.Line, "「返すこと」の前には値を1つだけ書いてください")
					}
					return value
				}
				p.next()
				if args.Has(part.S) {
					raise(part.Line, "助詞「"+part.S+"」が1つの呼び出しで2回使われています")
				}
				args = append(args, Arg{part.S, value})
				continue
			}
			if len(args) > 0 || hasPiped {
				line := p.lastLine()
				if part != nil {
					line = part.Line
				}
				if _, ok := value.(*Lambda); ok && args.hasEach() {
					raise(line, eachLambdaMessage)
				}
				raise(line, "値の後に助詞(を・に・で・から・へ・より)か「…する」が必要です")
			}
			return value
		}
		t := p.peek0()
		if t == nil || t.Kind != TokCall {
			line := p.lastLine()
			if t != nil {
				line = t.Line
			}
			if hasPiped {
				raise(line, "「して」の後は「…する」で終わる必要があります")
			}
			if len(args) > 0 {
				raise(line, "助詞の後に「…する」が必要です")
			}
			raise(line, "式がありません")
		}
		p.next()
		if hasPiped {
			key := WO
			if isPredicate(t.S) {
				key = GA
			}
			args = mergePiped(args, piped, key)
		}
		call := &Call{t.S, args, t.Line}
		piped = call
		hasPiped = true
		if t.Form == Suru {
			if t.Negated {
				return &Not{call, t.Line}
			}
			return call
		}
		if t.Form == Shitekara {
			cont := p.pipeline(&Var{Name: Hole, Line: t.Line}, true)
			return &Chain{call, cont, t.Line}
		}
		if t.Form == Shita {
			raise(t.Line, "「した」の後には「結果」か「中身」を書いてください")
		}
	}
}

func (p *ExprParser) matchRest(line Pos) Node {
	var pat, guard, subject Node
	firstPat := 0
	err := try(func() {
		items := []Node{p.additive()}
		for isKw(p.peek0(), KwTo) {
			p.next()
			items = append(items, p.additive())
		}
		if len(items) == 1 {
			subject = items[0]
		} else {
			subject = &ListLit{items}
		}
		if isKw(p.peek0(), KwNo) && isCtor(p.peek(1)) {
			no := p.next()
			subject = &Construct{p.next().S, items, no.Line}
		}
		if !isKw(p.peek0(), KwGa) {
			subject = nil
			return
		}
		p.next()
		firstPat = p.pos
		pat = p.pattern()
		guard = p.guard()
	})
	if err != nil || subject == nil {
		return nil
	}
	if !isKw(p.peek0(), KwThen) {
		return nil
	}
	var cases []Case
	var deflt Node
	here := p.sepIndent(firstPat)
	p.caseIndents = append(p.caseIndents, &here)
	defer func() { p.caseIndents = p.caseIndents[:len(p.caseIndents)-1] }()
	for {
		checkPattern(pat, p.peek0().Line)
		p.next()
		cases = append(cases, Case{pat, guard, p.caseBody()})
		t := p.peek0()
		if isKw(t, KwIjou) {
			p.next() // 「以上」: この場合分けを閉じる
			break
		}
		if p.outerCaseHere(here) {
			break // 外側の場合分けの字下げの行: この場合分けはここまで
		}
		if isKw(t, KwElse) {
			p.next()
			deflt = p.caseBody()
			if isKw(p.peek0(), KwIjou) {
				p.next()
			}
			break
		}
		if t == nil || t.Kind == TokRp || t.Kind == TokPeriod || !p.sepHere() {
			break
		}
		if here < 0 {
			here = p.sepIndent(p.pos)
		}
		pat = p.pattern()
		guard = p.guard()
		t = p.peek0()
		if !isKw(t, KwThen) {
			l := p.lastLine()
			if t != nil {
				l = t.Line
			}
			raise(l, "場合の後に「ならば」が必要です")
		}
	}
	if deflt == nil {
		checkExhaustive(cases, line, "")
	}
	return &Match{subject, cases, deflt, line, ""}
}

func (p *ExprParser) caseBody() Node {
	save := p.stopSep
	p.stopSep = true
	defer func() { p.stopSep = save }()
	return p.expr()
}

func (p *ExprParser) comparesAt(k int) bool {
	t := p.peek(k)
	return isKw(t, KwGa) || (t != nil && t.Kind == TokOp && compareOps[t.S])
}

var compareOps = setOf("==", "!=", "<", ">", "<=", ">=")

func (p *ExprParser) atNamed() bool {
	t0, t1 := p.peek0(), p.peek(1)
	return t0 != nil && t0.Kind == TokWord && isKw(t1, KwWa)
}

func (p *ExprParser) pattern() Node {
	if p.atNamed() {
		return p.namedPattern()
	}
	if c := p.tryCtorPattern(); c != nil {
		return c
	}
	save := p.noLogic
	p.noLogic = true
	defer func() { p.noLogic = save }()
	return &PValue{p.listExpr()}
}

func (p *ExprParser) guard() Node {
	if !isKw(p.peek0(), KwKatsu) {
		return nil
	}
	p.next()
	save := p.noLogic
	p.noLogic = false
	defer func() { p.noLogic = save }()
	return p.logicChain()
}

func (p *ExprParser) paramPattern() Node {
	if p.atNamed() {
		return p.namedPattern()
	}
	if c := p.tryCtorPattern(); c != nil {
		return c
	}
	items := []Node{p.patternItem()}
	for isKw(p.peek0(), KwTo) {
		p.next()
		items = append(items, p.patternItem())
	}
	if len(items) == 1 {
		return items[0]
	}
	return &PSeq{items}
}

func (p *ExprParser) tryCtorPattern() Node {
	start := p.pos
	var items []Node
	err := try(func() {
		items = []Node{p.patternItem()}
		for isKw(p.peek0(), KwTo) {
			p.next()
			items = append(items, p.patternItem())
		}
	})
	if err != nil {
		p.pos = start
		return nil
	}
	if (isKw(p.peek0(), KwNo) || isKw(p.peek0(), KwToiu)) && isCtor(p.peek(1)) {
		// 「s の JSON文字列」「s という JSON文字列」(パターンでは「という」も書ける)
		no := p.next()
		return &PCtor{p.next().S, items, no.Line}
	}
	if len(items) == 1 {
		if c, ok := items[0].(*PCtor); ok {
			return c
		}
	}
	p.pos = start
	return nil
}

func (p *ExprParser) patternItem() Node {
	t := p.next()
	if t.Kind == TokWord {
		if isNullary(t.S) {
			return &PCtor{t.S, nil, t.Line}
		}
		if !t.Quoted && isAllHiragana(t.S) {
			panic(hiraganaNameError(t.S, t.Line))
		}
		return &PBind{t.S}
	}
	if t.Kind == TokNum {
		return &PValue{&Num{Value: t.N}}
	}
	if t.Kind == TokStr {
		return &PValue{&Str{Value: t.S}}
	}
	if t.Kind == TokOp && t.S == "-" && p.peek0() != nil && p.peek0().Kind == TokNum {
		return &PValue{&Num{Value: p.next().N.Neg()}}
	}
	if t.Kind == TokLp {
		save := p.stopSep
		p.stopSep = false
		inner := p.pattern()
		p.stopSep = save
		cl := p.next()
		if cl.Kind != TokRp {
			raise(cl.Line, "「)」が必要です")
		}
		return inner
	}
	raise(t.Line, "パターンに「"+t.Value()+"」は書けません")
	return nil
}

func (p *ExprParser) namedPattern() Node {
	line := p.peek0().Line
	var fields []FieldVal
	for {
		name := p.next()
		p.next()
		for _, f := range fields {
			if f.Name == name.Value() {
				raise(name.Line, "「"+name.Value()+"」が2回書かれています")
			}
		}
		fields = append(fields, FieldVal{name.Value(), p.patternItem()})
		if p.namedContinues() {
			p.next()
			continue
		}
		break
	}
	pn := &PNamed{Fields: fields, Line: line}
	if (isKw(p.peek0(), KwNo) || isKw(p.peek0(), KwToiu)) && isCtor(p.peek(1)) {
		p.next()
		pn.Ctor = p.next().S
		pn.HasCtor = true
	}
	return pn
}

func (p *ExprParser) namedContinues() bool {
	t2 := p.peek(2)
	return isPart(p.peek0(), "で") && p.peek(1) != nil && p.peek(1).Kind == TokWord && isKw(t2, KwWa)
}

func (p *ExprParser) namedConstruct() Node {
	line := p.peek0().Line
	var fields []FieldVal
	for {
		name := p.next()
		p.next()
		for _, f := range fields {
			if f.Name == name.Value() {
				raise(name.Line, "「"+name.Value()+"」が2回書かれています")
			}
		}
		p.inNamed = true
		var value Node
		func() {
			defer func() { p.inNamed = false }()
			value = p.comparison()
		}()
		if isKw(p.peek0(), KwDake) && !p.sepStop() {
			p.next()
			value = &ListLit{[]Node{value}} // 「誤群 は 404 だけ で …」
		}
		fields = append(fields, FieldVal{name.Value(), value})
		if p.namedContinues() {
			p.next()
			continue
		}
		break
	}
	last := fields[len(fields)-1]
	if f, ok := last.Value.(*Field); ok && !isKw(p.peek0(), KwNo) {
		fields[len(fields)-1] = FieldVal{last.Name, f.Target}
		return &Update{&Var{Name: f.Name, Line: f.Line}, fields, line}
	}
	if !isKw(p.peek0(), KwNo) {
		raise(line, "「名前 は 値」の後に「の 型名」が必要です(例: 横 は 3 で 縦 は 4 の 点)")
	}
	p.next()
	t := p.peek0()
	if isCtor(t) {
		p.next()
		return &NamedConstruct{t.S, fields, line}
	}
	return &Update{p.atom(), fields, line}
}

func (p *ExprParser) lambdaRest(args Args, line Pos) Node {
	var params []Param
	for _, a := range args {
		pp := toPattern(a.Value, line)
		pp.Part = a.Part
		params = append(params, pp)
	}
	checkParams(params, line)
	body := p.expr()
	t := p.peek0()
	if t == nil {
		raise(p.lastLine(), "「受け取って」の後は「… を 返すこと」で終わる必要があります")
	}
	p.next()
	if !isPart(t, WO) || !isKw(p.peek0(), KwReturn) {
		raise(t.Line, "「受け取って」の後は「… を 返すこと」で終わる必要があります")
	}
	p.next()
	return &Lambda{params, body, line}
}

func (p *ExprParser) listExpr() Node {
	if p.atNamed() {
		return p.namedConstruct()
	}
	items := []Node{p.logic()}
	for isKw(p.peek0(), KwTo) && !p.sepStop() {
		p.next()
		items = append(items, p.logic())
	}
	if isKw(p.peek0(), KwDake) && !p.sepStop() {
		t := p.next()
		if len(items) > 1 {
			raise(t.Line, "「だけ」は値1つの後に書きます(「404 だけ」は要素が1つのリスト)。2つ以上なら「と」で並べるだけで書けます")
		}
		return &ListLit{items}
	}
	if isKw(p.peek0(), KwNo) && isCtor(p.peek(1)) && !p.sepStop() {
		no := p.next()
		node := &Construct{p.next().S, items, no.Line}
		if isKw(p.peek0(), KwTo) {
			raise(no.Line, "組を「と」で並べるときは、（1 と 2 の 点） と （3 と 4 の 点） のように括弧で囲んでください")
		}
		return node
	}
	if len(items) == 1 {
		return items[0]
	}
	return &ListLit{items}
}

func (p *ExprParser) logic() Node {
	left := p.conjunction()
	for isKw(p.peek0(), KwMataha) && !p.sepStop() && !p.noLogic && !p.callAhead(1, KwMataha) {
		t := p.next()
		left = &BinOp{KwMataha, left, p.conjunction(), t.Line}
	}
	return left
}

func (p *ExprParser) conjunction() Node {
	left := p.comparison()
	for isKw(p.peek0(), KwKatsu) && !p.sepStop() && !p.noLogic && !p.callAhead(1, KwKatsu, KwMataha) {
		t := p.next()
		left = &BinOp{KwKatsu, left, p.comparison(), t.Line}
	}
	return left
}

var predStops = setOf(KwThen, KwElse, KwGa, KwTowa, KwKatsu, KwMataha)

func (p *ExprParser) predicateAhead(k int) bool {
	i := p.skip(p.pos)
	for n := 0; n < k; n++ {
		i = p.skip(i + 1)
	}
	depth := 0
	for i < len(p.tokens) {
		t := p.tokens[i]
		switch {
		case t.Kind == TokLp:
			depth++
		case t.Kind == TokRp:
			depth--
			if depth < 0 {
				return false
			}
		case depth == 0:
			if t.Kind == TokPeriod || (t.Kind == TokKw && predStops[t.S]) {
				return false
			}
			if t.Kind == TokSep && p.stopSep {
				return false
			}
			if t.Kind == TokCall {
				if t.Form == Koto && i+1 < len(p.tokens) && p.tokens[i+1].Kind == TokPart {
					i++
					continue
				}
				return isPredicate(t.S) && t.Form == Suru
			}
		}
		i++
	}
	return false
}

func (p *ExprParser) comparison() Node {
	left := p.additive()
	if isKw(p.peek0(), KwNo) && isCtor(p.peek(1)) && p.comparesAt(2) {
		no := p.next()
		left = &Construct{p.next().S, []Node{left}, no.Line}
	}
	t := p.peek0()
	if p.sepStop() {
		return left
	}
	if isKw(t, KwGa) && !p.predicateAhead(1) {
		p.next()
		right := p.additive()
		if isKw(p.peek0(), KwNo) && isCtor(p.peek(1)) {
			no := p.next()
			right = &Construct{p.next().S, []Node{right}, no.Line}
		}
		return &BinOp{"==", left, right, t.Line}
	}
	if t != nil && t.Kind == TokOp && compareOps[t.S] {
		p.next()
		right := p.additive()
		return &BinOp{t.S, left, right, t.Line}
	}
	return left
}

func (p *ExprParser) additive() Node {
	left := p.term()
	for {
		t := p.peek0()
		if t == nil || t.Kind != TokOp || (t.S != "+" && t.S != "-") || p.sepStop() {
			return left
		}
		p.next()
		left = &BinOp{t.S, left, p.term(), t.Line}
	}
}

func (p *ExprParser) term() Node {
	left := p.unary()
	for {
		t := p.peek0()
		if t == nil || t.Kind != TokOp || (t.S != "*" && t.S != "/" && t.S != "%") || p.sepStop() {
			return left
		}
		p.next()
		left = &BinOp{t.S, left, p.unary(), t.Line}
	}
}

func (p *ExprParser) unary() Node {
	t := p.peek0()
	if t != nil && t.Kind == TokOp && t.S == "-" {
		p.next()
		return &Neg{p.unary()}
	}
	return p.power()
}

func (p *ExprParser) power() Node {
	base := p.postfix()
	t := p.peek0()
	if t != nil && t.Kind == TokOp && t.S == "^" && !p.sepStop() {
		p.next()
		return &BinOp{"^", base, p.unary(), t.Line}
	}
	return base
}

func sortedProps() string {
	var ps []string
	for k := range properties {
		ps = append(ps, k)
	}
	sort.Strings(ps)
	return strings.Join(ps, "・")
}

func (p *ExprParser) postfix() Node {
	node := p.atom()
	for isKw(p.peek0(), KwNo) && !p.sepStop() {
		nxt := p.peek(1)
		if isCtor(nxt) || (p.inNamed && nxt != nil && nxt.Kind == TokLp) {
			break
		}
		no := p.next()
		name := p.next()
		if name.Kind != TokWord {
			raise(no.Line, "「の」の後には "+sortedProps()+" かフィールドの名前を書いてください")
		}
		switch {
		case name.S == "それぞれ":
			node = &Each{node, no.Line}
		case properties[name.S]:
			node = &Prop{node, name.S, no.Line}
		default:
			node = &Field{node, name.S, no.Line}
		}
	}
	return node
}

func (p *ExprParser) parenBlock(open *Token) Node {
	depth, i, isBlock := 0, p.pos, false
	found := false
	for i < len(p.tokens) {
		t := p.tokens[i]
		if t.Kind == TokLp {
			depth++
		} else if t.Kind == TokRp {
			if depth == 0 {
				found = true
				break
			}
			depth--
		} else if depth == 0 && (t.Kind == TokPeriod || isKw(t, KwTowa)) {
			isBlock = true
		}
		i++
	}
	if !found {
		raise(open.Line, "「(」に対応する「)」がありません")
	}
	if !isBlock {
		return nil
	}
	inner := append(append([]*Token{}, p.tokens[p.pos:i]...), tok(TokPeriod, Period, open.Line))
	p.pos = i + 1
	sentences := splitSentences(inner)
	if len(sentences) == 0 {
		raise(open.Line, "括弧の中に式がありません")
	}
	var nodes []*LNode
	for _, s := range sentences {
		nodes = append(nodes, &LNode{Line: &Line{Indent: 0, Tokens: s, Number: s[0].Line, Closed: true}})
	}
	return parseBlock(nodes)
}

func (p *ExprParser) parenDo(open *Token) Node {
	depth, i := 0, p.pos
	found := false
	for i < len(p.tokens) {
		t := p.tokens[i]
		if t.Kind == TokLp {
			depth++
		} else if t.Kind == TokRp {
			if depth == 0 {
				found = true
				break
			}
			depth--
		}
		i++
	}
	if !found {
		raise(open.Line, "「(」に対応する「)」がありません")
	}
	inner := append(append([]*Token{}, p.tokens[p.pos:i]...), tok(TokPeriod, Period, open.Line))
	p.pos = i + 1
	var nodes []*LNode
	for _, x := range splitSentences(inner) {
		x = stripSeps(x)
		if len(x) > 0 {
			nodes = append(nodes, &LNode{Line: &Line{Indent: 0, Tokens: x, Number: x[0].Line, Closed: true}})
		}
	}
	if len(nodes) == 0 {
		raise(open.Line, "手順の中に文がありません")
	}
	return parseDo(nodes, open.Line)
}

func (p *ExprParser) atom() Node {
	t := p.next()
	switch t.Kind {
	case TokNum:
		return &Num{t.N, t.Line}
	case TokStr:
		return &Str{t.S, t.Line}
	case TokDo:
		// 「以下の手順です」+ 文 + 「以上」
		d := parseDo(t.Do, t.Line)
		d.(*Do).IO = t.Form == KwIkaIO
		return d
	case TokWord:
		var nxt *Token
		if p.pos < len(p.tokens) {
			nxt = p.tokens[p.pos]
		}
		if (t.S == Tejun || t.S == TejunIO) && !t.Quoted && nxt != nil && nxt.Kind == TokLp {
			p.next()
			d := p.parenDo(nxt)
			d.(*Do).IO = t.S == TejunIO
			return d
		}
		return &Var{t.S, t.Line, t.Quoted}
	case TokLp:
		if b := p.parenBlock(t); b != nil {
			return b
		}
		save := p.stopSep
		p.stopSep = false
		inner := p.expr()
		p.stopSep = save
		cl := p.next()
		if cl.Kind != TokRp {
			raise(cl.Line, "「)」が必要です")
		}
		return inner
	case TokCall:
		if t.Form == Koto {
			return &Ref{t.S, nil, t.Line}
		}
	}
	raise(t.Line, "ここに「"+t.Value()+"」は書けません")
	return nil
}
