// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

// Package compiler は「する」のコンパイラ(字句解析・構文解析・型検査・LLVM IR の生成)。
// Python 版(suru_lang/。suru.py は入口)と同じ結果になるように書いている。
package compiler

import (
	"fmt"
	"math"
	"math/big"
	"os"
	"strconv"
	"strings"

	"golang.org/x/text/width"
)

// Pos は行番号と何文字目か。Col が 0 なら「何文字目か」は分からない。Line が 0 なら位置なし。
type Pos struct {
	Line int
	Col  int
	// File は読み込んだファイルの中の位置なら、そのファイルの道(本体のファイルなら "")
	File string
}

func (p Pos) IsZero() bool { return p.Line == 0 }

// fileOf は読み込んだファイルの中の位置なら「「部品.suru」の」(本体のファイルなら "")
func fileOf(p Pos) string {
	if p.File == "" {
		return ""
	}
	return "「" + pathBase(p.File) + "」の"
}

func where(p Pos) string {
	if p.Col != 0 {
		return fmt.Sprintf("%d行目 %d文字目", p.Line, p.Col)
	}
	return fmt.Sprintf("%d行目", p.Line)
}

// SuruError は「する」の構文・型のエラー
type SuruError struct {
	Message string
	Line    Pos
	// Kind は --json の「kind」(構文・型・実行・コンパイル)。"" なら呼ぶ側が決める
	Kind string
	// Origin は読み込んだファイルの中のエラーを読み込む行のエラーにしたときの、元のエラー(いちばん内側のファイルのもの)。
	// OriginFile はそのファイルの道
	Origin     *SuruError
	OriginFile string
	// Others は型の検査でいっしょに見つけた、互いに関係しない残りの間違い(#262)
	Others []*SuruError
	// Fixes は直し方の候補(#267)。--json で、ファイルの中身と照らして合うものを fixes に出す
	Fixes []Fix
}

// Fix は直し方の候補の1つ。Kind が「先頭」ならファイルの先頭に New を足し、「置換」ならエラーの位置の Old を New にする
type Fix struct {
	Kind, Old, New string
}

// FixEdit は直し方の候補を、ファイルの中の置きかえにしたもの。Line 行の Col 列から EndCol 列の手前までを Text にする(列は文字で数える)
type FixEdit struct {
	Line, Col, EndCol int
	Text              string
}

// FixEdits は e の直し方の候補のうち、lines(ファイルの中身の行)と照らして合うものを置きかえにする。
// --json の fixes と、言語サーバーのクイックフィックス(suru-ls)で使う
func FixEdits(e *SuruError, lines []string) []FixEdit {
	var out []FixEdit
	for _, f := range e.Fixes {
		if f.Kind == "先頭" {
			out = append(out, FixEdit{1, 1, 1, f.New})
			continue
		}
		line, col := e.Line.Line, e.Line.Col
		if line <= 0 || line > len(lines) || col <= 0 {
			continue
		}
		rs, old := []rune(lines[line-1]), []rune(f.Old)
		if col-1+len(old) <= len(rs) && string(rs[col-1:col-1+len(old)]) == f.Old {
			out = append(out, FixEdit{line, col, col + len(old), f.New})
		}
	}
	return out
}

// errorFixes は fixes の JSON(suru_lang/errors.py の error_fixes と同じ)。合う候補がなければ ""
func errorFixes(e *SuruError, path string) string {
	if len(e.Fixes) == 0 || path == "" {
		return ""
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	var items []string
	for _, f := range FixEdits(e, strings.Split(string(data), "\n")) {
		items = append(items, fmt.Sprintf(`{"line":%d,"column":%d,"end_line":%d,"end_column":%d,"text":%s}`, f.Line, f.Col, f.Line, f.EndCol, jsonString(f.Text)))
	}
	if len(items) == 0 {
		return ""
	}
	return `,"fixes":[` + strings.Join(items, ",") + "]"
}

// moduleError は読み込んだファイル(name・path)の中のエラー err を、読み込む行(line)のエラーにする
func moduleError(err *SuruError, name, path string, line Pos) *SuruError {
	w := ""
	if err.Line.Line != 0 {
		w = where(err.Line)
	}
	out := &SuruError{Message: "「" + name + SourceSuffix + "」の" + w + ": " + err.Message, Line: line}
	if err.Origin != nil {
		out.Origin, out.OriginFile = err.Origin, err.OriginFile
	} else {
		out.Origin, out.OriginFile = err, path
		if err.Line.File != "" {
			out.OriginFile = err.Line.File
		}
	}
	return out
}

// ErrorJSON は --json のときのエラーの1行の JSON(suru_lang/errors.py の error_json と同じ)。
// kind は e.Kind が "" のときに使う。path は本体のファイルの道。
// 型の検査がいっしょに見つけた残りの間違い(Others)も、1行に1つずつ続ける(#262)
func ErrorJSON(e *SuruError, kind, path string) string {
	out := errorJSONOne(e, kind, path)
	for _, o := range e.Others {
		out += "\n" + errorJSONOne(o, othersKind(e, kind), path)
	}
	return out
}

// othersKind は残りの間違いの kind(最初の間違いと同じ)
func othersKind(e *SuruError, kind string) string {
	if e.Kind != "" {
		return e.Kind
	}
	return kind
}

func errorJSONOne(e *SuruError, kind, path string) string {
	if e.Kind != "" {
		kind = e.Kind
	}
	if e.Origin != nil {
		path = e.OriginFile
		e = e.Origin
	}
	if e.Line.File != "" {
		path = e.Line.File
	}
	var b strings.Builder
	b.WriteString(`{"file":`)
	if path == "" {
		b.WriteString("null")
	} else {
		b.WriteString(jsonString(path))
	}
	b.WriteString(`,"line":`)
	if e.Line.Line == 0 {
		b.WriteString("null")
	} else {
		b.WriteString(strconv.Itoa(e.Line.Line))
	}
	b.WriteString(`,"column":`)
	if e.Line.Line == 0 || e.Line.Col == 0 {
		b.WriteString("null")
	} else {
		b.WriteString(strconv.Itoa(e.Line.Col))
	}
	b.WriteString(`,"kind":` + jsonString(kind) + `,"rule":null,"message":` + jsonString(e.Message) + errorFixes(e, path) + "}")
	return b.String()
}

// jsonString は Python の json.dumps(s, ensure_ascii=False) と同じ JSON の文字列
func jsonString(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			if r < 0x20 {
				fmt.Fprintf(&b, `\u%04x`, r)
			} else {
				b.WriteRune(r)
			}
		}
	}
	b.WriteByte('"')
	return b.String()
}

func (e *SuruError) Error() string {
	if e.Line.Line != 0 {
		return fileOf(e.Line) + where(e.Line) + ": " + e.Message
	}
	return e.Message
}

func errAt(line Pos, format string, args ...any) *SuruError {
	if len(args) == 0 {
		return &SuruError{Message: format, Line: line}
	}
	return &SuruError{Message: fmt.Sprintf(format, args...), Line: line}
}

func displayWidth(s string) int {
	n := 0
	for _, r := range s {
		k := width.LookupRune(r).Kind()
		if k == width.EastAsianWide || k == width.EastAsianFullwidth {
			n += 2
		} else {
			n++
		}
	}
	return n
}

// SplitLines は Python の str.splitlines と同じに行に分ける
func SplitLines(s string) []string {
	var out []string
	var b strings.Builder
	rs := []rune(s)
	for i := 0; i < len(rs); i++ {
		c := rs[i]
		switch c {
		case '\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\u0085', ' ', ' ':
			out = append(out, b.String())
			b.Reset()
		case '\r':
			if i+1 < len(rs) && rs[i+1] == '\n' {
				i++
			}
			out = append(out, b.String())
			b.Reset()
		default:
			b.WriteRune(c)
		}
	}
	if b.Len() > 0 {
		out = append(out, b.String())
	}
	return out
}

// FormatError はエラーの文と、分かれば該当する行と位置の印(^)を返す。
// 型の検査がいっしょに見つけた残りの間違い(Others)も続ける(#262)
func FormatError(e *SuruError, source string, haveSource bool) string {
	out := formatErrorOne(e, source, haveSource)
	for _, o := range e.Others {
		out += "\n" + formatErrorOne(o, source, haveSource)
	}
	return out
}

func formatErrorOne(e *SuruError, source string, haveSource bool) string {
	out := "エラー: " + e.Error()
	var lines []string
	if haveSource {
		lines = SplitLines(source)
	}
	if e.Line.Line > 0 && e.Line.Line <= len(lines) {
		raw := lines[e.Line.Line-1]
		out += "\n  " + strings.ReplaceAll(raw, "\t", "    ")
		if e.Col() != 0 {
			rs := []rune(raw)
			k := e.Col() - 1
			if k > len(rs) {
				k = len(rs)
			}
			pre := strings.ReplaceAll(string(rs[:k]), "\t", "    ")
			out += "\n  " + strings.Repeat(" ", displayWidth(pre)) + "^"
		}
	}
	return out
}

func (e *SuruError) Col() int { return e.Line.Col }

// NormalizeNewlines は Python のテキストモードの読み込みと同じに改行をそろえる
func NormalizeNewlines(s string) string {
	s = strings.ReplaceAll(s, "\r\n", "\n")
	return strings.ReplaceAll(s, "\r", "\n")
}

// --- Python の数の表示 ---

// pyFloatRepr は Python の repr(float) と同じ文字列
func pyFloatRepr(f float64) string {
	if math.IsInf(f, 1) {
		return "inf"
	}
	if math.IsInf(f, -1) {
		return "-inf"
	}
	if math.IsNaN(f) {
		return "nan"
	}
	s := strconv.FormatFloat(f, 'e', -1, 64) // d.ddde±XX
	neg := false
	if s[0] == '-' {
		neg = true
		s = s[1:]
	}
	mant, expS, _ := strings.Cut(s, "e")
	exp, _ := strconv.Atoi(expS)
	digits := strings.Replace(mant, ".", "", 1)
	var r string
	if exp < -4 || exp >= 16 {
		m := digits[:1]
		if len(digits) > 1 {
			m += "." + digits[1:]
		}
		sign := "+"
		if exp < 0 {
			sign = "-"
			exp = -exp
		}
		r = fmt.Sprintf("%se%s%02d", m, sign, exp)
	} else if exp < 0 {
		r = "0." + strings.Repeat("0", -exp-1) + digits
	} else {
		if len(digits) <= exp+1 {
			r = digits + strings.Repeat("0", exp+1-len(digits)) + ".0"
		} else {
			r = digits[:exp+1] + "." + digits[exp+1:]
		}
	}
	if neg {
		r = "-" + r
	}
	return r
}

// NumKind は数のトークンの値の種類(Python の int / float / bool / ())
type NumKind int

const (
	NInt NumKind = iota
	NFloat
	NBool
	NEmpty
)

// NumVal は数のトークンの値
type NumVal struct {
	Kind NumKind
	I    *big.Int
	F    float64
	B    bool
}

func (v NumVal) String() string {
	switch v.Kind {
	case NInt:
		return v.I.String()
	case NFloat:
		return pyFloatRepr(v.F)
	case NBool:
		if v.B {
			return "True"
		}
		return "False"
	}
	return "()"
}

func (v NumVal) Neg() NumVal {
	switch v.Kind {
	case NInt:
		return NumVal{Kind: NInt, I: new(big.Int).Neg(v.I)}
	case NFloat:
		return NumVal{Kind: NFloat, F: -v.F}
	case NBool:
		if v.B {
			return NumVal{Kind: NInt, I: big.NewInt(-1)}
		}
		return NumVal{Kind: NInt, I: big.NewInt(0)}
	}
	return v
}
