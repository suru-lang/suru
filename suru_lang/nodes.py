# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""構文木の節(Num・Call・Define など)と、解析中の型の情報(ParseContext)"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .lexer import T_WORD
from .errors import SuruError

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from .lexer import Token


# ---------------------------------------------------------------------------
# 構文木
# ---------------------------------------------------------------------------


@dataclass
class Num:
    value: Any
    line: int = field(default=0, compare=False)


@dataclass
class Str:
    value: str
    line: int = field(default=0, compare=False)


@dataclass
class Var:
    name: str
    line: int
    quoted: bool = field(default=False, compare=False)


@dataclass
class ListLit:
    """「1 と 2 と 3」"""

    items: list


@dataclass
class Prop:
    """「リスト の 先頭」"""

    target: Any
    name: str
    line: int


@dataclass
class Each:
    """「リスト の それぞれ」。呼び出しの引数に置くと、その呼び出しを要素ごとに行う"""

    target: Any
    line: int


@dataclass
class BinOp:
    op: str
    left: Any
    right: Any
    line: int


@dataclass
class Neg:
    operand: Any


@dataclass
class Not:
    """「…でない」"""

    operand: Any
    line: int


@dataclass
class Call:
    name: str
    args: dict  # 助詞 → 式
    line: int


@dataclass
class Ref:
    """「三倍すること」「1 を 加算すること」: 関数の値(引数が足りなければ部分適用)"""

    name: str
    args: dict
    line: int


@dataclass
class Lambda:
    params: list  # [(助詞, パターン)]。パターンは名前か名前のリスト
    body: Any
    line: int


@dataclass
class If:
    cond: Any
    then: Any
    otherwise: Any


@dataclass
class Define:
    name: str
    params: list  # [(助詞, パターン)]
    body: Any  # 式 または Block
    is_function: bool
    line: int
    test: str = ""  # 試験のまとまりか例なら、試験の名前(「二倍」「二倍するの例」)。名前で呼べず、通常の実行とビルドでは捨てる
    example: Any = None  # 例なら (実際の式, 期待の式)


@dataclass
class Block:
    statements: list  # Define と式。最後は式


@dataclass
class Proviso:
    """「ただし、合計とは、a+b。」: 直前の定義に付け足す局所定義
    (性質の定義の後なら「ただし、x を 文字列化する。」のような関数の宣言も書ける)"""

    define: Define | None
    line: int
    sig: tuple | None = None  # (関数名, 引数)


# --- 動作(副作用) ---


@dataclass
class Chain:
    """「入力してから、表示する」: call の動作を行い、その結果を cont の中の HOLE に入れる"""

    call: Any
    cont: Any
    line: int


@dataclass(eq=False)
class Run:
    """「入力した 結果」: 手順の中で動作を行った結果。
    unwrap なら「…した 中身」: 成功(有)なら中の値、失敗(無)なら一番内側の関数か手順がその失敗を返す"""

    call: Any
    line: int
    unwrap: bool = False
    fn: str = ""  # 「した 中身」を書いた関数の名前(失敗の経路に使う)


@dataclass
class Do:
    """「手順（文。文。…）」「…。それから、…。」: 文を順に行う"""

    statements: list
    line: int
    sequel: bool = False  # 「それから」で作った並び
    io: bool = False  # 「入出力手順」: 値は動作でなければならない


@dataclass
class Sequel:
    """「それから、…」の文(前の文に付け足す)"""

    expr: Any
    line: int


# --- 組・選択肢の型 ---


@dataclass
class TypeDef:
    """「点 とは 横 と 縦 の 組」「図形 とは 半径 の 円 か 幅 と 高 の 長方形」"""

    name: str
    ctors: list  # [(形の名前, [フィールド名])]
    line: int
    # 「番号 は 数 で 名前 は 文字列 の 組」と型を書いたとき: フィールド名 → 型の字句(書かなければ None)
    field_types: dict | None = None
    # 「秒 は 符号付き64 で ナノ秒 は 符号付き64 の C構造体」(#241)。フィールドの型は C の型
    c_struct: bool = False


@dataclass
class Construct:
    """「3 と 4 の 点」"""

    ctor: str
    items: list
    line: int


@dataclass
class NamedConstruct:
    """「横 は 3 で 縦 は 4 の 点」"""

    ctor: str
    fields: list  # [(フィールド名, 式)]
    line: int


@dataclass
class Update:
    """「横 は 10 の p」: p の 横 だけを変えた新しい組"""

    target: Any
    fields: list
    line: int


@dataclass
class Field:
    """「p の 横」"""

    target: Any
    name: str
    line: int


# --- パターンマッチ ---


@dataclass
class PBind:
    """新しい変数に結びつける"""

    name: str


@dataclass
class PSeq:
    """決まった長さのリストを要素ごとに調べる(場合ごとの関数定義の「a と b を」や、複数の引数)"""

    items: list


@dataclass
class PValue:
    """値と等しいか調べる(「空」「0」、すでにある変数など)"""

    expr: Any


@dataclass
class PCtor:
    """「半径 の 円」「x と y の 点」「赤」"""

    ctor: str
    items: list
    line: int


@dataclass
class PNamed:
    """「先頭 は x で 残り は 他」「横 は a の 点」"""

    fields: list  # [(フィールド名, パターン)]
    ctor: str | None
    line: int


@dataclass
class Match:
    """「もし 形 が 半径 の 円 ならば … 幅 と 高 の 長方形 ならば …」"""

    subject: Any
    cases: list  # [(パターン, 条件か None, 式)]
    default: Any
    line: int
    fname: str = ""  # 場合ごとの関数定義から作ったときの関数名


# --- 性質(型クラス) ---


@dataclass
class TraitDecl:
    """「比較可能 という 性質 とは」+ 関数の宣言と既定の実装"""

    name: str
    sigs: list  # [(関数名, 引数)]
    defaults: list  # [Define]
    line: int


@dataclass
class TraitImpl:
    """「点 は 比較可能」+ その型での関数の定義"""

    type_name: str
    trait: str
    defs: list  # [Define]
    line: int


@dataclass
class TypeSig:
    """型の宣言(型注釈)。「数 を 階乗する は 数」「税率 は 数」。実行には使わず、型の検査で使う。
    params は関数なら [(助詞, 型)]、値なら None。型は TypeName / TypeFun / TypeVarName"""

    name: str
    params: list | None
    result: Any
    line: int


@dataclass
class TypeName:
    """「数」「数 の リスト」「（数 と 文字列） の 点」"""

    name: str
    args: list


@dataclass
class TypeFun:
    """「（数 を 受け取って 数 を 返すこと）」"""

    params: list  # [(助詞, 型)]
    result: Any


@dataclass
class TypeVarName:
    """「甲」「乙」: どんな型でもよい(同じ宣言の中では同じ型)"""

    name: str


@dataclass
class Module:
    """読み込んだファイル。program は一番外の文(定義だけ)"""

    name: str  # 「数学・円周率」の「数学」
    path: str
    program: list
    private: frozenset = frozenset()  # 「… は 非公開とする」で外から見えない名前
    source: str = field(default="", repr=False, compare=False)  # ファイルの中身(コンパイルした実行ファイルのエラーの表示に使う)


@dataclass
class Import:
    """「「数学」 を 読み込む」: 数学.suru の定義を「数学・名前」で使えるようにする"""

    module: Module
    line: int
    open: bool = False  # 「読み込んで 使う」: 中の名前を前置きなしでも使う
    auto: bool = False  # 書かずに自動で読み込んだ基本(成否・有無)
    test: bool = False  # 試験のまとまりのために自動で読み込んだ「試験」(通常のビルドでは捨てる)


@dataclass
class ExternLib:
    """「外部の「m」 を 読み込む」: C の呼び出し規約で呼べるライブラリ(.so / .dylib)を使う"""

    name: str  # 書いたとおり(「m」「./libあれ.so」)
    path: str  # 短い名前(「m」)か、ファイルなら絶対パス
    line: int
    main_thread: bool = False  # 「外部の「m」 を 主スレッドで 読み込む」


@dataclass
class Extern:
    """「x を 余弦にする とは 外部の「cos」」の本体。型の宣言から引数と値の C の型を決める。
    params は定義の引数の順に C の型(FFI_TYPES の値)、result は値の C の型、action は値が動作か"""

    symbol: str
    line: int
    libs: list = field(default_factory=list)  # このファイルの ExternLib.path
    params: list = field(default_factory=list)
    result: str = ""
    action: bool = False
    main_thread: bool = False  # 主スレッドで呼ぶ(同じファイルに「… を 主スレッドで 読み込む」がある)
    pointer: str = ""  # 「外部の（f）」なら、関数の番地を持つ引数の名前(C には渡さない)
    # 「外部の「f」（a と 0 と b）」なら、C に渡す引数の並び: ("引数", 定義の引数の番号) か ("定数", 整数)。
    # 読んだときは ("名前", 名前) で、attach_externs が番号にする。空なら定義の引数の順
    cargs: list = field(default_factory=list)
    # 値で渡す・返す C構造体(引数か値の型が「struct:時間」)の並び: 型 → [(フィールド名, C の型)]。入れ子も入れる(#241)
    structs: dict = field(default_factory=dict)


@dataclass
class Export:
    """「以下は外部に出す関数です」の中の1行「二倍する は 「nibai」」: 関数を他の言語から呼べる C の関数として出す(#208)。
    params は定義の引数の順に C の型(FFI_TYPES の値)、result は値の C の型(void も)、action は値が動作か(attach_exports が入れる)"""

    name: str
    symbol: str
    line: int
    params: list = field(default_factory=list)
    result: str = ""
    action: bool = False


@dataclass
class Visibility:
    """「確保する と 解放する は 非公開とする」: 読み込んだ側から見えるか"""

    names: list
    public: bool
    line: int


VIS_PUBLIC = "公開とする"
VIS_PRIVATE = "非公開とする"

TOP_LEVEL_ONLY = (TypeDef, TraitDecl, TraitImpl, TypeSig, Import, ExternLib, Visibility, Export)
TYPE_VAR_NAMES = "甲乙丙丁戊己庚辛壬癸"
# 小数・整数・単精度は数の別名(外部の関数の宣言で C の double・int・float を表す)。番地は C のポインタ
# 無は外部の関数の値がないこと(C の void。する では 0)。バイト列は変更できないバイトの並び
BUILTIN_TYPES = ("数", "文字列", "真偽", "リスト", "関数", "動作", "小数", "整数", "番地", "バイト列", "無", "入出力動作", "単精度", "C形")
# 外部の関数に渡せる型 → C の型の名前(バイト列は引数だけ、無は値だけ)
FFI_TYPES = {"数": "i64", "小数": "f64", "整数": "i32", "真偽": "bool", "文字列": "str", "番地": "ptr",
             "バイト列": "bytes", "無": "void", "単精度": "f32"}


class ParseContext:
    """構文解析で使う、定義済みの型と形の名前(「3 と 4 の 点」を読むために先に集める)"""

    def __init__(self, ctors: dict | None = None, types: dict | None = None, base_dir: str = ".",
                 modules: dict | None = None, path: str = ""):
        self.ctors: dict[str, tuple[str, list]] = dict(ctors or {})  # 形 → (型, フィールド名)
        self.types: dict[str, list] = dict(types or {})  # 型 → [形]
        # フィールドの型を書いた型 → {フィールド名: 型の書き方(TypeName など)}(「番号 は 数 で … の 組」)
        self.field_types: dict[str, dict] = {}
        # C構造体の型 → [(フィールド名, C の型)](C の型はスカラーの名前か、別の C構造体の型の名前、#241)
        self.c_structs: dict[str, list] = {}
        self.base_dir = base_dir  # 「「数学」 を 読み込む」で探すフォルダ
        self.modules: dict[str, Any] = dict(modules or {})  # 読み込んだファイル(絶対パス → Module。読み込み中は None)
        self.packages: dict[str, str] | None = None  # プロジェクトの依存(名前 → フォルダ)。None なら初めて読み込むときに探す
        self.path = os.path.abspath(path) if path else ""  # 解析しているファイル(自分と同じ名前のファイルを読み込むときに飛ばす)
        self.in_prelude = False  # 基本.suru そのものを読んでいる(基本を自動で読み込まない)
        # 読み込んだファイル(lib/ のものを除く)を解析しているときは「部品内の」。そのファイルの型と形の名前に付ける
        self.qualify = ""
        # 対話モード: 前の入力で読み込んだファイル(準クォートと導出の関数を探す)と、前の入力の型の定義の行(新しい順)
        self.session_modules: list = []
        self.session_nodes: list = []

    def copy(self) -> "ParseContext":
        c = ParseContext(self.ctors, self.types, self.base_dir, self.modules)
        c.packages = self.packages
        c.path = self.path
        c.field_types = dict(self.field_types)
        c.c_structs = dict(self.c_structs)
        c.session_modules = self.session_modules
        c.session_nodes = self.session_nodes
        return c

    def resolve_field_types(self, tds: list) -> None:
        """フィールドの型を書いた型の、型の字句を読む(型の定義をすべて集めてから。後ろで定義する型も書ける)"""
        for td in tds:
            if td.field_types is None:
                continue
            if td.c_struct:
                self.c_structs[td.name] = [(f, _parser.c_field_type(td, f, toks, tds, self)) for f, toks in td.field_types.items()]
                continue
            self.field_types[td.name] = {f: _parser.parse_type_all(toks, td.line) for f, toks in td.field_types.items()}
        for td in tds:
            if td.c_struct:
                _parser.check_c_struct_cycle(td.name, self.c_structs, [], td.line)
                # する の中ではふつうの組: 整数は 数、単精度・小数 は 小数(#241)
                self.field_types[td.name] = {
                    f: TypeName(_parser.C_STRUCT_VALUE_TYPES.get(t, t), []) for f, t in self.c_structs[td.name]}

    def add(self, td: TypeDef) -> None:
        if td.name in self.types or td.name in BUILTIN_TYPES:
            raise SuruError(f"型「{td.name}」は既に定義されています", td.line)
        names = [c for c, _ in td.ctors]
        for c, fields in td.ctors:
            if names.count(c) > 1:
                raise SuruError(f"形「{c}」が2回書かれています", td.line)
            if c in self.ctors:
                raise SuruError(f"形「{c}」は既に型「{self.ctors[c][0]}」で使われています", td.line)
            for f in fields:
                if f in names or f == td.name or f in self.ctors or f in self.types:
                    raise SuruError(f"フィールド名「{f}」は型や形の名前と同じにできません", td.line)
        self.types[td.name] = names
        for c, fields in td.ctors:
            self.ctors[c] = (td.name, list(fields))


_CTX = ParseContext()  # 解析中のプログラムの型(parse_program が設定する)


def is_ctor(tok: "Token | None") -> bool:
    return tok is not None and tok.kind == T_WORD and tok.value in _CTX.ctors


def is_nullary(name: str) -> bool:
    return name in _CTX.ctors and not _CTX.ctors[name][1]



# 構文木をたどるメソッドを、ノードのクラスの名前で引く(#298)。インタプリタは eval_<ノード>、
# 型の検査は infer_<ノード>、コンパイラは emit_<ノード>。引いた結果はクラスごとに覚えておく
_VISIT: dict = {}


def visit_method(owner: type, prefix: str, node: Any) -> Any:
    """owner クラスの「prefix + ノードのクラスの名前」のメソッド(関数)。なければ None"""
    key = (owner, prefix, type(node))
    f = _VISIT.get(key, _VISIT)
    if f is _VISIT:
        f = _VISIT[key] = getattr(owner, prefix + type(node).__name__, None)
    return f


# 後の層のモジュール。関数の中でだけ使うので、このモジュールを全部読んでから読み込む(読み込みが輪にならないように)
from . import parser as _parser
