// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// モジュールの読み込みと公開・非公開。Python 版の相手は suru_lang/loader.py(公開・非公開は suru_lang/parser.py)。

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"sync"
)

func importTarget(node *LNode) (string, bool, bool) {
	tokens := nosep(flatten(node))
	if len(tokens) > 0 && tokens[len(tokens)-1].Kind == TokPeriod {
		tokens = tokens[:len(tokens)-1]
	}
	found := false
	for _, t := range tokens {
		if isKw(t, KwImport) || isKw(t, KwImportPolit) || isKw(t, KwImportTe) {
			found = true
		}
	}
	if !found {
		return "", false, false
	}
	var tail []string
	if len(tokens) > 2 {
		for _, t := range tokens[2:] {
			if t.Kind == TokKw {
				tail = append(tail, t.S)
			} else {
				tail = append(tail, "\x00none")
			}
		}
	}
	okTail := eqStrings(tail, []string{KwImport}) || eqStrings(tail, []string{KwImportPolit}) ||
		eqStrings(tail, []string{KwImportTe, KwUse}) || eqStrings(tail, []string{KwImportTe, KwUsePolite})
	if !okTail || tokens[0].Kind != TokStr || !(tokens[1].Kind == TokPart && tokens[1].S == WO) || node.Line.Indent != 0 {
		raise(tokens[0].Line, "ファイルは一番外に「「数学」 を "+KwImport+"」か「「数学」 を "+KwImportTe+" "+KwUse+"」のように書いて読み込みます")
	}
	return tokens[0].S, len(tail) == 2, true
}

// 同梱の lib/ の中のファイル(「標準」など)は、このパスの名前で表す
const embeddedLibPrefix = "\x00lib/"

// StdPath は標準ライブラリのファイルのパス
var StdPath = embeddedLibPrefix + "標準" + SourceSuffix

// NetPath は通信ライブラリのファイルのパス
var NetPath = embeddedLibPrefix + "通信" + SourceSuffix

// ThreadPath はスレッドのライブラリのファイルのパス
var ThreadPath = embeddedLibPrefix + "スレッド" + SourceSuffix

// PreludePath は基本(成否・有無)のファイルのパス
var PreludePath = embeddedLibPrefix + PreludeName + SourceSuffix

// LibFS は同梱の lib/(cmd/suruc が設定する)
var LibFS fs.FS

// LibDir が空でなければ、lib/ をこのフォルダから読む
var LibDir string

func libPath(file string) string {
	if LibDir != "" {
		return filepath.Join(LibDir, file)
	}
	return embeddedLibPrefix + file
}

func readSource(path string) (string, bool) {
	if strings.HasPrefix(path, embeddedLibPrefix) {
		if LibFS == nil {
			return "", false
		}
		data, err := fs.ReadFile(LibFS, strings.TrimPrefix(path, embeddedLibPrefix))
		if err != nil {
			return "", false
		}
		return NormalizeNewlines(string(data)), true
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return "", false
	}
	return NormalizeNewlines(string(data)), true
}

func exists(path string) bool {
	if strings.HasPrefix(path, embeddedLibPrefix) {
		if LibFS == nil {
			return false
		}
		_, err := fs.Stat(LibFS, strings.TrimPrefix(path, embeddedLibPrefix))
		return err == nil
	}
	_, err := os.Stat(path)
	return err == nil
}

func absPath(p string) string {
	a, err := filepath.Abs(p)
	if err != nil {
		return filepath.Clean(p)
	}
	return a
}

func pathBase(p string) string {
	if strings.HasPrefix(p, embeddedLibPrefix) {
		return filepath.Base(strings.TrimPrefix(p, embeddedLibPrefix))
	}
	return filepath.Base(p)
}

func pathDir(p string) string {
	if strings.HasPrefix(p, embeddedLibPrefix) {
		d := filepath.Dir(strings.TrimPrefix(p, embeddedLibPrefix))
		if d == "." {
			return strings.TrimSuffix(embeddedLibPrefix, "/")
		}
		return embeddedLibPrefix + d
	}
	return filepath.Dir(p)
}

func splitExt(p string) string {
	ext := filepath.Ext(p)
	if ext == p || strings.HasPrefix(ext, ".") && len(ext) == len(p) {
		return p
	}
	return strings.TrimSuffix(p, ext)
}

func loadModule(name string, ctx *ParseContext, line Pos) *Module {
	file := name
	if !strings.HasSuffix(name, SourceSuffix) {
		file = name + SourceSuffix
	}
	var path string
	if strings.HasPrefix(ctx.BaseDir, embeddedLibPrefix) || ctx.BaseDir == strings.TrimSuffix(embeddedLibPrefix, "/") {
		path = libPath(file)
	} else {
		path = absPath(filepath.Join(ctx.BaseDir, file))
	}
	if ctx.Packages == nil && !strings.HasPrefix(ctx.BaseDir, embeddedLibPrefix) {
		ctx.Packages = FindPackages(ctx.BaseDir)
	}
	lib := embeddedLibPrefix + filepath.Clean(file)
	if LibDir != "" {
		lib = absPath(filepath.Join(LibDir, file))
	}
	if ctx.Path != "" && path == ctx.Path {
		// 「試験/会話帳.suru」の「「会話帳」 を 読み込む」: 自分自身は飛ばして、依存・プロジェクトのフォルダ・標準の lib を探す
		if p, ok := packagePath(name, ctx, line); ok {
			markLibrary(p, ctx, true)
			return loadPath(p, file, ctx, line, false)
		}
		if p, ok := projectFile(file, ctx.BaseDir); ok {
			markLibrary(p, ctx, false)
			return loadPath(p, file, ctx, line, false)
		}
		if exists(lib) {
			markLibrary(lib, ctx, true)
			return loadPath(lib, file, ctx, line, false)
		}
		raise(line, "「"+file+"」を読み込むと、自分自身を読み込むことになります(同じ名前の別のファイルなら、置き場所かファイルの名前を変えてください)")
	}
	searched := !exists(path)
	if searched {
		if p, ok := packagePath(name, ctx, line); ok {
			path = p
		} else {
			path = lib
		}
	}
	markLibrary(path, ctx, searched)
	return loadPath(path, file, ctx, line, false)
}

// libraryFiles はライブラリのファイル(同梱の lib/ と依存のもの、そこから読み込んだもの)の道。それ以外は自分のプログラム(#154)
var libraryFiles sync.Map

// markLibrary は同梱の lib/ のファイル、依存(自分のプロジェクトの外)から見つけたファイル、ライブラリから読み込んだファイルを
// ライブラリとする。自分のプロジェクトのファイルは、組.suru の名前で読み込んでも自分のプログラム
func markLibrary(path string, ctx *ParseContext, searched bool) {
	if isLibPath(path) || IsLibraryFile(ctx.Path) || (searched && !inOwnProject(path, ctx.BaseDir)) {
		libraryFiles.Store(path, true)
	}
}

// inOwnProject は path が dir を含むプロジェクト(組.suru のあるフォルダ)の中か
func inOwnProject(path, dir string) bool {
	if dir == "" || strings.HasPrefix(dir, embeddedLibPrefix) {
		return false
	}
	d := absPath(dir)
	for !exists(filepath.Join(d, ProjectConfig)) {
		parent := filepath.Dir(d)
		if parent == d {
			return false
		}
		d = parent
	}
	return strings.HasPrefix(absPath(path), d+string(filepath.Separator))
}

// IsLibraryFile は道がライブラリのファイルか
func IsLibraryFile(path string) bool {
	_, ok := libraryFiles.Load(path)
	return ok
}

// InLibrary はライブラリのファイルの中の位置か
func InLibrary(p Pos) bool { return p.File != "" && IsLibraryFile(p.File) }

func loadPath(path, file string, ctx *ParseContext, line Pos, prelude bool) *Module {
	stem := splitExt(pathBase(path))
	bad := stem == "" || isAllHiragana(stem) || strings.ContainsFunc(stem, isHiragana) || strings.ContainsAny(stem, " 　「」『』（）()、。")
	if bad {
		raise(line, "「"+stem+"」はファイルの名前に使えません(名前と同じく漢字・カタカナ・英字で書いてください)")
	}
	if ctx.Loading[path] {
		raise(line, "「"+stem+SourceSuffix+"」を読み込むと、自分自身を読み込むことになります")
	}
	if m, ok := ctx.Modules[path]; ok {
		return m
	}
	source, ok := readSource(path)
	if !ok {
		raise(line, "ファイル「"+file+"」が見つかりません")
	}
	ctx.Loading[path] = true
	if ctx.Order != nil {
		*ctx.Order = append(*ctx.Order, path)
	}
	sub := &ParseContext{Ctors: ctx.Ctors.Copy(), Types: ctx.Types.Copy(), BaseDir: pathDir(path), Path: path, Modules: ctx.Modules, Loading: ctx.Loading, Packages: ctx.Packages, InPrelude: prelude, Order: ctx.Order, FieldTypes: copyFieldTypes(ctx.FieldTypes), CStructs: copyCStructs(ctx.CStructs)}
	if !isLibPath(path) {
		sub.Qualify = stem + ModuleSep
	}
	var program []Node
	savedFile := curPosFile
	curPosFile = path
	err := try(func() {
		program = DropTests(ParseProgram(source, sub)) // 読み込んだファイルの試験と例は使わない(#193)
		for _, s := range program {
			if _, ok := s.(*Define); !ok && !isTopLevelOnly(s) {
				raise(firstLineOf(s), "読み込むファイルには定義だけを書いてください")
			}
		}
	})
	curPosFile = savedFile
	if err != nil {
		panic(moduleError(err, stem, path, line))
	}
	ctx.Ctors.Update(sub.Ctors)
	ctx.Types.Update(sub.Types)
	if len(sub.FieldTypes) > 0 {
		if ctx.FieldTypes == nil {
			ctx.FieldTypes = map[string][]FieldTypeDecl{}
		}
		for k, v := range sub.FieldTypes {
			ctx.FieldTypes[k] = v
		}
	}
	if len(sub.CStructs) > 0 {
		if ctx.CStructs == nil {
			ctx.CStructs = map[string][]CStructField{}
		}
		for k, v := range sub.CStructs {
			ctx.CStructs[k] = v
		}
	}
	m := &Module{stem, path, program, privateNames(program), source, sub.Packages}
	delete(ctx.Loading, path)
	ctx.Modules[path] = m
	return m
}

// firstLineOf は suru_lang/loader.py の first_line_of(リストの中までは見ない)
func firstLineOf(n Node) Pos {
	if n == nil {
		return Pos{}
	}
	if l := lineOf(n); l.Line != 0 {
		return l
	}
	switch v := n.(type) {
	case *Neg:
		return firstLineOf(v.Operand)
	case *If:
		for _, c := range []Node{v.Cond, v.Then, v.Otherwise} {
			if l := firstLineOf(c); l.Line != 0 {
				return l
			}
		}
	case *PValue:
		return firstLineOf(v.Expr)
	case *Proviso:
		if v.Define != nil {
			return firstLineOf(v.Define)
		}
	case *Chain:
		for _, c := range []Node{v.Call, v.Cont} {
			if l := firstLineOf(c); l.Line != 0 {
				return l
			}
		}
	case *Run:
		return firstLineOf(v.Call)
	case *Sequel:
		return firstLineOf(v.Expr)
	case *Prop:
		return firstLineOf(v.Target)
	case *Each:
		return firstLineOf(v.Target)
	case *BinOp:
		for _, c := range []Node{v.Left, v.Right} {
			if l := firstLineOf(c); l.Line != 0 {
				return l
			}
		}
	case *Not:
		return firstLineOf(v.Operand)
	case *Lambda:
		return firstLineOf(v.Body)
	case *Define:
		return firstLineOf(v.Body)
	case *Update:
		return firstLineOf(v.Target)
	case *Field:
		return firstLineOf(v.Target)
	case *Match:
		for _, c := range []Node{v.Subject, v.Default} {
			if l := firstLineOf(c); l.Line != 0 {
				return l
			}
		}
	}
	return Pos{}
}

const (
	VisPublic  = "公開とする"
	VisPrivate = "非公開とする"
)

// tryParseVisibility は「a と b は 非公開とする」「a は 公開とする」なら Visibility
func tryParseVisibility(tokens []*Token) *Visibility {
	if len(tokens) > 0 && tokens[len(tokens)-1].Kind == TokPeriod {
		tokens = tokens[:len(tokens)-1]
	}
	n := len(tokens)
	if n < 3 || tokens[n-1].Kind != TokCall || (tokens[n-1].S != VisPublic && tokens[n-1].S != VisPrivate) || !isKw(tokens[n-2], KwWa) {
		return nil
	}
	word := tokens[n-1].S
	var names []string
	for i, t := range tokens[:n-2] {
		if i%2 == 1 {
			if !isKw(t, KwTo) {
				raise(t.Line, "「"+word+"」の前には、名前を「と」で並べてください(「確保する と 解放する は "+word+"」)")
			}
		} else if t.Kind == TokWord || t.Kind == TokCall {
			names = append(names, t.S)
		} else {
			raise(t.Line, "「"+word+"」の前には、このファイルで定義した名前を書いてください")
		}
	}
	if (n-2)%2 == 0 {
		raise(tokens[n-2].Line, "「"+word+"」の前には、名前を「と」で並べてください(「確保する と 解放する は "+word+"」)")
	}
	return &Visibility{names, word == VisPublic, tokens[0].Line}
}

// privateNames は一番外の「… は 非公開とする」「… は 公開とする」から、外から見えない名前を決める
func privateNames(statements []Node) map[string]bool {
	var vis []*Visibility
	defined := map[string]bool{}
	for _, s := range statements {
		switch x := s.(type) {
		case *Visibility:
			vis = append(vis, x)
		case *Define:
			defined[x.Name] = true
		}
	}
	out := map[string]bool{}
	if len(vis) == 0 {
		return out
	}
	public := map[string]bool{}
	private := map[string]bool{}
	for _, v := range vis {
		for _, n := range v.Names {
			if !defined[n] {
				w := VisPrivate
				if v.Public {
					w = VisPublic
				}
				raise(v.Line, "「"+n+"」はこのファイルで定義していないので、"+w+"にできません")
			}
			if v.Public {
				public[n] = true
			} else {
				private[n] = true
			}
			if public[n] && private[n] {
				raise(v.Line, "「"+n+"」が「"+VisPublic+"」と「"+VisPrivate+"」の両方に書かれています")
			}
		}
	}
	if len(public) > 0 {
		for n := range defined {
			if !public[n] {
				out[n] = true
			}
		}
		return out
	}
	return private
}
