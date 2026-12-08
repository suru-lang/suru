// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics
//
// 追加の許可(GPL 第7条): このコンパイラが出力する LLVM IR・オブジェクト・実行ファイルは、
// 出力の中にこのコンパイラ由来の部分が含まれていても、GPL の対象にはなりません。
// 出力は、元にした する のプログラムの作者が好きなライセンスで配れます。

package compiler

// LLVM IR を作る土台(関数の組み立て・GC の安全点・Compiler)。Python 版の相手は suru_lang/compile.py。

import (
	"fmt"
	"math"
	"math/big"
	"sort"
	"strings"
)

// --- LLVM IR の生成(suru_lang/compile.py と同じ IR を出す) ---

// ffiIR は外部の関数の C の型 → LLVM IR の型
var ffiIR = map[string]string{"i64": "i64", "f64": "double", "f32": "float", "i32": "i32", "bool": "i32", "str": "ptr", "ptr": "ptr", "bytes": "ptr",
	"void": "void", "val": "ptr"} // val は外部に出す関数の手札(#208)

// LinkMark は IR の中の、リンクするライブラリの印(ビルドで読む)
const LinkMark = "; suru-link: "

// ExportMark は IR の中の、外部に出す関数の印(「; suru-export: C の名前 型の字 する の名前」、共有ライブラリとヘッダを作るときに読む、#208)
const ExportMark = "; suru-export: "

var partIDs = map[string]int{"を": 0, "に": 1, "で": 2, "から": 3, "へ": 4, "より": 5, "が": 6}
var opIDs = map[string]int{"+": 0, "-": 1, "*": 2, "/": 3, "%": 4, "^": 5, "<": 6, ">": 7, "<=": 8, ">=": 9, "==": 10, "!=": 11}

var intMax = new(big.Int).Sub(new(big.Int).Lsh(big.NewInt(1), 62), big.NewInt(1))
var intMin = new(big.Int).Neg(new(big.Int).Lsh(big.NewInt(1), 62))

const decls = `
declare ptr @rt_alloc(i64)
declare i64 @rt_ffi_i64(i64, ptr, i32, i32)
declare i32 @rt_ffi_i32(i64, ptr, i32, i32)
declare double @rt_ffi_f64(i64, ptr, i32, i32)
declare float @rt_ffi_f32(i64, ptr, i32, i32)
declare ptr @rt_ffi_mt_buf()
declare void @rt_ffi_main(ptr, ptr)
declare i32 @rt_ffi_bool(i64, ptr, i32, i32)
declare ptr @rt_ffi_str(i64, ptr, i32, i32)
declare ptr @rt_ffi_ptr(i64, ptr, i32, i32)
declare ptr @rt_ffi_fnptr(i64, ptr, i32, i32)
declare ptr @rt_ffi_bytes(i64, ptr, i32, i32)
declare void @rt_ffi_pre()
declare void @rt_ffi_post()
declare i64 @rt_ffi_from_i64(i64, ptr, i32)
declare i64 @rt_ffi_from_i32(i32)
declare i64 @rt_ffi_from_bool(i32)
declare i64 @rt_ffi_from_str(ptr)
declare i64 @rt_ffi_from_ptr(ptr)
declare i64 @rt_ffi_action(i64, ptr, i32)
declare i64 @rt_bool(i32)
declare i64 @rt_float(double)
declare i64 @rt_str(ptr, i64)
declare i64 @rt_list(i64, ptr)
declare i64 @rt_make_fn(ptr, i32, ptr, ptr, ptr)
declare i64 @rt_lazy(ptr, ptr)
declare i64 @rt_force(i64)
declare void @rt_def_ctor(ptr, ptr, i32, ptr)
declare void @rt_trait(ptr)
declare void @rt_trait_method(ptr, ptr, i32, ptr, i32, i32, i64)
declare void @rt_impl(ptr, ptr, ptr, i64)
declare i64 @rt_binop(i32, i64, i64, i32)
declare i64 @rt_neg(i64, i32)
declare i32 @rt_truthy(i64)
declare i32 @rt_truth(i64, ptr, i32)
declare i64 @rt_pred_check(i64, ptr, i32)
declare i32 @rt_eq(i64, i64)
declare i64 @rt_field(i64, ptr, i32)
declare i64 @rt_field_result(i64, i32)
declare i64 @rt_prop(i64, ptr, i32)
declare i64 @rt_each_check(i64, i32)
declare i32 @rt_is_list_len(i64, i64)
declare i64 @rt_list_at(i64, i64)
declare i32 @rt_is_ctor(i64, ptr)
declare i64 @rt_rec_at(i64, i64)
declare i64 @rt_named_get(i64, ptr)
declare i64 @rt_bind_seq(i64, i64, i32, ptr, i32)
declare void @rt_no_match(i64, ptr, i32)
declare void @rt_run_outside(i32)
declare void @rt_fail(ptr, i32)
declare i64 @rt_construct(ptr, i32, ptr, i32)
declare i64 @rt_update(i64, i32, ptr, ptr, i32)
declare i64 @rt_call(i64, i32, ptr, ptr, i32)
declare i64 @rt_call_ex(i64, i32, ptr, ptr, ptr, i32)
declare i64 @rt_ref(i64, i32, ptr, ptr, ptr, i32)
declare i64 @rt_chain_then(i64, i64, i32)
declare i64 @rt_do_run(i64, i64, ptr, i32)
declare i64 @rt_do_unwrap(i64, i64, ptr, ptr, i32)
declare i64 @rt_unwrap(i64, ptr, i32)
declare i64 @rt_trace(i64, ptr, i32)
declare i64 @rt_do_seq(i64, i64, i32)
declare i64 @rt_do_result(i64)
declare i64 @rt_std(ptr)
declare i64 @rt_global_cached(ptr, ptr, i32)
declare void @rt_top(i64)
declare i64 @rt_export(ptr, i32, ptr, ptr, ptr, i32)
declare i32 @rt_enter(i32)
declare void @rt_leave(i32)
declare void @rt_top_unwrap(i64)
declare void @rt_safepoint()
@rt_gc_stop = external dso_local global i32
@rt_sp_tick = external thread_local(localexec) global i32
declare {i64, i1} @llvm.sadd.with.overflow.i64(i64, i64)
declare {i64, i1} @llvm.ssub.with.overflow.i64(i64, i64)
declare {i64, i1} @llvm.smul.with.overflow.i64(i64, i64)
`

func compileError(msg string) { panic(&SuruError{Message: msg}) }

// lineBase: 読み込んだファイルの行は、本体の行の後ろに続けて番号を振る(道 → 足す数)。実行時ライブラリの suru_files で戻す
var lineBase = map[string]int{}

func lineCount(text string) int { return strings.Count(text, "\n") + 1 }

func posOf(p Pos) int {
	col := p.Col
	if col > 0x7FF {
		col = 0x7FF
	}
	n := p.Line
	if n != 0 && p.File != "" {
		n += lineBase[p.File]
	}
	if n > 0xFFFFF {
		n = 0xFFFFF
	}
	return n | (col << 20)
}

// loadedModules は読み込んだファイル(読み込みを始めた順)
func loadedModules(ctx *ParseContext) []*Module {
	var out []*Module
	if ctx.Order == nil {
		return out
	}
	for _, p := range *ctx.Order {
		if m := ctx.Modules[p]; m != nil {
			out = append(out, m)
		}
	}
	return out
}

// setLineBase は読み込んだファイルごとの、行の番号に足す数を決める
func setLineBase(ctx *ParseContext, source string) {
	lineBase = map[string]int{}
	base := lineCount(source)
	for _, m := range loadedModules(ctx) {
		lineBase[m.Path] = base
		base += lineCount(m.Source)
	}
}

// filesTable は読み込んだファイルの、行の番号に足した数・名前・中身(実行時エラーの表示に使う)
func (c *Compiler) filesTable() string {
	mods := loadedModules(c.ctx)
	var bases, names, srcs, libs []string
	for _, m := range mods {
		bases = append(bases, fmt.Sprintf("i32 %d", lineBase[m.Path]))
		lib := 0
		if IsLibraryFile(m.Path) {
			lib = 1
		}
		libs = append(libs, fmt.Sprintf("i32 %d", lib))
		names = append(names, "ptr "+c.stringConst(pathBase(m.Path)))
		g := fmt.Sprintf("@fs.%d", c.nextID())
		c.globals = append(c.globals, fmt.Sprintf(`%s = private unnamed_addr constant [%d x i8] c"%s\00"`, g, len(m.Source)+1, irBytes(m.Source)))
		srcs = append(srcs, "ptr "+g)
	}
	arr := func(items []string) string {
		if len(items) == 0 {
			return "zeroinitializer"
		}
		return "[" + strings.Join(items, ", ") + "]"
	}
	n := len(mods)
	return fmt.Sprintf("@suru_file_base = constant [%d x i32] %s\n@suru_file_name = constant [%d x ptr] %s\n@suru_file_src = constant [%d x ptr] %s\n@suru_file_lib = constant [%d x i32] %s\n@suru_nfiles = constant i64 %d",
		n, arr(bases), n, arr(names), n, arr(srcs), n, arr(libs), n)
}

func irBytes(data string) string {
	var b strings.Builder
	for i := 0; i < len(data); i++ {
		c := data[i]
		if c >= 0x20 && c < 0x7F && c != 0x22 && c != 0x5C {
			b.WriteByte(c)
		} else {
			fmt.Fprintf(&b, "\\%02X", c)
		}
	}
	return b.String()
}

func doubleBits(x float64) uint64 {
	if math.IsNaN(x) {
		// Python の float('nan') と同じビット
		if math.Signbit(x) {
			return 0xFFF8000000000000
		}
		return 0x7FF8000000000000
	}
	return math.Float64bits(x)
}

func doubleHex(x float64) string { return fmt.Sprintf("0x%016X", doubleBits(x)) }

// --- 名前の結びつき ---

type fnInfo struct {
	name    string
	order   []string
	direct  string
	wrapper string
	// lib はライブラリで定義した関数(自分のプログラムから呼ぶときに、呼んだ場所を覚える)
	lib bool
}

type binding struct {
	kind  string // slot / lfn / gfn / gval / gconst
	owner *fnGen
	slot  int
	lazy  bool
	info  *fnInfo
	g     string
}

type scope struct {
	parent *scope
	fg     *fnGen
	vars   map[string]*binding
	order  []string
}

func newScope(parent *scope, fg *fnGen) *scope {
	return &scope{parent: parent, fg: fg, vars: map[string]*binding{}}
}

func (s *scope) set(name string, b *binding) {
	if _, ok := s.vars[name]; !ok {
		s.order = append(s.order, name)
	}
	s.vars[name] = b
}

func (s *scope) lookup(name string) *binding {
	for x := s; x != nil; x = x.parent {
		if b, ok := x.vars[name]; ok {
			return b
		}
	}
	return nil
}

type fnGen struct {
	cg      *Compiler
	parent  *fnGen
	lines   []string
	entry   []string
	n       int
	nslots  int
	escapes bool
	label   string
}

func newFnGen(cg *Compiler, parent *fnGen) *fnGen {
	return &fnGen{cg: cg, parent: parent, nslots: 1, label: "b0", lines: []string{"b0:"}}
}

func (f *fnGen) tmp() string {
	f.n++
	return fmt.Sprintf("%%t%d", f.n)
}

func (f *fnGen) newLabel() string {
	f.n++
	return fmt.Sprintf("L%d", f.n)
}

func (f *fnGen) emit(line string) { f.lines = append(f.lines, "  "+line) }

func (f *fnGen) start(label string) {
	f.lines = append(f.lines, label+":")
	f.label = label
}

func (f *fnGen) call(ret, fn, args string) string {
	if ret == "void" {
		f.emit("call void " + fn + "(" + args + ")")
		return ""
	}
	t := f.tmp()
	f.emit(t + " = call " + ret + " " + fn + "(" + args + ")")
	return t
}

func (f *fnGen) newSlot() int {
	k := f.nslots
	f.nslots++
	return k
}

func (f *fnGen) array(values []string) string {
	if len(values) == 0 {
		return "null"
	}
	f.n++
	arr := fmt.Sprintf("%%arr%d", f.n)
	f.entry = append(f.entry, fmt.Sprintf("  %s = alloca i64, i32 %d", arr, len(values)))
	for i, v := range values {
		p := f.tmp()
		f.emit(fmt.Sprintf("%s = getelementptr i64, ptr %s, i64 %d", p, arr, i))
		f.emit(fmt.Sprintf("store i64 %s, ptr %s", v, p))
	}
	return arr
}

func (f *fnGen) frameOf(owner *fnGen) string {
	p, g := "%fr", f
	for g != owner {
		t := f.tmp()
		f.emit(t + " = load ptr, ptr " + p)
		p, g = t, g.parent
		if g == nil {
			compileError("内部エラー: フレームが見つかりません")
		}
	}
	return p
}

func (f *fnGen) storeSlot(k int, v string) {
	p := f.tmp()
	f.emit(fmt.Sprintf("%s = getelementptr i64, ptr %%fr, i64 %d", p, k))
	f.emit(fmt.Sprintf("store i64 %s, ptr %s", v, p))
}

func (f *fnGen) loadSlot(owner *fnGen, k int) string {
	fr := f.frameOf(owner)
	p := f.tmp()
	f.emit(fmt.Sprintf("%s = getelementptr i64, ptr %s, i64 %d", p, fr, k))
	t := f.tmp()
	f.emit(fmt.Sprintf("%s = load i64, ptr %s", t, p))
	return t
}

// 関数の入口の安全点: GC がほかのスレッドを止めたいとき(rt_gc_stop が 1)は、ここで止まる(Python 版の SAFEPOINT と同じ)。
// する のコードを呼ばない関数(葉)には置かない
const safepoint = `  %sp = load atomic i32, ptr @rt_gc_stop monotonic, align 4
  %spc = icmp ne i32 %sp, 0
  br i1 %spc, label %sp.wait, label %b0
sp.wait:
  call void @rt_safepoint()
  br label %b0`

// 自分だけを呼ぶ再帰の関数の安全点(#81): スレッドごとの数(rt_sp_tick)を減らし、64 回に1回だけ rt_gc_stop を見る。
// Python 版の SAFEPOINT_SELF と同じ
const safepointSelf = `  %tk = load i32, ptr @rt_sp_tick, align 4
  %tk1 = sub i32 %tk, 1
  store i32 %tk1, ptr @rt_sp_tick, align 4
  %tkz = icmp eq i32 %tk1, 0
  br i1 %tkz, label %sp.tick, label %b0
sp.tick:
  store i32 64, ptr @rt_sp_tick, align 4
` + safepoint

// 呼んでも する のコードに戻らない実行時の関数(Python 版の LEAF_SAFE と同じ)
var leafSafe = map[string]bool{}

func init() {
	for _, n := range strings.Fields(`@rt_alloc @rt_bool @rt_float @rt_str @rt_list @rt_make_fn @rt_lazy @rt_binop @rt_neg @rt_truthy
@rt_truth @rt_pred_check @rt_eq @rt_field @rt_field_result @rt_prop @rt_each_check @rt_is_list_len @rt_list_at
@rt_is_ctor @rt_rec_at @rt_named_get @rt_no_match @rt_fail @rt_construct @rt_update @rt_global_cached
@llvm.sadd.with.overflow.i64 @llvm.ssub.with.overflow.i64 @llvm.smul.with.overflow.i64`) {
		leafSafe[n] = true
	}
}

// entrySafepoint は関数の入口の安全点: 葉なら置かない、自分だけを呼ぶなら間引く、ほかはいつも見る(Python 版の entry_safepoint と同じ)
func entrySafepoint(header string, lines []string) string {
	self := ""
	if i := strings.Index(header, "@"); i >= 0 {
		if j := strings.IndexAny(header[i:], "( \t\n"); j >= 0 && header[i+j] == '(' {
			self = header[i : i+j]
		}
	}
	leaf, onlySelf := true, true
	forEachCall(lines, func(name string) {
		if !leafSafe[name] {
			leaf = false
			if name != self {
				onlySelf = false
			}
		}
	})
	switch {
	case leaf:
		return "  br label %b0"
	case onlySelf && self != "":
		return safepointSelf
	}
	return safepoint
}

// 行の中の呼び出しの名前ごとに f を呼ぶ(Python 版の CALL_RE と同じ読み方: 「call 」の後の最初の @ か % から「(」まで)
func forEachCall(lines []string, f func(string)) {
	for _, l := range lines {
		for rest := l; ; {
			i := strings.Index(rest, "call ")
			if i < 0 {
				break
			}
			if i > 0 && isWordByte(rest[i-1]) {
				rest = rest[i+5:]
				continue
			}
			rest = rest[i+5:]
			j := strings.IndexAny(rest, "@%")
			if j < 0 {
				break
			}
			name := rest[j:]
			k := strings.IndexAny(name, "( \t\n")
			if k < 0 || name[k] != '(' {
				rest = name[1:]
				continue
			}
			f(name[:k])
			rest = name[k:]
		}
	}
}

func isWordByte(c byte) bool {
	return c == '_' || c >= '0' && c <= '9' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= 0x80
}

func (f *fnGen) finish(header string) string {
	var b strings.Builder
	size := len(header) + 128
	for _, e := range f.entry {
		size += len(e) + 1
	}
	for _, l := range f.lines {
		size += len(l) + 1
	}
	b.Grow(size)
	b.WriteString(header + " {\nentry:")
	for _, e := range f.entry {
		b.WriteString("\n" + e)
	}
	if f.escapes {
		fmt.Fprintf(&b, "\n  %%fr = call ptr @rt_alloc(i64 %d)", f.nslots*8)
	} else {
		fmt.Fprintf(&b, "\n  %%fr = alloca i64, i32 %d", f.nslots)
	}
	b.WriteString("\n  store ptr %up, ptr %fr\n" + entrySafepoint(header, f.lines))
	for _, l := range f.lines {
		b.WriteString("\n" + l)
	}
	b.WriteString("\n}")
	return b.String()
}

// --- コンパイラ ---

type Compiler struct {
	ctx         *ParseContext
	source      string
	globals     []string
	roots       []string // 値を入れる大域変数(GC の根)
	functions   []string
	consts      []string
	cstrings    map[string]string
	partArrays  map[string]string
	ptrArrays   map[string]string
	strValues   map[string]string
	floatValues map[uint64]string
	globalCache map[string]string
	n           int
	modules     map[string]*scope
	initFg      *fnGen
	ffiDecls    map[string]string // 外部の関数の名前 → declare の行
	ffiWhere    map[string]Pos    // 外部の関数の名前 → 初めに宣言した位置
	linkLibs    []string          // リンクするライブラリ(ExternLib.Path)
	cshim       cShim             // C構造体を値で渡す外部の関数の C の中継(#241)
	exports     []string          // 外部に出す関数の「C の名前 型の字 する の名前」(#208)
}

func newCompiler(ctx *ParseContext, source string) *Compiler {
	return &Compiler{ctx: ctx, source: source, cstrings: map[string]string{}, partArrays: map[string]string{},
		ptrArrays: map[string]string{}, strValues: map[string]string{}, floatValues: map[uint64]string{},
		globalCache: map[string]string{}, modules: map[string]*scope{}, ffiDecls: map[string]string{}, ffiWhere: map[string]Pos{}}
}

func (c *Compiler) nextID() int {
	c.n++
	return c.n
}

func (c *Compiler) stringConst(s string) string {
	if name, ok := c.cstrings[s]; ok {
		return name
	}
	name := fmt.Sprintf("@s.%d", c.nextID())
	c.globals = append(c.globals, fmt.Sprintf(`%s = private unnamed_addr constant [%d x i8] c"%s\00"`, name, len(s)+1, irBytes(s)))
	c.cstrings[s] = name
	return name
}

func (c *Compiler) particleTable(parts []string) string {
	if len(parts) == 0 {
		return "null"
	}
	ids := make([]string, len(parts))
	for i, p := range parts {
		ids[i] = fmt.Sprintf("i32 %d", partIDs[p])
	}
	key := strings.Join(ids, ", ")
	if name, ok := c.partArrays[key]; ok {
		return name
	}
	name := fmt.Sprintf("@p.%d", c.nextID())
	c.globals = append(c.globals, fmt.Sprintf("%s = private unnamed_addr constant [%d x i32] [%s]", name, len(parts), key))
	c.partArrays[key] = name
	return name
}

func (c *Compiler) pointerTable(names []string) string {
	if len(names) == 0 {
		return "null"
	}
	key := strings.Join(names, "\x00\x01")
	if name, ok := c.ptrArrays[key]; ok {
		return name
	}
	name := fmt.Sprintf("@n.%d", c.nextID())
	items := make([]string, len(names))
	for i, x := range names {
		items[i] = "ptr " + c.stringConst(x)
	}
	c.globals = append(c.globals, fmt.Sprintf("%s = private unnamed_addr constant [%d x ptr] [%s]", name, len(names), strings.Join(items, ", ")))
	c.ptrArrays[key] = name
	return name
}

func (c *Compiler) newGlobal(prefix string) string {
	name := fmt.Sprintf("@%s.%d", prefix, c.nextID())
	c.globals = append(c.globals, name+" = internal global i64 0")
	c.roots = append(c.roots, name)
	return name
}

func (c *Compiler) strValue(s string) string {
	if g, ok := c.strValues[s]; ok {
		return g
	}
	g := c.newGlobal("sv")
	c.consts = append(c.consts, fmt.Sprintf("  %%c%s = call i64 @rt_str(ptr %s, i64 %d)", g[1:], c.stringConst(s), len(s)))
	c.consts = append(c.consts, fmt.Sprintf("  store i64 %%c%s, ptr %s", g[1:], g))
	c.strValues[s] = g
	return g
}

func (c *Compiler) floatValue(x float64) string {
	key := doubleBits(x)
	if g, ok := c.floatValues[key]; ok {
		return g
	}
	g := c.newGlobal("fv")
	c.consts = append(c.consts, fmt.Sprintf("  %%c%s = call i64 @rt_float(double %s)", g[1:], doubleHex(x)))
	c.consts = append(c.consts, fmt.Sprintf("  store i64 %%c%s, ptr %s", g[1:], g))
	c.floatValues[key] = g
	return g
}

func typeNameOf(n Node) string {
	t := fmt.Sprintf("%T", n)
	return strings.TrimPrefix(t, "*compiler.")
}

func (c *Compiler) compile(program []Node, path string) string {
	ini := newFnGen(c, nil)
	c.initFg = ini
	for _, ctor := range c.ctx.Ctors.Keys() {
		info, _ := c.ctx.Ctors.Get(ctor)
		ini.call("void", "@rt_def_ctor", fmt.Sprintf("ptr %s, ptr %s, i32 %d, ptr %s", c.stringConst(ctor), c.stringConst(info.Type), len(info.Fields), c.pointerTable(info.Fields)))
	}
	sc := c.module(program, path)
	c.exportWrappers(program, sc)
	top := newScope(sc, ini)
	for _, s := range program {
		if _, ok := s.(*Define); ok || isTopLevelOnly(s) {
			continue
		}
		v := c.emit(s, top, ini)
		if isTopUnwrapDo(s) {
			ini.call("void", "@rt_top_unwrap", "i64 "+v)
		} else {
			ini.call("void", "@rt_top", "i64 "+v)
		}
	}
	ini.emit("ret i64 0")
	main := ini.finish("define internal i64 @suru_init(ptr %up)")
	c.functions = append(c.functions, main)
	entry := "define void @suru_main() {\nentry:\n" + strings.Join(c.consts, "\n") + "\n  %r = call i64 @suru_init(ptr null)\n  ret void\n}"
	source := fmt.Sprintf(`@suru_source = constant [%d x i8] c"%s\00"`, len(c.source)+1, irBytes(c.source)) + "\n" + c.filesTable()
	var b strings.Builder
	size := len(decls) + len(source) + len(entry) + 256
	for _, g := range c.globals {
		size += len(g) + 1
	}
	for _, f := range c.functions {
		size += len(f) + 1
	}
	b.Grow(size)
	b.WriteString("; 「する」のコンパイラが作った LLVM IR\n")
	for _, lib := range c.linkLibs {
		b.WriteString(LinkMark + lib + "\n")
	}
	for _, sym := range c.exports {
		b.WriteString(ExportMark + sym + "\n")
	}
	b.WriteString(c.cshim.marks())
	b.WriteString(decls)
	syms := make([]string, 0, len(c.ffiDecls))
	for k := range c.ffiDecls {
		syms = append(syms, k)
	}
	sort.Strings(syms)
	for _, k := range syms {
		b.WriteString("\n" + c.ffiDecls[k])
	}
	b.WriteString("\n" + source)
	for _, g := range c.globals {
		b.WriteString("\n" + g)
	}
	for _, f := range c.functions {
		b.WriteString("\n" + f)
	}
	b.WriteString("\n" + entry + "\n")
	b.WriteString(c.rootsTable() + "\n")
	return b.String()
}

// rootsTable は GC の根: 値を入れる大域変数の一覧(runtime/suru_rt.c の suru_roots)。
func (c *Compiler) rootsTable() string {
	table := "zeroinitializer"
	if len(c.roots) > 0 {
		items := make([]string, len(c.roots))
		for i, g := range c.roots {
			items[i] = "ptr " + g
		}
		table = "[" + strings.Join(items, ", ") + "]"
	}
	return fmt.Sprintf("@suru_roots = constant [%d x ptr] %s\n@suru_nroots = constant i64 %d", len(c.roots), table, len(c.roots))
}
