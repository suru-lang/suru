// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 構文解析の土台(ParseContext・C構造体の型)。Python 版の相手は suru_lang/nodes.py と suru_lang/parser.py。

import (
	"fmt"
)

// --- 例外のかわり(Python の raise / try と同じ流れにするため panic を使う) ---

func raise(line Pos, msg string) { panic(&SuruError{Message: msg, Line: line}) }

func raisef(line Pos, format string, args ...any) {
	panic(&SuruError{Message: fmt.Sprintf(format, args...), Line: line})
}

func must[T any](v T, err error) T {
	if err != nil {
		if se, ok := err.(*SuruError); ok {
			panic(se)
		}
		panic(err)
	}
	return v
}

// try は f の中の SuruError を返す(ほかの panic はそのまま)
func try(f func()) (err *SuruError) {
	defer func() {
		if r := recover(); r != nil {
			if se, ok := r.(*SuruError); ok {
				err = se
				return
			}
			panic(r)
		}
	}()
	f()
	return nil
}

// --- 型の名前と形の名前 ---

type CtorInfo struct {
	Type   string
	Fields []string
}

// CtorMap は順番を保つ 形 → (型, フィールド名) の表
type CtorMap struct {
	keys []string
	m    map[string]CtorInfo
}

func newCtorMap() *CtorMap { return &CtorMap{m: map[string]CtorInfo{}} }

func (c *CtorMap) Get(k string) (CtorInfo, bool) { v, ok := c.m[k]; return v, ok }
func (c *CtorMap) Has(k string) bool             { _, ok := c.m[k]; return ok }
func (c *CtorMap) Set(k string, v CtorInfo) {
	if _, ok := c.m[k]; !ok {
		c.keys = append(c.keys, k)
	}
	c.m[k] = v
}
func (c *CtorMap) Keys() []string { return c.keys }
func (c *CtorMap) Copy() *CtorMap {
	n := newCtorMap()
	for _, k := range c.keys {
		n.Set(k, c.m[k])
	}
	return n
}
func (c *CtorMap) Update(o *CtorMap) {
	for _, k := range o.keys {
		c.Set(k, o.m[k])
	}
}

// TypeMap は順番を保つ 型 → [形] の表
type TypeMap struct {
	keys []string
	m    map[string][]string
}

func newTypeMap() *TypeMap { return &TypeMap{m: map[string][]string{}} }

func (t *TypeMap) Get(k string) ([]string, bool) { v, ok := t.m[k]; return v, ok }
func (t *TypeMap) Has(k string) bool             { _, ok := t.m[k]; return ok }
func (t *TypeMap) Set(k string, v []string) {
	if _, ok := t.m[k]; !ok {
		t.keys = append(t.keys, k)
	}
	t.m[k] = v
}
func (t *TypeMap) Copy() *TypeMap {
	n := newTypeMap()
	for _, k := range t.keys {
		n.Set(k, t.m[k])
	}
	return n
}
func (t *TypeMap) Update(o *TypeMap) {
	for _, k := range o.keys {
		t.Set(k, o.m[k])
	}
}

// 小数・整数は数の別名(外部の関数の宣言で C の double・int を表す)。番地は C のポインタ
// 無は外部の関数の値がないこと(C の void。する では 0)。バイト列は変更できないバイトの並び
var builtinTypes = []string{"数", "文字列", "真偽", "リスト", "関数", "動作", "小数", "整数", "番地", "バイト列", "無", "入出力動作", "単精度", "C形"}

// KwExtern は外部の関数・ライブラリの印
const KwExtern = "外部の"

// KwMainThread は「外部の「SDL3」 を 主スレッドで 読み込む」
const KwMainThread = "主スレッドで"

// ffiTypeNames は外部の関数に渡せる型(書く順)と C の型
var ffiTypeNames = []string{"数", "小数", "整数", "真偽", "文字列", "番地", "バイト列", "無", "単精度"}
var ffiTypes = map[string]string{"数": "i64", "小数": "f64", "整数": "i32", "真偽": "bool", "文字列": "str", "番地": "ptr",
	"バイト列": "bytes", "無": "void", "単精度": "f32"}
var builtinTypeSet = setOf(builtinTypes...)

const typeVarNames = "甲乙丙丁戊己庚辛壬癸"

// ParseContext は構文解析で使う、定義済みの型と形の名前
type ParseContext struct {
	Ctors   *CtorMap
	Types   *TypeMap
	BaseDir string
	Modules map[string]*Module // 絶対パス → Module(読み込み中は nil)
	// Order は読み込みを始めた順の道(suru_lang/nodes.py の ParseContext.modules の順。どの ParseContext でも同じものを指す)
	Order   *[]string
	Loading map[string]bool
	// Packages はプロジェクトの依存(名前 → Package)。nil なら、初めて読み込むときに BaseDir から探す
	Packages map[string]Package
	// InPrelude は 基本.suru そのものを読んでいるとき(基本を自動で読み込まない)
	InPrelude bool
	// Qualify は読み込んだファイル(lib/ のものを除く)を解析しているときの「部品内の」。そのファイルの型と形の名前に付ける
	Qualify string
	// Path は解析しているファイルの絶対パス(自分と同じ名前のファイルを読み込むときに飛ばす。分からなければ "")
	Path string
	// FieldTypes はフィールドの型を書いた型 → フィールドの型(「番号 は 数 で … の 組」)
	FieldTypes map[string][]FieldTypeDecl
	// CStructs は C構造体の型 → フィールドと C の型(スカラーの名前か、別の C構造体の型の名前、#241)
	CStructs map[string][]CStructField
}

// CStructField は C構造体のフィールドの名前と C の型
type CStructField struct {
	Name  string
	CType string
}

// CStruct は「時間 とは 秒 は 符号付き64 で ナノ秒 は 符号付き64 の C構造体」の「C構造体」(#241)
const CStruct = "C構造体"

// CStructValueTypes は C構造体のフィールドに書ける C の型 → する の中の値の型
var CStructValueTypes = map[string]string{
	"符号付き8": "数", "符号付き16": "数", "符号付き32": "数", "符号付き64": "数",
	"符号なし8": "数", "符号なし16": "数", "符号なし32": "数", "符号なし64": "数",
	"単精度": "小数", "小数": "小数", "番地": "番地", "真偽": "真偽",
}

const cStructTypesText = "符号付き8・16・32・64、符号なし8・16・32・64、単精度・小数・番地・真偽か、別の C構造体の型"

func isCStructWord(t *Token) bool { return t.Kind == TokWord && t.S == CStruct && !t.Quoted }

// cFieldType は C構造体のフィールドの型の字句を、C の型の名前(スカラーか C構造体の型)にする
func (c *ParseContext) cFieldType(td *TypeDef, field string, toks []*Token, tds []*TypeDef) string {
	if len(toks) == 1 && toks[0].Kind == TokWord {
		name := toks[0].S
		if _, ok := CStructValueTypes[name]; ok {
			return name
		}
		if _, ok := c.CStructs[name]; ok {
			return name
		}
		for _, t := range tds {
			if t.CStruct && t.Name == name {
				return name
			}
		}
	}
	line := td.Line
	if len(toks) > 0 {
		line = toks[0].Line
	}
	what := ""
	if len(toks) == 1 && toks[0].Kind == TokWord {
		what = "「" + toks[0].S + "」"
	}
	raise(line, "C構造体「"+td.Name+"」のフィールド「"+field+"」の型"+what+"は C の型ではありません(書けるのは "+cStructTypesText+")")
	return ""
}

// checkCStructCycle は C構造体が自分自身を(入れ子を通して)値で持つとエラーにする(大きさが決まらない)
func checkCStructCycle(name string, cs map[string][]CStructField, path []string, line Pos) {
	for _, p := range path {
		if p == name {
			raise(line, "C構造体「"+path[0]+"」が自分自身をフィールドに持っています(番地 で指してください)")
		}
	}
	for _, f := range cs[name] {
		if _, ok := cs[f.CType]; ok {
			checkCStructCycle(f.CType, cs, append(append([]string{}, path...), name), line)
		}
	}
}

// resolveFieldTypes はフィールドの型を書いた型の、型の字句を読む(型の定義をすべて集めてから。後ろで定義する型も書ける)
func (c *ParseContext) resolveFieldTypes(tds []*TypeDef) {
	for _, td := range tds {
		if td.FieldTypes == nil {
			continue
		}
		if c.FieldTypes == nil {
			c.FieldTypes = map[string][]FieldTypeDecl{}
		}
		if td.CStruct {
			if c.CStructs == nil {
				c.CStructs = map[string][]CStructField{}
			}
			var fs []CStructField
			for _, ft := range td.FieldTypes {
				fs = append(fs, CStructField{ft.Name, c.cFieldType(td, ft.Name, ft.Toks, tds)})
			}
			c.CStructs[td.Name] = fs
			continue
		}
		var out []FieldTypeDecl
		for _, ft := range td.FieldTypes {
			out = append(out, FieldTypeDecl{ft.Name, parseTypeAll(ft.Toks, td.Line)})
		}
		c.FieldTypes[td.Name] = out
	}
	for _, td := range tds {
		if !td.CStruct {
			continue
		}
		checkCStructCycle(td.Name, c.CStructs, nil, td.Line)
		// する の中ではふつうの組: 整数は 数、単精度・小数 は 小数(#241)
		var out []FieldTypeDecl
		for _, f := range c.CStructs[td.Name] {
			t := f.CType
			if v, ok := CStructValueTypes[t]; ok {
				t = v
			}
			out = append(out, FieldTypeDecl{f.Name, &TypeName{t, nil}})
		}
		c.FieldTypes[td.Name] = out
	}
}

func copyCStructs(m map[string][]CStructField) map[string][]CStructField {
	out := map[string][]CStructField{}
	for k, v := range m {
		out[k] = v
	}
	return out
}

func copyFieldTypes(m map[string][]FieldTypeDecl) map[string][]FieldTypeDecl {
	out := map[string][]FieldTypeDecl{}
	for k, v := range m {
		out[k] = v
	}
	return out
}

func NewParseContext(baseDir string) *ParseContext {
	return &ParseContext{Ctors: newCtorMap(), Types: newTypeMap(), BaseDir: baseDir,
		Modules: map[string]*Module{}, Loading: map[string]bool{}, Order: &[]string{}}
}

func (c *ParseContext) add(td *TypeDef) {
	if c.Types.Has(td.Name) || builtinTypeSet[td.Name] {
		raisef(td.Line, "型「%s」は既に定義されています", td.Name)
	}
	var names []string
	for _, ct := range td.Ctors {
		names = append(names, ct.Name)
	}
	count := func(x string) int {
		n := 0
		for _, y := range names {
			if y == x {
				n++
			}
		}
		return n
	}
	for _, ct := range td.Ctors {
		if count(ct.Name) > 1 {
			raisef(td.Line, "形「%s」が2回書かれています", ct.Name)
		}
		if info, ok := c.Ctors.Get(ct.Name); ok {
			raisef(td.Line, "形「%s」は既に型「%s」で使われています", ct.Name, info.Type)
		}
		for _, f := range ct.Fields {
			if count(f) > 0 || f == td.Name || c.Ctors.Has(f) || c.Types.Has(f) {
				raisef(td.Line, "フィールド名「%s」は型や形の名前と同じにできません", f)
			}
		}
	}
	c.Types.Set(td.Name, names)
	for _, ct := range td.Ctors {
		c.Ctors.Set(ct.Name, CtorInfo{td.Name, append([]string{}, ct.Fields...)})
	}
}

var curCtx = NewParseContext(".")

func isCtor(t *Token) bool { return t != nil && t.Kind == TokWord && curCtx.Ctors.Has(t.S) }

func isNullary(name string) bool {
	info, ok := curCtx.Ctors.Get(name)
	return ok && len(info.Fields) == 0
}
