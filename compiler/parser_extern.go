// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 外部の関数・外に出す関数・前置き(prelude)・読み込みの確かめ。Python 版の相手は suru_lang/loader.py。

import (
	"path/filepath"
	"sort"
	"strings"
)

// parseExternArgs は「（a と 0 と b）」の中: 引数の名前か整数を「と」でつないだもの
func parseExternArgs(toks []*Token) []ExternArg {
	bad := func(t *Token) {
		raise(t.Line, "外部の関数の引数の並びには、引数の名前か整数を「と」でつないで書きます(「（a と 0 と b）」)")
	}
	var out []ExternArg
	inner := toks[1:]
	if len(inner) == 0 {
		bad(toks[0])
	}
	for i, t := range inner {
		if i%2 == 1 {
			if !isKw(t, KwTo) || i == len(inner)-1 {
				bad(t)
			}
			continue
		}
		switch {
		case t.Kind == TokWord && !t.Quoted && t.S != KwExtern:
			out = append(out, ExternArg{Name: t.S, Line: t.Line})
		case t.Kind == TokNum && t.N.Kind == NInt && t.N.I.IsInt64():
			out = append(out, ExternArg{IsConst: true, Const: t.N.I.Int64(), Line: t.Line})
		default:
			bad(t)
		}
	}
	return out
}

// 基本(成否・有無)は、その名前を書いたファイルが自動で「読み込んで 使う」
const PreludeName = "基本"

var preludeWords = setOf("成否", "有無", "成功", "失敗", "有")
var preludeCalls = setOf("成否にする", "有無にする", "中断する", "失敗説明する", "失敗詳細にする", "数値確認する", "入力確認する", "試算する") // 取出する は性質の関数なので入れない

func hasPreludeImport(imports map[*LNode]Node) bool {
	for _, i := range imports {
		if imp, ok := i.(*Import); ok && isLibFile(imp.Module.Path, PreludePath) {
			return true
		}
	}
	return false
}

// preludeLine は基本(成否・有無)の名前を書いた最初の行(基本.suru そのものなら false)
func preludeLine(nodes []*LNode) (Pos, bool) {
	for _, n := range nodes {
		if td := tryParseTypedef(n); td != nil && (td.Name == "成否" || td.Name == "有無") {
			return Pos{}, false
		}
	}
	return preludeWordLine(nodes)
}

func preludeWordLine(nodes []*LNode) (Pos, bool) {
	for _, n := range nodes {
		for k, t := range n.Line.Tokens {
			if (t.Kind == TokWord || t.Kind == TokCall) && !t.Quoted &&
				(preludeWords[t.S] || preludeCalls[t.S] || strings.HasPrefix(t.S, PreludeName+ModuleSep) ||
					// 「無」は「… は 無」なら外部の関数の型(C の void)
					t.S == "無" && !(k > 0 && isKw(n.Line.Tokens[k-1], KwWa)) ||
					// 「で」のない「試行する」は成否を返す
					t.Kind == TokCall && t.S == "試行する" && !lineHasPart(n.Line.Tokens, "で")) {
				return n.Line.Number, true
			}
		}
		if line, ok := preludeWordLine(innerNodes(n)); ok {
			return line, true
		}
	}
	return Pos{}, false
}

func lineHasPart(tokens []*Token, part string) bool {
	for _, u := range tokens {
		if u.Kind == TokPart && u.S == part {
			return true
		}
	}
	return false
}

// loadPrelude は lib/基本.suru を読む(同じフォルダに 基本.suru があっても、いつも同梱のもの)
func loadPrelude(ctx *ParseContext, line Pos) *Module {
	path := libPath(PreludeName + SourceSuffix)
	if m, ok := ctx.Modules[path]; ok {
		return m
	}
	libraryFiles.Store(path, true)
	return loadPath(path, PreludeName+SourceSuffix, ctx, line, true)
}

// externLibTarget は「外部の「m」 を 読み込む」なら ExternLib
func externLibTarget(node *LNode, ctx *ParseContext) *ExternLib {
	tokens := nosep(flatten(node))
	if len(tokens) > 0 && tokens[len(tokens)-1].Kind == TokPeriod {
		tokens = tokens[:len(tokens)-1]
	}
	if len(tokens) == 0 || !(tokens[0].Kind == TokWord && tokens[0].S == KwExtern && !tokens[0].Quoted) {
		return nil
	}
	mainThread := len(tokens) == 5 && tokens[3].Kind == TokWord && tokens[3].S == KwMainThread && !tokens[3].Quoted
	if mainThread {
		tokens = append(append([]*Token{}, tokens[:3]...), tokens[4:]...)
	}
	if len(tokens) != 4 || tokens[1].Kind != TokStr || !(tokens[2].Kind == TokPart && tokens[2].S == WO) ||
		!(isKw(tokens[3], KwImport) || isKw(tokens[3], KwImportPolit)) || node.Line.Indent != 0 {
		raise(tokens[0].Line, "外部のライブラリは一番外に「"+KwExtern+"「m」 を "+KwImport+"」"+
			"(主スレッドで呼ぶなら「"+KwExtern+"「m」 を "+KwMainThread+" "+KwImport+"」)のように書いて読み込みます")
	}
	name := tokens[1].S
	if name == "" {
		raise(tokens[0].Line, "外部のライブラリの名前が空です")
	}
	path := name
	if strings.Contains(name, "/") || strings.HasSuffix(name, ".so") || strings.HasSuffix(name, ".dylib") {
		path = absPath(filepath.Join(ctx.BaseDir, name))
	}
	return &ExternLib{name, path, tokens[0].Line, mainThread}
}

// CStructFFI は外部の関数の引数・値の、値で渡す C構造体(「struct:時間」、#241)
const CStructFFI = "struct:"

// collectCStruct は C構造体 name と、その中の入れ子の C構造体の並びを out に入れる
func collectCStruct(name string, out map[string][]CStructField) {
	if _, ok := out[name]; ok {
		return
	}
	out[name] = curCtx.CStructs[name]
	for _, f := range out[name] {
		if _, ok := curCtx.CStructs[f.CType]; ok {
			collectCStruct(f.CType, out)
		}
	}
}

func ffiType(te Node, sig *TypeSig, what string, ext *Extern) string {
	skip := "void"
	if what == "値" {
		skip = "bytes"
	}
	var names []string
	for _, n := range ffiTypeNames {
		if ffiTypes[n] != skip {
			names = append(names, n)
		}
	}
	if tn, ok := te.(*TypeName); ok && len(tn.Args) == 0 {
		if t, ok := ffiTypes[tn.Name]; ok && t != skip {
			return t
		}
		if _, ok := curCtx.CStructs[tn.Name]; ok && ext != nil {
			if ext.Structs == nil {
				ext.Structs = map[string][]CStructField{}
			}
			collectCStruct(tn.Name, ext.Structs)
			return CStructFFI + tn.Name
		}
	}
	raise(sig.Line, "外部の関数「"+sig.Name+"」の"+what+"には "+strings.Join(names, "・")+" のどれかの型か、C構造体の型を書いてください")
	return ""
}

// attachExterns は外部の関数の定義に、同じファイルのライブラリと型の宣言(C の型)を付ける
func attachExterns(statements []Node) {
	var libs []string
	mainThread := false
	sigs := map[string]*TypeSig{}
	for _, s := range statements {
		switch x := s.(type) {
		case *ExternLib:
			libs = append(libs, x.Path)
			mainThread = mainThread || x.MainThread
		case *TypeSig:
			sigs[x.Name] = x
		}
	}
	seen := map[string]string{}
	for _, s := range statements {
		d, ok := s.(*Define)
		if !ok {
			continue
		}
		ext, ok := d.Body.(*Extern)
		if !ok {
			continue
		}
		sig := sigs[d.Name]
		if !d.IsFunction || sig == nil || !sig.HasParams {
			raise(d.Line, "外部の関数「"+d.Name+"」には型の宣言が必要です(「小数 を 余弦にする は 小数」のように書きます)")
		}
		types := map[string]Node{}
		var got, want []string
		for _, p := range sig.Params {
			types[p.Part] = p.Type
			got = append(got, p.Part)
		}
		for _, p := range d.Params {
			want = append(want, p.Part)
		}
		sort.Strings(got)
		sort.Strings(want)
		if !eqStrings(got, want) {
			raise(d.Line, "「"+d.Name+"」の型の宣言の助詞が定義の助詞と違います")
		}
		for _, p := range d.Params {
			if p.List || !p.simple() {
				raise(d.Line, "外部の関数「"+d.Name+"」の引数は名前だけで書いてください")
			}
		}
		ext.Params = nil
		for _, p := range d.Params {
			ext.Params = append(ext.Params, ffiType(types[p.Part], sig, "「"+p.Part+"」", ext))
		}
		if ext.CArgs != nil {
			used := map[int]bool{}
			for i, a := range ext.CArgs {
				if a.IsConst {
					continue
				}
				k := -1
				for j, p := range d.Params {
					if p.Name == a.Name {
						k = j
					}
				}
				if k < 0 {
					raise(a.Line, "「"+a.Name+"」は「"+d.Name+"」の引数ではありません")
				}
				ext.CArgs[i].Param = k
				used[k] = true
			}
			for j, p := range d.Params {
				if !used[j] {
					raise(d.Line, "外部の関数「"+d.Name+"」の引数「"+p.Name+"」を C に渡していません(「（…）」の中に書きます)")
				}
			}
		}
		result := sig.Result
		if tn, ok := result.(*TypeName); ok && tn.Name == "動作" {
			ext.Action = true
			result = tn.Args[0]
		}
		ext.Result = ffiType(result, sig, "値", ext)
		ext.Libs = libs
		ext.MainThread = mainThread
		if ext.Pointer != "" {
			k := -1
			for i, p := range d.Params {
				if p.Name == ext.Pointer {
					k = i
				}
			}
			if k < 0 {
				raise(ext.Line, "「外部の（"+ext.Pointer+"）」の「"+ext.Pointer+"」は「"+d.Name+"」の引数ではありません")
			}
			if ext.Params[k] != "ptr" {
				raise(ext.Line, "「外部の（"+ext.Pointer+"）」の「"+ext.Pointer+"」は型の宣言で 番地 にしてください")
			}
			continue
		}
		if prev, ok := seen[ext.Symbol]; ok {
			raise(d.Line, "外部の関数「"+ext.Symbol+"」が2回定義されています(「"+prev+"」と「"+d.Name+"」)")
		}
		seen[ext.Symbol] = d.Name
	}
}

// exportReserved は外部に出す C の名前に使えない頭(実行時ライブラリと IR の名前)
var exportReserved = []string{"rt_", "suru_", "gc_"}

// attachExports は「以下は外部に出す関数です」の行に、同じファイルの型の宣言から C の型を付ける(#208)
func attachExports(statements []Node) {
	sigs := map[string]*TypeSig{}
	defs := map[string]*Define{}
	externs := map[string]bool{}
	for _, s := range statements {
		switch x := s.(type) {
		case *TypeSig:
			sigs[x.Name] = x
		case *Define:
			defs[x.Name] = x
			if ext, ok := x.Body.(*Extern); ok {
				externs[ext.Symbol] = true
			}
		}
	}
	for _, s := range statements {
		e, ok := s.(*Export)
		if !ok {
			continue
		}
		if !isCSymbol(e.Symbol) {
			raise(e.Line, "「"+e.Symbol+"」は C の名前にできません(英字か「_」で始まり、英字・数字・「_」だけで書きます)")
		}
		for _, r := range exportReserved {
			if strings.HasPrefix(e.Symbol, r) {
				raise(e.Line, "C の名前「"+e.Symbol+"」は「"+r+"」で始まるので使えません(実行時ライブラリの名前とぶつかります)")
			}
		}
		if e.Symbol == "main" {
			raise(e.Line, "C の名前「main」は使えません")
		}
		if externs[e.Symbol] {
			raise(e.Line, "C の名前「"+e.Symbol+"」は、このファイルで読み込む外部の関数と同じです")
		}
		d := defs[e.Name]
		if d == nil {
			raise(e.Line, "「"+e.Name+"」はこのファイルで定義していないので、外部に出せません")
		}
		if _, ok := d.Body.(*Extern); ok {
			raise(e.Line, "「"+e.Name+"」は外部の関数なので、外部に出せません")
		}
		sig := sigs[e.Name]
		if !d.IsFunction || sig == nil || !sig.HasParams {
			raise(e.Line, "外部に出す関数「"+e.Name+"」には型の宣言が必要です(「数 を 二倍する は 数 を 返す」のように書きます)")
		}
		types := map[string]Node{}
		for _, p := range sig.Params {
			types[p.Part] = p.Type
		}
		e.Params = nil
		for _, p := range d.Params {
			if p.List || !p.simple() {
				raise(e.Line, "外部に出す関数「"+e.Name+"」の引数は名前だけで書いてください")
			}
			e.Params = append(e.Params, exportType(types[p.Part], e, "「"+p.Part+"」"))
		}
		result := sig.Result
		if tn, ok := result.(*TypeName); ok && tn.Name == "動作" {
			e.Action = true
			result = tn.Args[0]
		}
		e.Result = exportType(result, e, "値")
	}
}

// exportTypeNames は外部に出す関数で、C の値でそのまま渡せる型(無は値だけ)
var exportTypeNames = []string{"数", "小数", "単精度", "整数", "真偽", "文字列", "番地", "バイト列", "無"}

// exportListTypes は外部に出す関数に使えるリストの型(要素の型 → 型の名前、#208 段階3)。C では番地と長さの2つで渡す
var exportListTypes = []string{"数", "list_i64", "小数", "list_f64", "文字列", "list_str"}

// exportType は出す関数の引数・値の型 → C での渡し方。数などはそのまま、数・小数・文字列のリストとバイト列は番地と長さ、
// ほかの型(組・ほかのリスト・関数など)は中を見ない手札(val)で渡す(#208 段階3)
func exportType(te Node, e *Export, what string) string {
	if tn, ok := te.(*TypeName); ok && len(tn.Args) == 0 {
		for _, n := range exportTypeNames {
			if n == tn.Name {
				if n == "無" && what != "値" {
					raise(e.Line, "外部に出す関数「"+e.Name+"」の"+what+"に 無 は使えません(無 は値だけに書けます)")
				}
				return ffiTypes[n]
			}
		}
	}
	if tn, ok := te.(*TypeName); ok && tn.Name == "リスト" && len(tn.Args) == 1 {
		if el, ok := tn.Args[0].(*TypeName); ok && len(el.Args) == 0 {
			for k := 0; k < len(exportListTypes); k += 2 {
				if exportListTypes[k] == el.Name {
					return exportListTypes[k+1]
				}
			}
		}
	}
	return "val"
}

func isCSymbol(sym string) bool {
	if sym == "" {
		return false
	}
	for i, c := range sym {
		alpha := (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
		if !(alpha || c == '_' || (i > 0 && c >= '0' && c <= '9')) {
			return false
		}
	}
	return true
}

func moduleNames(m *Module) map[string]bool {
	names := map[string]bool{}
	for _, s := range m.Program {
		if d, ok := s.(*Define); ok && !m.Private[d.Name] {
			names[d.Name] = true
		}
	}
	for _, b := range mainLibPrimitives(m.Path) {
		names[b.Name] = true
	}
	return names
}

func checkOpenImports(statements []Node) {
	own := map[string]bool{}
	for _, s := range statements {
		if d, ok := s.(*Define); ok {
			own[d.Name] = true
		}
	}
	seen := map[string]string{}
	for _, s := range statements {
		imp, ok := s.(*Import)
		if !ok || !imp.Open {
			continue
		}
		var names []string
		for n := range moduleNames(imp.Module) {
			if !own[n] {
				names = append(names, n)
			}
		}
		sort.Strings(names)
		for _, name := range names {
			if prev, ok := seen[name]; ok && prev != imp.Module.Name {
				raisef(imp.Line, "「%s」は「%s」と「%s」の両方にあります。「%s%s%s」のように前置きを付けて使うか、片方を「%s」にしてください",
					name, prev, imp.Module.Name, imp.Module.Name, ModuleSep, name, KwImport)
			}
			seen[name] = imp.Module.Name
		}
	}
}

func joinInNodes(nodes []*LNode, modules map[string]bool) {
	for _, n := range nodes {
		n.Line.Tokens = must(joinModuleNames(n.Line.Tokens, modules))
		joinInNodes(innerNodes(n), modules)
	}
}

// innerNodes は行の深い行と、行の中の DO の字句の文(「もし … ならば 以下の手順です」+ 深い行 + 「以上」の後に
// 「そうでなければ …」が続くとき、closeIjou が手順の文を DO の字句にして行に入れる(#190))。suru_lang/loader.py の inner_nodes と同じ
func innerNodes(n *LNode) []*LNode {
	var dos []*LNode
	for _, t := range n.Line.Tokens {
		if t.Kind == TokDo {
			dos = append(dos, t.Do...)
		}
	}
	if len(dos) == 0 {
		return n.Children
	}
	return append(dos, n.Children...)
}
