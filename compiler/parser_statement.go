// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 文と定義を読み、プログラム全体を組み立てる。Python 版の相手は suru_lang/parser.py。

import (
	"fmt"
	"sort"
	"strings"
)

// --- 文 ---

func parseDefinitionHead(tokens []*Token, line Pos) (string, []Param, bool) {
	tokens = nosep(tokens)
	if len(tokens) == 0 {
		raise(line, "「とは」の前に定義する名前が必要です")
	}
	last := tokens[len(tokens)-1]
	if last.Kind == TokCall && isPredicate(last.S) {
		if last.Negated {
			raise(last.Line, "述語は「…である」の形で定義してください(「…でない」は自動で使えます)")
		}
		nt := make([]*Token, len(tokens))
		for i, t := range tokens {
			if isKw(t, KwGa) {
				nt[i] = tok(TokPart, GA, t.Line)
			} else {
				nt[i] = t
			}
		}
		tokens = nt
	}
	for _, t := range tokens {
		if t.Kind == TokWord && !t.Quoted && isAllHiragana(t.S) && t.S != "それぞれ" {
			panic(hiraganaNameError(t.S, t.Line))
		}
	}
	if last.Kind == TokWord && len(tokens) == 1 {
		return last.S, nil, false
	}
	if last.Kind != TokCall || last.Form != Suru {
		panic(notSuruError(last))
	}
	for _, t := range tokens[:len(tokens)-1] {
		if isPatternToken(t) {
			return last.S, parsePatternHead(tokens[:len(tokens)-1], line), true
		}
	}
	var params []Param
	var names []string
	var prev *Token
	for _, t := range tokens[:len(tokens)-1] {
		switch {
		case t.Kind == TokWord:
			if len(names) > 0 && !isKw(prev, KwTo) {
				raise(t.Line, "引数名の後には助詞(を・に・で・から・へ・より)が必要です")
			}
			names = append(names, t.S)
		case isKw(t, KwTo):
			if len(names) == 0 || prev.Kind != TokWord {
				raise(t.Line, "「と」の前に引数名が必要です")
			}
		case t.Kind == TokPart:
			if len(names) == 0 || prev.Kind != TokWord {
				raise(t.Line, "助詞「"+t.S+"」の前に引数名が必要です")
			}
			for _, q := range params {
				if q.Part == t.S {
					raise(t.Line, "助詞「"+t.S+"」が2回使われています(1つの関数で各助詞は1回まで)")
				}
			}
			if len(names) == 1 {
				params = append(params, Param{Part: t.S, Name: names[0]})
			} else {
				params = append(params, Param{Part: t.S, Names: names, List: true})
			}
			names = nil
		default:
			raise(t.Line, "引数名に「"+t.Value()+"」は使えません")
		}
		prev = t
	}
	if len(names) > 0 {
		raise(line, "引数名の後には助詞(を・に・で・から・へ・より)が必要です")
	}
	checkParams(params, line)
	return last.S, params, true
}

func isPatternToken(t *Token) bool {
	switch t.Kind {
	case TokNum, TokStr, TokLp, TokRp, TokOp:
		return true
	}
	if t.Kind == TokKw && (t.S == KwNo || t.S == KwWa) {
		return true
	}
	return t.Kind == TokWord && isNullary(t.S)
}

func parsePatternHead(tokens []*Token, line Pos) []Param {
	type seg struct {
		part string
		toks []*Token
	}
	var segments []seg
	var cur []*Token
	depth := 0
	for k, t := range tokens {
		if t.Kind == TokLp {
			depth++
		} else if t.Kind == TokRp {
			depth--
		}
		namedAnd := isPart(t, "で") && k+2 < len(tokens) && tokens[k+1].Kind == TokWord && isKw(tokens[k+2], KwWa)
		if t.Kind == TokPart && depth == 0 && !namedAnd {
			if len(cur) == 0 {
				raise(t.Line, "助詞「"+t.S+"」の前に引数が必要です")
			}
			for _, s := range segments {
				if s.part == t.S {
					raise(t.Line, "助詞「"+t.S+"」が2回使われています(1つの関数で各助詞は1回まで)")
				}
			}
			segments = append(segments, seg{t.S, cur})
			cur = nil
		} else {
			cur = append(cur, t)
		}
	}
	if len(cur) > 0 {
		raise(cur[len(cur)-1].Line, "引数の後には助詞(を・に・で・から・へ・より)が必要です")
	}
	var params []Param
	var pats []Node
	for _, s := range segments {
		parser := newExprParser(s.toks)
		pat := parser.paramPattern()
		if rest := parser.peek0(); rest != nil {
			raise(rest.Line, "引数のパターンに「"+rest.Value()+"」は書けません")
		}
		params = append(params, Param{Part: s.part, Pat: pat})
		pats = append(pats, pat)
	}
	checkPattern(&PSeq{pats}, line)
	return params
}

func paramToPattern(p Param) Node {
	if p.Pat != nil {
		return p.Pat
	}
	if !p.List {
		return &PBind{p.Name}
	}
	var items []Node
	for _, n := range p.Names {
		items = append(items, &PBind{n})
	}
	return &PSeq{items}
}

func sortedParts(ps []string) []string {
	out := append([]string{}, ps...)
	sort.Strings(out)
	return out
}

func eqStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func paramParts(ps []Param) []string {
	out := make([]string, len(ps))
	for i, p := range ps {
		out[i] = p.Part
	}
	return out
}

func combineClauses(group []*Define) *Define {
	first := group[0]
	name := first.Name
	order := paramParts(first.Params)
	for _, d := range group[1:] {
		if !eqStrings(sortedParts(paramParts(d.Params)), sortedParts(order)) {
			o := strings.Join(order, "・")
			if o == "" {
				o = "なし"
			}
			raisef(d.Line, "「%s」の定義ごとに助詞が違います(場合ごとに定義するときは、どれも同じ助詞で書いてください。%d行目は「%s」)",
				name, first.Line.Line, o)
		}
	}
	slot := map[string]string{}
	for _, p := range order {
		slot[p] = "（" + p + "）"
	}
	var cases []Case
	for k, d := range group {
		pats := map[string]Node{}
		for _, p := range d.Params {
			pats[p.Part] = paramToPattern(p)
		}
		var items []Node
		allAny := true
		for _, p := range order {
			items = append(items, pats[p])
			if _, ok := pats[p].(*PBind); !ok {
				allAny = false
			}
		}
		var pat Node
		if len(items) == 1 {
			pat = items[0]
		} else {
			pat = &PSeq{items}
		}
		if k+1 < len(group) && allAny {
			raisef(d.Line, "「%s」のこの定義はどんな値にも当てはまるので、%d行目からの定義が使われません(決まった値や形の場合を先に書いてください)",
				name, group[k+1].Line.Line)
		}
		cases = append(cases, Case{pat, nil, d.Body})
	}
	var subject Node
	if len(order) == 1 {
		subject = &Var{Name: slot[order[0]], Line: first.Line}
		checkExhaustive(cases, first.Line, name)
	} else {
		var vs []Node
		for _, p := range order {
			vs = append(vs, &Var{Name: slot[p], Line: first.Line})
		}
		subject = &ListLit{vs}
	}
	body := &Match{subject, cases, nil, first.Line, name}
	var params []Param
	for _, p := range order {
		params = append(params, Param{Part: p, Name: slot[p]})
	}
	return &Define{name, params, body, true, first.Line, "", nil}
}

func mergeClauses(statements []Node) []Node {
	var out []Node
	seen := map[string]Pos{}
	i := 0
	isFn := func(s Node) (*Define, bool) {
		d, ok := s.(*Define)
		return d, ok && d.IsFunction
	}
	for i < len(statements) {
		s, ok := isFn(statements[i])
		if !ok {
			out = append(out, statements[i])
			i++
			continue
		}
		j := i + 1
		for j < len(statements) {
			d, ok := isFn(statements[j])
			if !ok || d.Name != s.Name {
				break
			}
			j++
		}
		var group []*Define
		for _, x := range statements[i:j] {
			group = append(group, x.(*Define))
		}
		if l, ok := seen[s.Name]; ok {
			raisef(s.Line, "「%s」は%d行目でも定義されています(場合ごとに定義するときは続けて書いてください)", s.Name, l.Line)
		}
		seen[s.Name] = s.Line
		allSimple := true
		for _, p := range s.Params {
			if !p.simple() {
				allSimple = false
			}
		}
		if len(group) == 1 && allSimple {
			out = append(out, s)
		} else {
			out = append(out, combineClauses(group))
		}
		i = j
	}
	return out
}

func mergeDefs(ds []*Define) []*Define {
	ns := mergeClauses(defNodes(ds))
	out := make([]*Define, len(ns))
	for i, n := range ns {
		out[i] = n.(*Define)
	}
	return out
}

func findTopLevel(tokens []*Token, value string) int {
	depth := 0
	for i, t := range tokens {
		switch {
		case t.Kind == TokLp:
			depth++
		case t.Kind == TokRp:
			depth--
		case depth == 0 && isKw(t, value):
			return i
		}
	}
	return -1
}

func indexOf(raw []*Token, t *Token) int {
	for i, x := range raw {
		if x == t {
			return i
		}
	}
	return -1
}

// withChildren は行のトークンに深い行を続ける。「以下の手順です」で終わる行なら、深い行(手順の文)を1つの DO トークンにする
func withChildren(tokens []*Token, children []*LNode) []*Token {
	ts := nosep(tokens)
	if len(children) > 0 && len(ts) > 0 && ts[len(ts)-1].Kind == TokKw && ikaWords[ts[len(ts)-1].S] {
		last := ts[len(ts)-1]
		k := indexOf(tokens, last)
		out := append([]*Token{}, tokens[:k]...)
		out = append(out, &Token{Kind: TokDo, S: last.S, Form: last.S, Line: last.Line, Do: children})
		return append(out, tokens[k+1:]...)
	}
	out := append([]*Token{}, tokens...)
	for _, c := range children {
		sep := tok(TokSep, "", c.Line.Number)
		sep.SepIndent = c.Line.Indent + 1
		out = append(out, sep)
		out = append(out, flatten(c)...)
	}
	return out
}

// parseTestBlock は「以下は「二倍」の試験です」+ 手順の文 + 「以上です」(#193)。引数のない手順の定義にする
func parseTestBlock(node *LNode, tokens []*Token) Node {
	head := tokens[0]
	if len(tokens) != 1 || !isTestHead(head) {
		for _, t := range tokens {
			if isTestHead(t) {
				raise(t.Line, "「"+t.S+"です」は1行に、それだけを書きます(手順の文は次の行から書き、最後に「"+KwIjou+"です」)")
			}
		}
	}
	if node.Line.Indent != 0 {
		raise(head.Line, "「"+head.S+"です」は一番外(字下げなし)に書いてください")
	}
	name := testHeadName(head)
	if strings.TrimSpace(name) == "" {
		raise(head.Line, "試験の名前を「」の中に書いてください(「以下は「二倍」の試験です」)")
	}
	do := parseDo(node.Children, node.Line.Number)
	return &Define{testPrefix + name, nil, do, true, node.Line.Number, name, nil}
}

// parseExample は「例えば （2 を 二倍する） は 4 です」(#193)。実際 = 期待 を確かめる、引数のない定義にする
func parseExample(node *LNode) Node {
	tokens := nosep(flatten(node))
	word := tokens[0]
	usage := "「" + KwExample + " （2 を 二倍する） は 4 です」のように、「" + KwExample + " 式 は 期待する値」と書きます"
	if node.Line.Indent != 0 {
		raise(word.Line, "「"+KwExample+"」の例は一番外(字下げなし)に、定義のすぐ下に書いてください")
	}
	rest := tokens[1:]
	wa := findTopLevel(rest, KwWa)
	if wa <= 0 || wa == len(rest)-1 {
		raise(word.Line, usage)
	}
	actual := newExprParser(rest[:wa]).parseAll()
	expected := newExprParser(rest[wa+1:]).parseAll()
	body := &BinOp{"==", actual, expected, word.Line}
	return &Define{fmt.Sprintf("%s%d", examplePrefix, node.Line.Number.Line), nil, body, true, node.Line.Number, "例", []Node{actual, expected}}
}

// IsTestDefine は試験のまとまりか例の定義か
func IsTestDefine(n Node) bool {
	d, ok := n.(*Define)
	return ok && d.Test != ""
}

// DropTests は試験のまとまりと例、それらのために読み込んだ「試験」を除く(通常のビルドと、読み込んだファイル)
func DropTests(program []Node) []Node {
	var out []Node
	for _, s := range program {
		if imp, ok := s.(*Import); (ok && imp.Test) || IsTestDefine(s) {
			continue
		}
		out = append(out, s)
	}
	return out
}

// nameExamples は例の名前を、すぐ上の定義の名前から決める(「二倍するの例」)。同じ名前の試験のまとまりが2つあればエラー
func nameExamples(statements []Node) {
	prev := ""
	seen := map[string]Pos{}
	for _, s := range statements {
		d, ok := s.(*Define)
		if !ok {
			continue
		}
		switch {
		case d.Example != nil:
			if prev != "" {
				d.Test = prev + "の例"
			} else {
				d.Test = "例"
			}
		case d.Test != "":
			if p, dup := seen[d.Test]; dup {
				raise(d.Line, fmt.Sprintf("「%s」の試験は%d行目にもあります(試験の名前は1つずつ違うものにしてください)", d.Test, p.Line))
			}
			seen[d.Test] = d.Line
		default:
			prev = d.Name
		}
	}
}

func parseStatement(node *LNode) Node {
	raw := node.Line.Tokens
	tokens := nosep(raw)
	if len(tokens) == 1 && isKw(tokens[0], KwIjou) {
		raise(tokens[0].Line, "対応する「以下の手順です」のない「"+KwIjou+"」があります")
	}
	for _, t := range tokens {
		if isTestHead(t) {
			return parseTestBlock(node, tokens)
		}
	}
	if tokens[0].Kind == TokWord && !tokens[0].Quoted && tokens[0].S == KwExample {
		return parseExample(node)
	}
	if isKw(tokens[0], KwSorekara) {
		rest := raw[indexOf(raw, tokens[0])+1:]
		inner := &LNode{&Line{Indent: node.Line.Indent, Tokens: rest, Number: node.Line.Number, Closed: node.Line.Closed}, node.Children}
		if len(nosep(flatten(inner))) == 0 {
			raise(tokens[0].Line, "「それから」の後に文が必要です")
		}
		stmt := parseStatement(inner)
		switch stmt.(type) {
		case *Define, *Proviso, *Sequel:
			raise(tokens[0].Line, "「それから」の後には行うこと(式)を書いてください")
		}
		if isTopLevelOnly(stmt) {
			raise(tokens[0].Line, "「それから」の後には行うこと(式)を書いてください")
		}
		return &Sequel{stmt, tokens[0].Line}
	}
	if isKw(tokens[0], KwProviso) {
		rest := raw[indexOf(raw, tokens[0])+1:]
		if len(nosep(rest)) == 0 {
			raise(tokens[0].Line, "「ただし」の後に定義が必要です")
		}
		inner := &LNode{&Line{Indent: node.Line.Indent, Tokens: rest, Number: node.Line.Number, Closed: node.Line.Closed}, node.Children}
		if findTopLevel(nosep(rest), KwTowa) < 0 {
			head := nosep(flatten(inner))
			last := head[len(head)-1]
			if last.Kind != TokCall || last.Form != Suru {
				raise(tokens[0].Line, "「ただし」の後には「…とは」の定義を書いてください")
			}
			name, params, _ := parseDefinitionHead(head, node.Line.Number)
			return &Proviso{nil, tokens[0].Line, &Sig{name, params}}
		}
		st := parseStatement(inner)
		d, ok := st.(*Define)
		if !ok {
			raise(tokens[0].Line, "「ただし」の後には「…とは」の定義を書いてください")
		}
		return &Proviso{d, tokens[0].Line, nil}
	}
	if vis := tryParseVisibility(nosep(flatten(node))); vis != nil {
		return vis
	}
	if isKw(tokens[0], KwExportMark) {
		return &Export{Name: tokens[1].S, Symbol: tokens[2].S, Line: tokens[0].Line}
	}
	if td := tryParseTypedef(node); td != nil {
		return td
	}
	towa := findTopLevel(tokens, KwTowa)
	if towa < 0 {
		if sig := tryParseTypeSig(nosep(flatten(node))); sig != nil {
			return sig
		}
		if len(tokens) == 3 && tokens[0].Kind == TokWord && isKw(tokens[1], KwWa) && tokens[2].Kind == TokWord {
			return parseTraitImpl(node, tokens)
		}
		return newExprParser(flatten(node)).parseAll()
	}
	head := tokens[:towa]
	after := raw[indexOf(raw, tokens[towa])+1:]
	if len(head) == 3 && head[0].Kind == TokWord && isKw(head[1], KwToiu) && isKw(head[2], KwSeishitsu) {
		return parseTraitDecl(node, head[0], after)
	}
	name, params, isFunction := parseDefinitionHead(head, node.Line.Number)
	if strings.Contains(name, ModuleSep) && !head[0].Qualified {
		raise(head[0].Line, "「"+name+"」: 読み込んだファイルの中の名前は定義できません")
	}
	afterT := nosep(after)
	if len(afterT) == 1 && afterT[0].Kind == TokKw && ikaWords[afterT[0].S] {
		// 「挨拶する とは 以下の手順です」+ 文 + 「以上」(文は closeIjou が深い行にまとめた)
		d := parseDo(node.Children, node.Line.Number)
		d.(*Do).IO = afterT[0].S == KwIkaIO
		return &Define{name, params, d, isFunction, node.Line.Number, "", nil}
	}
	if len(afterT) == 1 && afterT[0].Kind == TokWord && (afterT[0].S == Tejun || afterT[0].S == TejunIO) && !afterT[0].Quoted && len(node.Children) > 0 {
		// 「挨拶する とは 手順」+ 深い行(「入出力手順」なら動作だけ)
		d := parseDo(node.Children, node.Line.Number)
		d.(*Do).IO = afterT[0].S == TejunIO
		return &Define{name, params, d, isFunction, node.Line.Number, "", nil}
	}
	if len(afterT) == 2 && afterT[0].Kind == TokWord && afterT[0].S == KwExtern && !afterT[0].Quoted &&
		afterT[1].Kind == TokStr && len(node.Children) == 0 {
		// 「x を 余弦にする とは 外部の「cos」」: C の関数を呼ぶ
		sym := afterT[1].S
		if !isCSymbol(sym) {
			raise(afterT[1].Line, "「"+sym+"」は C の関数の名前ではありません")
		}
		if strings.HasPrefix(sym, "rt_") || strings.HasPrefix(sym, "suru_") {
			raise(afterT[1].Line, "「"+sym+"」は「する」の実行時が使う名前なので、外部の関数にできません")
		}
		return &Define{name, params, &Extern{Symbol: sym, Line: afterT[1].Line}, isFunction, node.Line.Number, "", nil}
	}
	if len(afterT) >= 5 && afterT[0].Kind == TokWord && afterT[0].S == KwExtern && !afterT[0].Quoted &&
		afterT[1].Kind == TokStr && afterT[2].Kind == TokLp && afterT[len(afterT)-1].Kind == TokRp && len(node.Children) == 0 {
		// 「… とは 外部の「pcre2_match_8」（c と s と n と o と 0 と md と 0）」: C に渡す引数を並べて書く
		sym := afterT[1].S
		if !isCSymbol(sym) {
			raise(afterT[1].Line, "「"+sym+"」は C の関数の名前ではありません")
		}
		if strings.HasPrefix(sym, "rt_") || strings.HasPrefix(sym, "suru_") {
			raise(afterT[1].Line, "「"+sym+"」は「する」の実行時が使う名前なので、外部の関数にできません")
		}
		return &Define{name, params, &Extern{Symbol: sym, Line: afterT[1].Line, CArgs: parseExternArgs(afterT[2 : len(afterT)-1])}, isFunction, node.Line.Number, "", nil}
	}
	if len(afterT) == 4 && afterT[0].Kind == TokWord && afterT[0].S == KwExtern && !afterT[0].Quoted &&
		afterT[1].Kind == TokLp && afterT[2].Kind == TokWord && afterT[3].Kind == TokRp && len(node.Children) == 0 {
		// 「x を f で 呼ぶ とは 外部の（f）」: 引数 f の番地にある C の関数を呼ぶ
		return &Define{name, params, &Extern{Line: afterT[2].Line, Pointer: afterT[2].S}, isFunction, node.Line.Number, "", nil}
	}
	var body Node
	if len(afterT) > 0 {
		body = newExprParser(withChildren(after, node.Children)).parseAll()
	} else {
		if len(node.Children) == 0 {
			raise(node.Line.Number, "「とは」の後に本体が必要です")
		}
		body = parseBlock(node.Children)
	}
	return &Define{name, params, body, isFunction, node.Line.Number, "", nil}
}

func functionDefine(stmt Node, what string, line Pos) *Define {
	d, ok := stmt.(*Define)
	if !ok || !d.IsFunction {
		raise(line, what+"には「…する とは …」の関数の定義を書いてください")
	}
	return d
}

func parseTraitDecl(node *LNode, nameTok *Token, after []*Token) Node {
	name := checkName(nameTok)
	line := node.Line.Number
	var members []*LNode
	if len(nosep(after)) > 0 {
		members = []*LNode{{&Line{Indent: node.Line.Indent, Tokens: after, Number: line, Closed: node.Line.Closed}, node.Children}}
	} else {
		members = node.Children
	}
	decl := &TraitDecl{Name: name, Line: line}
	for _, m := range members {
		if findTopLevel(nosep(m.Line.Tokens), KwTowa) >= 0 {
			decl.Defaults = append(decl.Defaults, functionDefine(parseStatement(m), "性質の中", m.Line.Number))
			continue
		}
		head := nosep(flatten(m))
		last := head[len(head)-1]
		if last.Kind != TokCall || last.Form != Suru {
			raise(m.Line.Number, "性質の中には「a と b を 比較する」のような関数の宣言か、関数の定義を書いてください")
		}
		fname, params, _ := parseDefinitionHead(head, m.Line.Number)
		decl.Sigs = append(decl.Sigs, Sig{fname, params})
	}
	return decl
}

func parseTraitImpl(node *LNode, tokens []*Token) Node {
	impl := &TraitImpl{TypeName: checkName(tokens[0]), Trait: checkName(tokens[2]), Line: node.Line.Number}
	for _, c := range node.Children {
		impl.Defs = append(impl.Defs, functionDefine(parseStatement(c), "「"+impl.TypeName+" は "+impl.Trait+"」の下", c.Line.Number))
	}
	return impl
}

func thenDo(first Node, expr Node) Node {
	if d, ok := first.(*Do); ok && d.Sequel {
		d.Statements = append(d.Statements, expr)
		return d
	}
	return &Do{[]Node{first, expr}, lineOf(first), true, false}
}

func attachProvisos(statements []Node) []Node {
	var out []Node
	var target Node
	extra := map[Node][]*Proviso{}
	for _, s := range statements {
		if sq, ok := s.(*Sequel); ok {
			var prev Node
			if len(out) > 0 {
				prev = out[len(out)-1]
			}
			if prev == nil || isTopLevelOnly(prev) {
				raise(sq.Line, "「それから」の前に行うことを書いてください")
			}
			if d, ok := prev.(*Define); ok {
				d.Body = thenDo(d.Body, sq.Expr)
			} else {
				out[len(out)-1] = thenDo(prev, sq.Expr)
			}
			continue
		}
		if pv, ok := s.(*Proviso); ok {
			if target == nil {
				raise(pv.Line, "「ただし」の前に「…とは」の定義が必要です")
			}
			extra[target] = append(extra[target], pv)
		} else {
			out = append(out, s)
			switch s.(type) {
			case *Define, *TraitDecl, *TraitImpl:
				target = s
			default:
				target = nil
			}
		}
	}
	for _, s := range out {
		provisos := extra[s]
		if len(provisos) == 0 {
			continue
		}
		_, isDecl := s.(*TraitDecl)
		for _, p := range provisos {
			if p.Define == nil && !isDecl {
				raise(p.Line, "「ただし」の後には「…とは」の定義を書いてください")
			}
		}
		switch v := s.(type) {
		case *Define:
			var ds []Node
			for _, p := range provisos {
				ds = append(ds, p.Define)
			}
			v.Body = &Block{append(mergeClauses(ds), v.Body)}
		case *TraitDecl:
			for _, p := range provisos {
				if p.Define == nil {
					v.Sigs = append(v.Sigs, *p.Sig)
				} else {
					v.Defaults = append(v.Defaults, functionDefine(p.Define, "性質の中", p.Line))
				}
			}
		case *TraitImpl:
			for _, p := range provisos {
				v.Defs = append(v.Defs, functionDefine(p.Define, "「"+v.TypeName+" は "+v.Trait+"」の後", p.Line))
			}
		}
	}
	for _, s := range out {
		switch v := s.(type) {
		case *TraitImpl:
			v.Defs = mergeDefs(v.Defs)
		case *TraitDecl:
			v.Defaults = mergeDefs(v.Defaults)
		}
	}
	return mergeClauses(out)
}

func parseStatements(nodes []*LNode) []Node {
	var out []Node
	for _, n := range nodes {
		out = append(out, parseStatement(n))
	}
	return out
}

func parseBlock(nodes []*LNode) Node {
	statements := attachProvisos(parseStatements(nodes))
	for _, s := range statements {
		if isTopLevelOnly(s) {
			raise(lineOf(s), "型や性質の定義は一番外側(字下げなし)に書いてください")
		}
	}
	if _, ok := statements[len(statements)-1].(*Define); ok {
		raise(nodes[len(nodes)-1].Line.Number, "ブロックの最後は式でなければなりません")
	}
	if len(statements) == 1 {
		return statements[0]
	}
	return &Block{statements}
}

func parseDo(nodes []*LNode, line Pos) Node {
	statements := attachProvisos(parseStatements(nodes))
	for _, s := range statements {
		if isTopLevelOnly(s) {
			raise(lineOf(s), "型や性質の定義は一番外側(字下げなし)に書いてください")
		}
	}
	if d, ok := statements[len(statements)-1].(*Define); ok {
		raise(d.Line, "手順の最後は定義ではなく、行うこと(式)でなければなりません")
	}
	return &Do{statements, line, false, false}
}

// --- プログラムとファイルの読み込み ---

// ParseProgram はプログラムを解析する。見つけた型を ctx に登録する
func ParseProgram(source string, ctx *ParseContext) []Node {
	lines := must(splitSourceLines(source))
	nodes := buildLayout(lines)
	imports := map[*LNode]Node{}
	var modNames []string
	var mods []*Module
	for _, n := range nodes {
		if lib := externLibTarget(n, ctx); lib != nil {
			imports[n] = lib
			continue
		}
		if name, open, ok := importTarget(n); ok {
			imp := &Import{loadModule(name, ctx, n.Line.Number), n.Line.Number, open, false}
			imports[n] = imp
			modNames = append(modNames, imp.Module.Name)
			mods = append(mods, imp.Module)
		}
	}
	if hasQuasi(nodes) {
		quasiScope = nodes
		nodes = expandQuasi(nodes, mods, 0, true, ctx)
		quasiScope = nil
	}
	var prelude *Import
	if !ctx.InPrelude && !hasPreludeImport(imports) {
		if line, ok := preludeLine(nodes); ok {
			prelude = &Import{loadPrelude(ctx, line), line, true, false}
			modNames = append(modNames, PreludeName)
		}
	}
	var testImport *Import
	for _, n := range nodes {
		if ts := nosep(n.Line.Tokens); len(ts) > 0 && isTestHead(ts[0]) {
			// 試験のまとまりの中では「試験」の名前(一致確認する など)を前置きなしで使える(#193)
			opened := false
			for _, imp := range imports {
				if i, ok := imp.(*Import); ok && i.Open && i.Module.Name == TestLib && isLibPath(i.Module.Path) {
					opened = true
				}
			}
			if !opened && !(splitExt(pathBase(ctx.Path)) == TestLib && isLibPath(ctx.Path)) {
				testImport = &Import{loadModule(TestLib, ctx, n.Line.Number), n.Line.Number, true, true}
				modNames = append(modNames, testImport.Module.Name)
			}
			break
		}
	}
	if len(modNames) > 0 {
		joinInNodes(nodes, setOf(modNames...))
	}
	qualifyTypeNames(nodes, ctx)
	var tds []*TypeDef
	for _, n := range nodes {
		if td := tryParseTypedef(n); td != nil {
			ctx.add(td)
			tds = append(tds, td)
		}
	}
	saved := curCtx
	curCtx = ctx
	defer func() { curCtx = saved }()
	ctx.resolveFieldTypes(tds)
	var statements []Node
	for _, n := range nodes {
		if imp, ok := imports[n]; ok {
			statements = append(statements, imp)
		} else {
			statements = append(statements, parseStatement(n))
		}
	}
	if testImport != nil {
		statements = append([]Node{testImport}, statements...)
	}
	if prelude != nil {
		statements = append([]Node{prelude}, statements...)
	}
	nameExamples(statements)
	checkOpenImports(statements)
	attachExterns(statements)
	attachExports(statements)
	statements = attachProvisos(statements)
	for _, st := range statements {
		switch st.(type) {
		case *Import, *ExternLib:
		default:
			nameUnwraps(st, topFn)
			resolveParamCalls(st, nil)
			splitBranchRuns(st)
		}
	}
	return statements
}

// patternNames はパターン(引数の名前・名前のリスト・形のパターン)が付ける名前を out に足す
func patternNames(pat Node, out map[string]bool) {
	switch p := pat.(type) {
	case *PBind:
		out[p.Name] = true
	case *PSeq:
		for _, x := range p.Items {
			patternNames(x, out)
		}
	case *PCtor:
		for _, x := range p.Items {
			patternNames(x, out)
		}
	case *PNamed:
		for _, f := range p.Fields {
			patternNames(f.Value, out)
		}
	}
}

func paramNames(params []Param, local map[string]bool) map[string]bool {
	out := map[string]bool{}
	for k := range local {
		out[k] = true
	}
	for _, p := range params {
		switch {
		case p.Pat != nil:
			patternNames(p.Pat, out)
		case p.List:
			for _, x := range p.Names {
				out[x] = true
			}
		default:
			out[p.Name] = true
		}
	}
	return out
}

func withNames(local map[string]bool, names []string) map[string]bool {
	out := map[string]bool{}
	for k := range local {
		out[k] = true
	}
	for _, x := range names {
		out[x] = true
	}
	return out
}

func defNames(statements []Node) []string {
	var out []string
	for _, st := range statements {
		if d, ok := st.(*Define); ok {
			out = append(out, d.Name)
		}
	}
	return out
}

// resolveParamCalls は「累 を 行 で 処理する」: 関数を受け取った引数(や局所の名前)「処理」を、名前+「する」で呼ぶ。
// 同じ名前の局所の関数「処理する」があればそちらを使い、引数の名前は関数の外の定義より先に見る(Python 版と同じ)
func resolveParamCalls(node Node, local map[string]bool) {
	fix := func(name *string) {
		if strings.HasSuffix(*name, Suru) && len(*name) > len(Suru) {
			stem := strings.TrimSuffix(*name, Suru)
			if !local[*name] && local[stem] {
				*name = stem
			}
		}
	}
	switch n := node.(type) {
	case nil:
		return
	case *Import, *Module:
		return
	case *Call:
		fix(&n.Name)
	case *Ref:
		fix(&n.Name)
	case *Define:
		if len(n.Params) > 0 {
			local = paramNames(n.Params, local)
		}
	case *Lambda:
		local = paramNames(n.Params, local)
	case *Block:
		local = withNames(local, defNames(n.Statements))
	case *Do:
		local = withNames(local, defNames(n.Statements))
	case *Match:
		resolveParamCalls(n.Subject, local)
		for _, c := range n.Cases {
			inner := map[string]bool{}
			for k := range local {
				inner[k] = true
			}
			patternNames(c.Pat, inner)
			resolveParamCalls(c.Guard, inner)
			resolveParamCalls(c.Body, inner)
		}
		resolveParamCalls(n.Default, local)
		return
	}
	for _, ch := range node.Children() {
		resolveParamCalls(ch, local)
	}
}

// 関数の外と無名関数の「した 中身」の経路の名前
const (
	topFn    = "一番外"
	lambdaFn = "無名関数"
)

// nameUnwraps は「した 中身」に、それを書いた一番内側の関数の名前を付ける(失敗の経路に使う)
func nameUnwraps(node Node, fn string) {
	switch n := node.(type) {
	case nil:
		return
	case *Import, *Module:
		return
	case *Define:
		if n.IsFunction {
			parts := strings.Split(n.Name, "\x00")
			fn = parts[len(parts)-1]
		}
	case *Lambda:
		fn = lambdaFn
	case *Run:
		n.Fn = fn
	}
	for _, ch := range node.Children() {
		nameUnwraps(ch, fn)
	}
}
