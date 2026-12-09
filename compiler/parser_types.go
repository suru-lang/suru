// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 型の書き方と型の定義を読む。Python 版の相手は suru_lang/parser.py。

import (
	"path/filepath"
	"strings"
)

func isTypeWord(t *Token) bool {
	if t.Kind != TokWord {
		return false
	}
	return builtinTypeSet[t.S] || curCtx.Types.Has(t.S) || (len([]rune(t.S)) == 1 && strings.Contains(typeVarNames, t.S))
}

const returnsOnlyFun = "「を 返す」は関数の型の宣言の終わりにだけ書けます(「数 を 階乗する は 数 を 返す」)"

// dropReturns は型の宣言の「は」より後ろの終わりの飾り「を 返す」「を 返します」を取り除く
func dropReturns(right []*Token) ([]*Token, bool) {
	n := len(right)
	if n >= 3 && right[n-2].Kind == TokPart && right[n-2].S == "を" && right[n-1].Kind == TokKw &&
		(right[n-1].S == KwHensu || right[n-1].S == KwHensuPolite) {
		return right[:n-2], true
	}
	return right, false
}

// actionReturning は型の宣言の中の「数 を 返す 動作」を「数 の 動作」にする(「入出力動作」も)
func actionReturning(tokens []*Token) []*Token {
	var out []*Token
	for i := 0; i < len(tokens); i++ {
		t := tokens[i]
		if t.Kind == TokPart && t.S == "を" && i+2 < len(tokens) && isKw(tokens[i+1], KwHensu) &&
			tokens[i+2].Kind == TokWord && (tokens[i+2].S == "動作" || tokens[i+2].S == "入出力動作") && !tokens[i+2].Quoted {
			out = append(out, tok(TokKw, KwNo, t.Line), tokens[i+2])
			i += 2
			continue
		}
		out = append(out, t)
	}
	return out
}

func tryParseTypeSig(tokens []*Token) Node {
	ha := findTopLevel(tokens, KwWa)
	if ha <= 0 || ha == len(tokens)-1 {
		return nil
	}
	left, right := tokens[:ha], tokens[ha+1:]
	line := tokens[0].Line
	last := left[len(left)-1]
	right, returns := dropReturns(right)
	left, right = actionReturning(left), actionReturning(right)
	if last.Kind == TokCall && last.Form == Suru && !last.Negated {
		// 関数: 「型 助詞 型 助詞 … 名前する は 型」(後ろに「を 返す」を付けてもよい)
		var params []TypeParam
		i := 0
		for i < len(left)-1 {
			var t Node
			t, i = parseParamType(left, i, len(left)-1)
			if i >= len(left)-1 || !(left[i].Kind == TokPart || isKw(left[i], GA)) {
				raise(line, "型の宣言では、引数の型の後に助詞を書いてください(「数 を 階乗する は 数」)")
			}
			params = append(params, TypeParam{left[i].S, t})
			i++
		}
		name := last.S
		for k, a := range params {
			for _, b := range params[:k] {
				if a.Part == b.Part {
					raise(line, "「"+name+"」の型の宣言で同じ助詞が2回使われています")
				}
			}
		}
		return &TypeSig{name, params, true, parseTypeAll(right, line), line}
	}
	if (last.Kind == TokWord || last.Kind == TokCall) && len(left) >= 2 && (left[len(left)-2].Kind == TokPart || isKw(left[len(left)-2], GA)) &&
		parsesAsType(right, line) {
		// 「数 で 流す は 数 を 返す 入出力動作」: 関数の型の宣言のつもりで、名前が「する」で終わっていない
		panic(notSuruError(last))
	}
	if len(left) == 1 && left[0].Kind == TokWord && len(right) > 0 && (isTypeWord(right[0]) || right[0].Kind == TokLp) {
		if len(right) == 1 && !isTypeWord(right[0]) {
			return nil
		}
		if returns {
			raise(line, returnsOnlyFun)
		}
		return &TypeSig{checkName(left[0]), nil, false, parseTypeAll(right, line), line}
	}
	return nil
}

// notSuruError は関数名が「する」で終わっていないときのエラー(「x で 流す とは …」「数 で 流す は 数」)
func notSuruError(last *Token) *SuruError {
	word := last.Value()
	if last.Kind == TokCall && strings.HasSuffix(word, Suru) {
		word = strings.TrimSuffix(word, Suru) + last.Form
	}
	return &SuruError{Message: "関数名は「する」で終わる必要があります(「" + word + "」)", Line: last.Line}
}

func parsesAsType(tokens []*Token, line Pos) bool {
	return try(func() { parseTypeAll(tokens, line) }) == nil
}

func parseTypeAll(tokens []*Token, line Pos) Node {
	if len(tokens) == 0 {
		raise(line, "「は」の後に型を書いてください")
	}
	t, i := parseType(tokens, 0)
	if i != len(tokens) {
		raise(tokens[i].Line, "型の書き方が正しくありません(「"+tokens[i].Value()+"」)")
	}
	return t
}

func matching(tokens []*Token, i int) int {
	depth := 0
	for j := i; j < len(tokens); j++ {
		if tokens[j].Kind == TokLp {
			depth++
		} else if tokens[j].Kind == TokRp {
			depth--
			if depth == 0 {
				return j
			}
		}
	}
	raise(tokens[i].Line, "「（」が閉じていません")
	return 0
}

// TupleType は引数の「文字列 と JSON を」の型(長さと要素ごとの型が決まったリスト)の TypeName の名前
const TupleType = "と"

// parseParamType は引数の型を1つ読む。「文字列 と JSON を」のように「と」でつなげば、定義の「名 と 値 を」に合わせて
// 要素ごとに型の違うリスト(TypeName{"と", [文字列, JSON]})
func parseParamType(tokens []*Token, i, end int) (Node, int) {
	t, i := parseType(tokens, i)
	items := []Node{t}
	for i < end-1 && isKw(tokens[i], KwTo) {
		t, i = parseType(tokens, i+1)
		items = append(items, t)
	}
	if len(items) == 1 {
		return t, i
	}
	return &TypeName{TupleType, items}, i
}

func parseType(tokens []*Token, i int) (Node, int) {
	if i >= len(tokens) {
		raise(tokens[len(tokens)-1].Line, "型が必要です")
	}
	t0 := tokens[i]
	var args []Node
	hasArgs := false
	var t Node
	if t0.Kind == TokLp {
		j := matching(tokens, i)
		inner := tokens[i+1 : j]
		i = j + 1
		if findTopLevel(inner, KwReturn) >= 0 {
			t = parseFunType(inner, t0.Line)
		} else if findTopLevel(inner, KwTo) >= 0 {
			for _, part := range splitTopLevel(inner, KwTo) {
				args = append(args, parseTypeAll(part, t0.Line))
			}
			hasArgs = true
		} else {
			t = parseTypeAll(inner, t0.Line)
		}
	} else if t0.Kind == TokWord {
		t = typeWord(t0, nil)
		i++
	} else {
		raise(t0.Line, "「"+t0.Value()+"」は型ではありません")
	}
	for i+1 < len(tokens) && isKw(tokens[i], KwNo) && tokens[i+1].Kind == TokWord {
		a := args
		if !hasArgs {
			a = []Node{t}
		}
		t = typeWord(tokens[i+1], a)
		args, hasArgs = nil, false
		i += 2
	}
	if hasArgs {
		raise(t0.Line, "「（甲 と 乙）」の後には「の 型名」が必要です")
	}
	return t, i
}

func typeWord(t *Token, args []Node) Node {
	name := t.S
	if name == "入出力動作" {
		name = "動作" // 「入出力動作」は「動作」の別名
	}
	if len([]rune(name)) == 1 && strings.Contains(typeVarNames, name) && !t.Quoted {
		if len(args) > 0 {
			raise(t.Line, "「"+name+"」は型の引数をとりません")
		}
		return &TypeVarName{name}
	}
	if (name == "数" || name == "文字列" || name == "真偽" || name == "小数" || name == "整数" || name == "番地" || name == "バイト列" || name == "無" || name == "単精度") && len(args) > 0 {
		raise(t.Line, "「"+name+"」は型の引数をとりません")
	}
	if (name == "リスト" || name == "動作" || name == "C形") && len(args) != 1 {
		raise(t.Line, "「"+name+"」の前には型を1つ書いてください(「数 の "+name+"」)")
	}
	if !builtinTypeSet[name] && !curCtx.Types.Has(name) {
		raise(t.Line, "「"+name+"」という型はありません")
	}
	return &TypeName{name, append([]Node{}, args...)}
}

func parseFunType(tokens []*Token, line Pos) Node {
	k := findTopLevel(tokens, KwLambda)
	var params []TypeParam
	var rest []*Token
	if k >= 0 {
		i := 0
		for i < k {
			var t Node
			t, i = parseParamType(tokens[:k], i, k)
			if i >= k || !(tokens[i].Kind == TokPart || isKw(tokens[i], GA)) {
				raise(line, "関数の型では、引数の型の後に助詞を書いてください")
			}
			params = append(params, TypeParam{tokens[i].S, t})
			i++
		}
		rest = tokens[k+1:]
	} else {
		rest = tokens
	}
	if len(rest) < 3 || !(rest[len(rest)-2].Kind == TokPart && rest[len(rest)-2].S == "を") || !isKw(rest[len(rest)-1], KwReturn) {
		raise(line, "関数の型は「（数 を 受け取って 数 を 返すこと）」のように書きます")
	}
	return &TypeFun{params, parseTypeAll(rest[:len(rest)-2], line)}
}

func splitTopLevel(tokens []*Token, value string) [][]*Token {
	var out [][]*Token
	var cur []*Token
	depth := 0
	for _, t := range tokens {
		if t.Kind == TokLp {
			depth++
		} else if t.Kind == TokRp {
			depth--
		}
		if depth == 0 && isKw(t, value) {
			out = append(out, cur)
			cur = nil
		} else {
			cur = append(cur, t)
		}
	}
	return append(out, cur)
}

func checkName(t *Token) string {
	if t.Kind != TokWord {
		raise(t.Line, "名前に「"+t.Value()+"」は使えません")
	}
	if !t.Quoted && isAllHiragana(t.S) {
		panic(hiraganaNameError(t.S, t.Line))
	}
	if t.Qualified {
		return t.S
	}
	if strings.Contains(t.S, ModuleSep) {
		raise(t.Line, "「"+t.S+"」: 読み込んだファイルの中の名前は定義できません")
	}
	return t.S
}

// ShortTypeName は表示する型と形の名前: 読み込んだファイルの前置き(「部品内の」)を除く
func ShortTypeName(name string) string {
	if i := strings.LastIndex(name, ModuleSep); i >= 0 {
		return name[i+len(ModuleSep):]
	}
	return name
}

func isLibPath(path string) bool {
	if strings.HasPrefix(path, embeddedLibPrefix) {
		return true
	}
	if LibDir == "" {
		return false
	}
	lib, err1 := filepath.Abs(LibDir)
	dir, err2 := filepath.Abs(filepath.Dir(path))
	return err1 == nil && err2 == nil && lib == dir
}

// qualifyTypeNames: 型と形の名前は、ファイルごとに分ける(suru_lang/loader.py の _qualify_type_names と同じ)。
// 読み込んだファイル(lib/ のものを除く)の型「点」は、中では「点」、外では「部品内の点」が本当の名前。
// 外でも、ほかのファイルの型とぶつからなければ「点」と書ける。字句の名前を本当の名前に置きかえる
func qualifyTypeNames(nodes []*LNode, ctx *ParseContext) {
	own := map[string]string{}
	for _, n := range nodes {
		if td := tryParseTypedef(n); td != nil {
			own[td.Name] = ctx.Qualify + td.Name
			for _, c := range td.Ctors {
				own[c.Name] = ctx.Qualify + c.Name
			}
		}
	}
	type cand struct{ canon, mod string }
	candidates := map[string][]cand{} // 前置きなしの名前 → 本当の名前とそれを持つファイル(見つけた順)
	full := map[string]string{}       // 「部品内の点」 → 本当の名前
	add := func(m *Module, canon string) {
		name := ShortTypeName(canon)
		full[m.Name+ModuleSep+name] = canon
		for _, c := range candidates[name] {
			if c.canon == canon {
				return
			}
		}
		candidates[name] = append(candidates[name], cand{canon, m.Name})
	}
	if ctx.Order != nil {
		for _, p := range *ctx.Order {
			m := ctx.Modules[p]
			if m == nil {
				continue
			}
			for _, s := range m.Program {
				if td, ok := s.(*TypeDef); ok {
					add(m, td.Name)
					for _, c := range td.Ctors {
						add(m, c.Name)
					}
				}
			}
		}
	}
	if len(own) == 0 && len(candidates) == 0 {
		return
	}
	// 変数や引数の名前にした語は、2つのファイルにある型の名前でも変数の名前として読む(#105)
	local := localNames(nodes)
	var fix func(ns []*LNode)
	fix = func(ns []*LNode) {
		for _, n := range ns {
			for i, t := range n.Line.Tokens {
				if t.Kind != TokWord {
					continue
				}
				v := t.S
				canon, ok := own[v]
				if !ok {
					if cs := candidates[v]; len(cs) > 1 && local[v] {
						continue
					} else if len(cs) > 1 {
						names := make([]string, len(cs))
						for k, c := range cs {
							names[k] = "「" + c.mod + "」"
						}
						raise(t.Line, "「"+v+"」は"+strings.Join(names, "と")+"の両方にある型か形の名前です。「"+cs[0].mod+ModuleSep+v+"」のようにファイルの名前を付けて書いてください")
					} else if len(cs) == 1 {
						canon, ok = cs[0].canon, true
					} else {
						canon, ok = full[v]
					}
				}
				if ok && (canon != v || strings.Contains(canon, ModuleSep)) {
					nt := *t
					nt.S = canon
					nt.Qualified = strings.Contains(canon, ModuleSep)
					n.Line.Tokens[i] = &nt
				}
			}
			fix(innerNodes(n))
		}
	}
	fix(nodes)
}

// localNames: ファイルの中で変数や引数の名前にした語(suru_lang/loader.py の _local_names と同じ)。
// 「x とは …」の x と、「s に x を 接続 で 案内する とは …」の助詞の前の名前(括弧の外のもの)
func localNames(nodes []*LNode) map[string]bool {
	names := map[string]bool{}
	var visit func(ns []*LNode)
	visit = func(ns []*LNode) {
		for _, n := range ns {
			var toks []*Token
			for _, t := range n.Line.Tokens {
				if t.Kind != TokSep {
					toks = append(toks, t)
				}
			}
			if len(toks) > 0 && isKw(toks[0], KwProviso) {
				toks = toks[1:]
			}
			depth := 0
			for k, t := range toks {
				if t.Kind == TokLp {
					depth++
				} else if t.Kind == TokRp {
					depth--
				} else if depth == 0 && isKw(t, KwTowa) {
					head := toks[:k]
					if len(head) == 1 && head[0].Kind == TokWord {
						names[head[0].S] = true
					} else if len(head) > 0 && head[len(head)-1].Kind == TokCall {
						d := 0
						for j, h := range head {
							if h.Kind == TokLp {
								d++
							} else if h.Kind == TokRp {
								d--
							}
							if d == 0 && h.Kind == TokWord && j+1 < len(head) && head[j+1].Kind == TokPart {
								names[h.S] = true
							}
						}
					}
					break
				}
			}
			visit(innerNodes(n))
		}
	}
	visit(nodes)
	return names
}

func tryParseTypedef(node *LNode) *TypeDef {
	tokens := nosep(flatten(node))
	towa := findTopLevel(tokens, KwTowa)
	if towa != 1 || tokens[0].Kind != TokWord {
		return nil
	}
	body := splitTrailingKumi(tokens[2:])
	hasKa := findTopLevel(body, KwKa) >= 0
	isC := len(body) > 0 && isCStructWord(body[len(body)-1])
	if len(body) == 0 || !(hasKa || isKw(body[len(body)-1], KwKumi) || isC) {
		return nil
	}
	name := checkName(tokens[0])
	line := tokens[0].Line
	if isC && hasKa {
		raise(body[len(body)-1].Line, "「C構造体」は形が1つのときだけ使えます(「か」で並べられません)")
	}
	var ctors []Ctor
	typed := 0 // フィールドの型を書いたか(0: まだフィールドがない、1: 書いた、-1: 書いていない)
	var fieldTypes []FieldTypeToks
	mixed := "フィールドの型は、型のすべてのフィールドに書くか、どれにも書かないかにしてください"
	style := "" // 型の書き方(「は」か「かっこ」)。1つの型の中ではそろえる
	typedField := func(nameTok *Token, typeToks []*Token, fields []string, kind string) []string {
		if style != "" && style != kind {
			raise(nameTok.Line, typedStyleMixed)
		}
		style = kind
		f := checkName(nameTok)
		if contains(fields, f) {
			raise(nameTok.Line, "フィールド名「"+f+"」が2回書かれています")
		}
		fields = append(fields, f)
		// 「数 を 返す 動作」は型の宣言と同じく「数 の 動作」と読む(#206)
		typeToks = actionReturning(typeToks)
		for _, ft := range fieldTypes {
			if ft.Name == f {
				if !sameTokenValues(ft.Toks, typeToks) {
					raise(nameTok.Line, "フィールド「"+f+"」の型が形ごとに違います(同じ名前のフィールドは同じ型にしてください)")
				}
				return fields
			}
		}
		fieldTypes = append(fieldTypes, FieldTypeToks{f, typeToks})
		return fields
	}
	for _, alt := range splitTopLevel(body, KwKa) {
		if len(alt) == 0 {
			raise(line, "「か」の前後に形を書いてください")
		}
		if len(alt) == 1 && alt[0].Kind == TokWord {
			ctors = append(ctors, Ctor{checkName(alt[0]), nil})
			continue
		}
		if len(alt) < 3 || !isKw(alt[len(alt)-2], KwNo) {
			raise(alt[0].Line, "型の形は「横 と 縦 の 点」のように「フィールド名 と … の 形の名前」で書いてください")
		}
		last := alt[len(alt)-1]
		var cname string
		if isKw(last, KwKumi) || (isC && isCStructWord(last)) {
			if hasKa {
				raise(last.Line, "「組」は形が1つのときだけ使えます(「か」で並べるときは形に名前を付けてください)")
			}
			cname = name
		} else {
			cname = checkName(last)
		}
		var fields []string
		if findTopLevel(alt[:len(alt)-2], KwWa) >= 0 {
			// 「番号 は 数 で 名前 は 文字列 の 会員」: フィールドごとに型を書く
			if typed < 0 {
				raise(last.Line, mixed)
			}
			typed = 1
			for _, part := range splitTypedFields(alt[:len(alt)-2], last.Line) {
				if len(part) < 3 || !isKw(part[1], KwWa) {
					if hasKind(part, TokLp) {
						raise(part[0].Line, typedStyleMixed)
					}
					l := last.Line
					if len(part) > 0 {
						l = part[0].Line
					}
					raise(l, "型を書くフィールドは「番号 は 数 で 名前 は 文字列 の 組」のように"+
						"「フィールド名 は 型」を「で」で区切って書いてください")
				}
				fields = typedField(part[0], part[2:], fields, "は")
			}
			ctors = append(ctors, Ctor{cname, fields})
			continue
		}
		if hasKind(alt[:len(alt)-2], TokLp) {
			// 「番号 （数） と 名前 （文字列） の 品」: フィールド名の後ろのかっこに型を書く
			if typed < 0 {
				raise(last.Line, mixed)
			}
			typed = 1
			for _, pf := range splitParenFields(alt[:len(alt)-2], last.Line) {
				fields = typedField(pf.name, pf.toks, fields, "かっこ")
			}
			ctors = append(ctors, Ctor{cname, fields})
			continue
		}
		if len(alt) > 2 {
			if typed > 0 {
				raise(last.Line, mixed)
			}
			typed = -1
		}
		for i, t := range alt[:len(alt)-2] {
			if i%2 == 1 {
				if !isKw(t, KwTo) {
					raise(t.Line, "フィールド名は「と」で区切ってください")
				}
				continue
			}
			f := checkName(t)
			if contains(fields, f) {
				raise(t.Line, "フィールド名「"+f+"」が2回書かれています")
			}
			fields = append(fields, f)
		}
		if len(alt[:len(alt)-2])%2 == 0 {
			raise(last.Line, "「と」の後にフィールド名が必要です")
		}
		ctors = append(ctors, Ctor{cname, fields})
	}
	if isC && typed <= 0 {
		raise(line, "C構造体のフィールドには C の型を書いてください(「時間 とは 秒 は 符号付き64 で ナノ秒 は 符号付き64 の C構造体」)")
	}
	td := &TypeDef{Name: name, Ctors: ctors, Line: line, CStruct: isC}
	if typed > 0 {
		td.FieldTypes = fieldTypes
	}
	return td
}

const typedStyleMixed = "フィールドの型は、1つの型の中では「番号 は 数 で 名前 は 文字列 の 組」か" +
	"「番号 （数） と 名前 （文字列） の 組」のどちらかの書き方にそろえてください"

func hasKind(tokens []*Token, kind string) bool {
	for _, t := range tokens {
		if t.Kind == kind {
			return true
		}
	}
	return false
}

// splitTrailingKumi は空白の書き方で詰めて書いた最後の「の組」を「の 組」に分ける(「番号 と 名前 の組」)
func splitTrailingKumi(body []*Token) []*Token {
	n := len(body)
	if n >= 2 && body[n-1].Kind == TokWord && body[n-1].S == KwNo+KwKumi && !body[n-1].Quoted &&
		!body[n-1].Qualified && (body[n-2].Kind == TokWord || body[n-2].Kind == TokRp) {
		last := body[n-1]
		out := append([]*Token{}, body[:n-1]...)
		return append(out, &Token{Kind: TokKw, S: KwNo, Line: last.Line}, &Token{Kind: TokKw, S: KwKumi, Line: last.Line})
	}
	return body
}

type parenField struct {
	name *Token
	toks []*Token
}

// splitParenFields は「番号 （数） と 名前 （文字列）」を、フィールド名とかっこの中の型の字句に分ける
func splitParenFields(tokens []*Token, line Pos) []parenField {
	var out []parenField
	i := 0
	for {
		if i >= len(tokens) {
			raise(line, "「と」の後にフィールド名が必要です")
		}
		nameTok := tokens[i]
		if nameTok.Kind == TokLp {
			raise(nameTok.Line, "かっこの前にフィールド名を書いてください(「番号 （数）」)")
		}
		if isKw(nameTok, KwWa) {
			raise(nameTok.Line, typedStyleMixed)
		}
		if i+1 >= len(tokens) || tokens[i+1].Kind != TokLp {
			if i+1 < len(tokens) && isKw(tokens[i+1], KwWa) {
				raise(tokens[i+1].Line, typedStyleMixed)
			}
			if i+1 < len(tokens) && !isKw(tokens[i+1], KwTo) {
				raise(tokens[i+1].Line, "フィールド名は「と」で区切ってください")
			}
			raise(nameTok.Line, "フィールドの型は、型のすべてのフィールドに書くか、どれにも書かないかにしてください")
		}
		j := matching(tokens, i+1)
		inner := tokens[i+2 : j]
		if len(inner) == 0 {
			raise(tokens[i+1].Line, "「"+nameTok.Value()+"」のかっこの中に型を書いてください")
		}
		// 関数の型はかっこごと(「は」の書き方の「処理 は （数 を 受け取って 数 を 返すこと）」と同じ字句)
		if findTopLevel(inner, KwReturn) >= 0 {
			out = append(out, parenField{nameTok, tokens[i+1 : j+1]})
		} else {
			out = append(out, parenField{nameTok, inner})
		}
		i = j + 1
		if i == len(tokens) {
			return out
		}
		if isKw(tokens[i], KwWa) || isPart(tokens[i], "で") {
			raise(tokens[i].Line, typedStyleMixed)
		}
		if !isKw(tokens[i], KwTo) {
			raise(tokens[i].Line, "フィールドは「と」で区切ってください(「番号 （数） と 名前 （文字列）」)")
		}
		i++
	}
}

// splitTypedFields は「番号 は 数 で 名前 は 文字列」を「で」(括弧の外)で分ける
func splitTypedFields(tokens []*Token, line Pos) [][]*Token {
	out := [][]*Token{{}}
	depth := 0
	for _, t := range tokens {
		if t.Kind == TokLp {
			depth++
		} else if t.Kind == TokRp {
			depth--
		}
		if depth == 0 && t.Kind == TokPart && t.S == "で" {
			if len(out[len(out)-1]) == 0 {
				raise(t.Line, "「で」の前にフィールドを書いてください")
			}
			out = append(out, []*Token{})
		} else {
			out[len(out)-1] = append(out[len(out)-1], t)
		}
	}
	if len(out[len(out)-1]) == 0 {
		raise(line, "「で」の後にフィールドを書いてください")
	}
	return out
}

func sameTokenValues(a, b []*Token) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].S != b[i].S {
			return false
		}
	}
	return true
}
