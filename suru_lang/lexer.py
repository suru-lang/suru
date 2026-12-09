# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""字句解析: 行を字句(Token)に分ける。句読点の書き方・準クォートの中身・行の分け方も"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .errors import Pos, SuruError


# ---------------------------------------------------------------------------
# 字句解析
# ---------------------------------------------------------------------------

SPACES = {" ", "　", "\t"}
INDENT_WIDTH = {" ": 1, "　": 2, "\t": 4}  # 全角スペースは半角2つ分として数える
COMMENT_STARTS = ("#", "＃", "※")
OPEN_PARENS = {"(", "（"}
CLOSE_PARENS = {")", "）"}

# 記号は NFKC 正規化した上で判定する(全角の＋－＊／＜＞＝も使える)
OPERATORS = {
    "+": "+", "-": "-", "−": "-", "*": "*", "×": "*", "/": "/", "÷": "/",
    "%": "%", "^": "^", "**": "^",
    "==": "==", "=": "==", "!=": "!=", "≠": "!=",
    "<": "<", ">": ">", "<=": "<=", "≦": "<=", "≤": "<=", ">=": ">=", "≧": ">=", "≥": ">=",
}

KW_TO = "と"          # リストを作る: 1 と 2 と 3
KW_TOWA = "とは"      # 定義
KW_NO = "の"          # 性質: リスト の 先頭
KW_GA = "が"          # 等しい: リスト が 空
KW_IF = "もし"
KW_THEN = "ならば"
KW_ELSE = "そうでなければ"
KW_LAMBDA = "受け取って"  # 無名関数: x を 受け取って x * 2 を 返すこと
KW_RETURN = "返すこと"
KW_EMPTY = "空"
KW_PROVISO = "ただし"  # 局所定義を前の定義に付け足す: … 。ただし、合計とは、a+b。
KW_KA = "か"          # 選択肢の型: 図形 とは 半径 の 円 か 幅 と 高 の 長方形
KW_WA = "は"          # 名前つきの組: 横 は 3 で 縦 は 4 の 点 / 性質の実装: 点 は 比較可能
KW_TOIU = "という"    # 性質の定義: 比較可能 という 性質 とは …
KW_KUMI = "組"        # 組の定義: 点 とは 横 と 縦 の 組
KW_SEISHITSU = "性質"
KW_SOREKARA = "それから"  # 前の文に続けて行う: 「やあ」を表示する。それから、「またね」を表示する。
KW_KATSU = "かつ"      # 真偽の「かつ」、パターンの条件: 半径 の 円 かつ 半径 > 10 ならば …
KW_MATAHA = "または"   # 真偽の「または」
KW_DAKE = "だけ"       # 要素が1つのリスト: 404 だけ(#250)
DESU = "です"       # 文末の飾り: 「p とは 3 と 4 の 点 です。」の「です」は読み捨てる
KW_HENSU = "返す"    # 関数の型の宣言の終わりの飾り: 「数 を 階乗する は 数 を 返す」の「を 返す」は読み捨てる
KW_HENSU_POLITE = "返します"
RESERVED_MARKS = {"・": "中黒「・」"}
MODULE_MARK = "内"  # 読み込んだファイルの中の名前: 数学内の円周率
MODULE_SEP = MODULE_MARK + "の"
KW_IMPORT = "読み込む"  # 「数学」 を 読み込む
KW_IMPORT_POLITE = "読み込みます"
KW_IMPORT_TE = "読み込んで"  # 「数学」 を 読み込んで 使う: 前置きなしで使う
KW_USE = "使う"
KW_USE_POLITE = "使います"
KW_MAIN_THREAD = "主スレッドで"  # 外部の「SDL3」 を 主スレッドで 読み込む
KW_EXTERN = "外部の"  # 外部の「m」 を 読み込む / x を 余弦にする とは 外部の「cos」
KW_IJOU = "以上"  # 「以下の手順です」と「もし 値 が」の場合分けを閉じる言葉
KW_IKA = "以下の手順"  # 「挨拶する とは 以下の手順です」+ 文 + 「以上」
KW_IKA_IO = "以下の入出力手順"
IKA_WORDS = {KW_IKA: "手順", KW_IKA_IO: "入出力手順"}
# 外部の関数のまとまり: 「以下は外部の入出力動作です」+ 1行に1つの関数 + 「以上です」(#174)。
# 文の頭なので「以下は」と書きます。「以下の外部の…」も同じ意味で書けます(0.9.0 の書き方)
KW_IKA_EXT_IO = "以下は外部の入出力動作"
KW_IKA_EXT = "以下は外部の関数"
KW_IKA_EXT_IO_NO = "以下の外部の入出力動作"
KW_IKA_EXT_NO = "以下の外部の関数"
# 他の言語に出す関数のまとまり: 「以下は外部に出す関数です」+ 1行に1つ「二倍する は 「nibai」」+ 「以上です」(#208)
KW_IKA_EXPORT = "以下は外部に出す関数"
EXT_IO_WORDS = (KW_IKA_EXT_IO, KW_IKA_EXT_IO_NO)
EXT_BLOCK_WORDS = (KW_IKA_EXT_IO, KW_IKA_EXT, KW_IKA_EXT_IO_NO, KW_IKA_EXT_NO)
# 同じファイルの試験(#193): 「以下は「二倍」の試験です」+ 手順の文 + 「以上です」。通常の実行とビルドでは捨てる
TEST_HEAD_OPEN = "以下は「"
TEST_HEAD_CLOSE = "」の試験"
TEST_LIB = "試験"  # 試験のまとまりがあれば、「試験」 を 読み込んで 使う(書かなくてよい)
# 例(#193): 「例えば （2 を 二倍する） は 4 です」。すぐ上の定義の例で、試験のときに確かめる
KW_EXAMPLE = "例えば"


def test_head(name: str) -> str:
    """試験のまとまりの頭の言葉(「以下は「二倍」の試験」)"""
    return TEST_HEAD_OPEN + name + TEST_HEAD_CLOSE


def is_test_head(tok: "Token | None") -> bool:
    return (tok is not None and tok.kind == T_KW and isinstance(tok.value, str)
            and tok.value.startswith(TEST_HEAD_OPEN) and tok.value.endswith(TEST_HEAD_CLOSE))


def test_head_name(tok: "Token") -> str:
    return tok.value[len(TEST_HEAD_OPEN):-len(TEST_HEAD_CLOSE)]

KEYWORDS = {
    KW_TO, KW_TOWA, KW_NO, KW_GA, KW_IF, KW_THEN, KW_ELSE, KW_LAMBDA, KW_RETURN, KW_PROVISO,
    KW_KA, KW_WA, KW_TOIU, KW_KUMI, KW_SEISHITSU, KW_SOREKARA, KW_KATSU, KW_MATAHA, DESU, KW_HENSU, KW_HENSU_POLITE, KW_DAKE,
    KW_IMPORT, KW_IMPORT_POLITE, KW_IMPORT_TE, KW_USE, KW_USE_POLITE, KW_IJOU, KW_IKA, KW_IKA_IO,
    KW_IKA_EXT_IO, KW_IKA_EXT, KW_IKA_EXT_IO_NO, KW_IKA_EXT_NO, KW_IKA_EXPORT,
}
KANJI_KEYWORDS = {KW_KUMI, KW_SEISHITSU, KW_IJOU}
CONTINUATION_KEYWORDS = {KW_THEN, KW_ELSE}
# 書き方を案内するエラー(#155)
EACH_LAMBDA_MESSAGE = ("「それぞれ」の後には「…する」で終わる関数の名前を書きます"
                       "(無名関数を使うときは「xs を （x を 受け取って … を 返すこと） で 写像する」と書きます)")
MATCH_CALL_MESSAGE = ("「もし 値 が」の場合分けで値に呼び出しを書くときは、括弧で囲んでください"
                      "(「もし （s を JSON解析する） が」のように書きます)")
PROVISO_INDENT_MESSAGE = "「ただし」は、付け足す定義の行と同じ字下げで書いてください(字下げした行は前の行の続きとして読みます)"  # 行頭に来たら前の文の続きとみなす

# 引数を区別する格助詞。長いものから順に照合する(「より」「から」を先に)
PARTICLES = ("より", "から", "を", "に", "で", "へ")
WO = "を"

# 句読点の書き方: 「。」は文の終わり、「、」は区切り(スペースと同じ)
PERIOD = "。"
COMMA = "、"
# ひらがなを含む名前を囲む括弧(「」は文字列なので『』を使う)
NAME_OPEN, NAME_CLOSE = "『", "』"
# 将来の書き方のために予約している記号

SURU = "する"       # 終止形: パイプラインの終わり
SHITE = "して"      # 連用形: 結果を次の関数の「を」へ渡す
KOTO = "すること"   # 名詞化: 関数そのもの(値)
SHITEKARA = "してから"  # 前の動作を行ってから、その結果を次の関数の「を」へ渡す(バインド)
SHITA = "した"      # 「入力した 結果」: 手順の中で動作を行い、その結果を値として使う
DEARU = "である"    # 述語(真偽を返す関数): n が 偶数である
DENAI = "でない"    # 述語の否定: n が 偶数でない
DEARUKOTO = "であること"  # 述語そのもの(値): 偶数であること
GA = "が"           # 述語の主語の助詞
# 丁寧語: 「三倍します」は「三倍する」、「三倍しまして」は「三倍して」と同じに読む
POLITE_FORMS = {"します": SURU, "しまして": SHITE, "しましてから": SHITEKARA}

# 予約語ではなく、決まった位置でだけ特別な意味になる言葉
RESULT = "結果"     # 「入力 の 結果 を 数値にする」「入力した 結果」
CONTENT = "中身"    # 「安全除算した 中身」: 成功(有)なら中の値、失敗(無)ならその失敗を返す(Rust の ?)
TEJUN = "手順"      # 「手順（文。文。…）」: 文を順に行う
TEJUN_IO = "入出力手順"  # 動作(IO)だけの手順。型の検査で値が動作かを確かめる
HOLE = "\0前の結果"  # 「してから」の後ろの関数に渡す値(内部の名前)

PROPERTIES = {"先頭", "残り", "最後", "長さ", "それぞれ"}


# 字句の種類(Token.kind)。打ち間違いが黙って通らないように、文字列でなくこの名前で書く(#298)。
# Go 版の compiler/lexer.go の Tok… と同じ値
T_NUM = "NUM"
T_STR = "STR"
T_OP = "OP"
T_LP = "LP"
T_RP = "RP"
T_WORD = "WORD"
T_KW = "KW"
T_PART = "PART"
T_CALL = "CALL"
T_PERIOD = "PERIOD"
T_SEP = "SEP"
T_DO = "DO"
T_DERIVE = "DERIVE"
T_QUASI = "QUASI"


@dataclass
class Token:
    kind: str  # NUM STR OP LP RP WORD KW PART CALL PERIOD SEP(「、」や行の切れ目。場合分けの区切り)
    value: Any
    line: int
    form: str = ""  # CALL のとき "する" / "して" / "すること"
    quoted: bool = False  # 『』で囲んだ名前
    negated: bool = False  # 「…でない」
    qualified: bool = False  # 読み込んだファイルの型か形の名前に、そのファイルの前置きを付けたもの(「部品内の点」)

    def __repr__(self) -> str:
        return f"{self.kind}:{self.value}{('/' + self.form) if self.form else ''}"


def is_hiragana(c: str) -> bool:
    return "ぁ" <= c <= "ゟ"


def is_all_hiragana(word: str) -> bool:
    return bool(word) and all(is_hiragana(c) for c in word)


def hiragana_function_error(stem: str, line: int) -> SuruError:
    return SuruError(
        f"「{stem}する」のように、ひらがなだけの関数名は使えません。"
        f"「する」の前に漢字かカタカナを入れてください(例:「{stem}」→「変換」「ヘンカン」)",
        line,
    )


def hiragana_name_error(name: str, line: int) -> SuruError:
    return SuruError(
        f"ひらがなだけの名前「{name}」は使えません(助詞と区別できないため)。"
        f"漢字かカタカナを使うか、{NAME_OPEN}{name}{NAME_CLOSE} のように{NAME_OPEN}{NAME_CLOSE}で囲んでください",
        line,
    )


def call_token(stem: str, form: str, line: int) -> Token:
    """呼び出しのトークン。述語(である/でない/であること)は「…である」という名前の関数にする"""
    if form in (DEARU, DENAI):
        return Token(T_CALL, stem + DEARU, line, SURU, negated=form == DENAI)
    if form == DEARUKOTO:
        return Token(T_CALL, stem + DEARU, line, KOTO)
    return Token(T_CALL, stem + SURU, line, POLITE_FORMS.get(form, form))


def is_predicate(name: str) -> bool:
    return name.endswith(DEARU)


def _classify_call(word: str, line: int) -> Token | None:
    # 「しまして」は「して」で終わるので、丁寧語の形を先に照合する
    for form in (DEARUKOTO, DEARU, DENAI, KOTO, SURU, "しましてから", SHITEKARA, "しまして", SHITE, "します", SHITA):
        if word.endswith(form) and len(word) > len(form):
            stem = word[: -len(form)]
            if is_all_hiragana(stem):
                raise hiragana_function_error(stem, line)
            return call_token(stem, form, line)
    return None


def _classify(word: str, line: int, quoted: bool = False) -> list[Token]:
    if quoted:
        # 『』で囲んだ部分は分けない。後ろに「する」などが続けば関数名
        call = _classify_call(word, line)
        return [call] if call is not None else [Token(T_WORD, word, line, quoted=True)]
    norm = unicodedata.normalize("NFKC", word)
    if norm in OPERATORS or word in OPERATORS:
        return [Token(T_OP, OPERATORS.get(norm, OPERATORS.get(word)), line)]
    for conv in (int, float):
        try:
            return [Token(T_NUM, conv(norm), line)]
        except ValueError:
            pass
    if word in PARTICLES:
        return [Token(T_PART, word, line)]
    if word in KEYWORDS:
        return [Token(T_KW, word, line)]
    if word.endswith(DESU) and len(word) > len(DESU):
        # 「点です」「5です」: 後ろの「です」を分ける
        return _classify(word[: -len(DESU)], line) + [Token(T_KW, DESU, line)]
    if word in ("真", "偽"):
        return [Token(T_NUM, word == "真", line)]
    if word == KW_EMPTY:
        return [Token(T_NUM, (), line)]
    # 「を加算する」「で除算する」「を返すこと」のように助詞が関数名にくっついていたら分ける。
    # ただし助詞の直後がひらがなのとき(「へんかんする」など)は分けない。
    for p in PARTICLES:
        rest = word[len(p):]
        if word.startswith(p) and rest and not is_hiragana(rest[0]):
            if rest in (KW_RETURN, KW_HENSU, KW_HENSU_POLITE):
                return [Token(T_PART, p, line), Token(T_KW, rest, line)]
            call = _classify_call(rest, line)
            if call is not None:
                return [Token(T_PART, p, line), call]
    call = _classify_call(word, line)
    if call is not None:
        return [call]
    return [Token(T_WORD, word, line)]


def tokenize_line(text: str, line: int) -> list[Token]:
    tokens: list[Token] = []
    i, n = 0, len(text)
    buf = ""
    start = 0
    quoted = False

    def flush() -> None:
        nonlocal buf, quoted
        if buf:
            tokens.extend(_classify(buf, Pos(line, start + 1), quoted))
            buf = ""
        quoted = False

    while i < n:
        c = text[i]
        here = Pos(line, i + 1)
        if not buf and c not in SPACES:
            start = i
        if c in SPACES:
            flush()
        elif c in COMMENT_STARTS and not buf:
            break
        elif c == "「":
            flush()
            j = find_string_close(text, i)
            if j < 0:
                raise SuruError("文字列の「に対応する」がありません", here)
            tokens.append(Token(T_STR, text[i + 1 : j], here))
            i = j
        elif c == NAME_OPEN:
            j = _find_name_close(text, i, here)
            buf += text[i + 1 : j]
            quoted = True
            i = j
        elif c in OPEN_PARENS:
            flush()
            tokens.append(Token(T_LP, "(", here))
        elif c in CLOSE_PARENS:
            flush()
            tokens.append(Token(T_RP, ")", here))
        elif c in RESERVED_MARKS:
            raise SuruError(f"{RESERVED_MARKS[c]}は将来の書き方のために予約されています(文字列の中では使えます)", here)
        elif c in (QUASI_OPEN, QUASI_CLOSE):
            raise SuruError("「【】」は「以下は【道】です」のような準クォートの頭にだけ書けます(文字列の中では使えます)", here)
        else:
            buf += c
        i += 1
    flush()
    return drop_desu(join_ika(tokens))


def join_module_names(tokens: list[Token], modules: set) -> list[Token]:
    """「数学内の円周率」「数学内の二乗する」: 読み込んだファイルの名前に「内の」が続けば、
    その後の名前と合わせて1つの名前にする(「数学」を読み込んでいなければ、ふつうの「数学内」)"""
    out: list[Token] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        name = tokens[i + 2] if i + 2 < len(tokens) else None
        if (t.kind == T_WORD and t.value.endswith(MODULE_MARK) and t.value[: -len(MODULE_MARK)] in modules
                and nxt is not None and nxt.kind == T_KW and nxt.value == KW_NO):
            if name is None or name.kind not in (T_WORD, T_CALL):
                raise SuruError(f"「{t.value}の」の後には、読み込んだファイルの中の名前を書いてください", t.line)
            out.append(Token(name.kind, t.value + "の" + name.value, t.line, name.form, name.quoted, name.negated))
            i += 3
            continue
        if (t.kind == T_WORD and t.value.endswith(MODULE_SEP) and t.value[: -len(MODULE_SEP)] in modules
                and nxt is not None and nxt.kind in (T_WORD, T_CALL)):
            # 空白の書き方の「数学内の 円周率」
            out.append(Token(nxt.kind, t.value + nxt.value, t.line, nxt.form, nxt.quoted, nxt.negated))
            i += 2
            continue
        out.append(t)
        i += 1
    return out


def join_ika(tokens: list[Token]) -> list[Token]:
    """「以下の手順」「以下 の 手順」「以下の入出力手順」を1つの言葉にする。
    「以下は外部の入出力動作」「以下 は 外部 の 入出力動作」「以下は外部の関数」も(「以下の外部の…」も)"""
    out: list[Token] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        # 「以下は「二倍」の試験です」「以下 は 「二倍」 の 試験 です」(#193)
        if (t.kind == T_WORD and not t.quoted and t.value == "以下は" and i + 2 < len(tokens)
                and tokens[i + 1].kind == T_STR and tokens[i + 2].kind == T_WORD and not tokens[i + 2].quoted
                and tokens[i + 2].value in ("の試験", "の試験です")):
            out.append(Token(T_KW, test_head(tokens[i + 1].value), t.line))
            i += 3
            continue
        if (t.kind == T_WORD and not t.quoted and t.value == "以下" and i + 4 < len(tokens) and is_kw(tokens[i + 1], KW_WA)
                and tokens[i + 2].kind == T_STR and (is_kw(tokens[i + 3], KW_NO) or is_part(tokens[i + 3], KW_NO))
                and tokens[i + 4].kind == T_WORD and not tokens[i + 4].quoted and tokens[i + 4].value == "試験"):
            out.append(Token(T_KW, test_head(tokens[i + 2].value), t.line))
            i += 5
            continue
        if t.kind == T_WORD and not t.quoted and (t.value in IKA_WORDS or t.value in EXT_BLOCK_WORDS or t.value == KW_IKA_EXPORT):
            out.append(Token(T_KW, t.value, t.line))
            i += 1
            continue
        # 「以下 は 外部 に 出す 関数」「以下 は 外部に出す関数」(#208)
        if (t.kind == T_WORD and not t.quoted and t.value == "以下" and i + 2 < len(tokens) and is_kw(tokens[i + 1], KW_WA)
                and _plain_word(tokens[i + 2], "外部に出す関数")):
            out.append(Token(T_KW, KW_IKA_EXPORT, t.line))
            i += 3
            continue
        if (t.kind == T_WORD and not t.quoted and t.value == "以下" and i + 5 < len(tokens) and is_kw(tokens[i + 1], KW_WA)
                and _plain_word(tokens[i + 2], "外部") and tokens[i + 3].kind == T_PART and tokens[i + 3].value == "に"
                and _plain_word(tokens[i + 4], "出す") and _plain_word(tokens[i + 5], "関数")):
            out.append(Token(T_KW, KW_IKA_EXPORT, t.line))
            i += 6
            continue
        if (t.kind == T_WORD and not t.quoted and t.value == "以下" and i + 4 < len(tokens)
                and (is_kw(tokens[i + 1], KW_NO) or is_kw(tokens[i + 1], KW_WA))
                and tokens[i + 2].kind == T_WORD and not tokens[i + 2].quoted and tokens[i + 2].value == "外部"
                and is_kw(tokens[i + 3], KW_NO) and tokens[i + 4].kind == T_WORD and not tokens[i + 4].quoted
                and f"以下{tokens[i + 1].value}外部の{tokens[i + 4].value}" in EXT_BLOCK_WORDS):
            out.append(Token(T_KW, f"以下{tokens[i + 1].value}外部の{tokens[i + 4].value}", t.line))
            i += 5
            continue
        if (t.kind == T_WORD and not t.quoted and t.value == "以下" and i + 2 < len(tokens) and is_kw(tokens[i + 1], KW_NO)
                and tokens[i + 2].kind == T_WORD and not tokens[i + 2].quoted
                and "以下の" + tokens[i + 2].value in IKA_WORDS):
            out.append(Token(T_KW, "以下の" + tokens[i + 2].value, t.line))
            i += 3
            continue
        out.append(t)
        i += 1
    return out


def _plain_word(t: Token, s: str) -> bool:
    return t.kind == T_WORD and not t.quoted and t.value == s


def drop_desu(tokens: list[Token]) -> list[Token]:
    """文末の飾りの「です」を取り除く。「。」「、」「）」「そうでなければ」の前か、行の終わりにだけ書ける"""
    out = []
    for i, t in enumerate(tokens):
        if t.kind == T_KW and t.value == DESU:
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            if nxt is None or nxt.kind in (T_PERIOD, T_SEP, T_RP) or is_kw(nxt, KW_ELSE):
                continue
            raise SuruError("「です」は文の終わり(「。」の前)にだけ書けます", t.line)
        out.append(t)
    return out


def find_string_close(text: str, i: int) -> int:
    """text[i] の「に対応する」の位置(なければ -1)。文字列の中の「」は入れ子として数える
    (「失敗: 「abc」は数にできません」は1つの文字列)"""
    depth = 0
    for j in range(i, len(text)):
        c = text[j]
        if c == "「":
            depth += 1
        elif c == "」":
            depth -= 1
            if depth == 0:
                return j
    return -1


def _find_name_close(text: str, i: int, line: int) -> int:
    j = text.find(NAME_CLOSE, i + 1)
    if j < 0:
        raise SuruError(f"名前の{NAME_OPEN}に対応する{NAME_CLOSE}がありません", line)
    if j == i + 1:
        raise SuruError(f"{NAME_OPEN}{NAME_CLOSE}の中に名前がありません", line)
    return j


# --- 句読点の書き方(空白なしで詰めて書く) ------------------------------------
#
# 「。」か「、」を含む行は、文字の種類の境目で単語を切る:
#   ・漢字・カタカナ・英字の並び → 名前(数字は英字の後ならば名前の続き)
#   ・数字 → 数、記号 → 演算子
#   ・ひらがなの並び → 助詞・キーワード・「する/して/すること」に分ける
# 文は「。」まで続く(改行をまたいでもよい)。

OPERATOR_CHARS = {c for op in OPERATORS for c in unicodedata.normalize("NFKC", op)} | set(OPERATORS)
# 漢字とひらがなが混ざった決まった言葉(名前の切り出しより先に照合する)
# 「外部に出す関数」は句読点の書き方の「以下は外部に出す関数です。」(#208)
MIXED_WORDS = ("受け取って", "返すこと", KW_HENSU_POLITE, KW_HENSU, "長さ", "残り", KW_IMPORT_POLITE, KW_IMPORT, KW_IMPORT_TE, KW_USE_POLITE, KW_USE,
               "外部に出す関数")
# ひらがなを含む組み込み関数の名前(「する」の前の部分)。名前として切り出す
# 「符号付き64」「符号なし8」は C構造体のフィールドの型(#241)。長いものから照合する
MIXED_NAMES = ("畳み込み",) + tuple(f"{s}{b}" for s in ("符号付き", "符号なし") for b in (64, 32, 16, 8))
# ひらがなの並びを分けるときの辞書。長いものから順に照合する
HIRAGANA_WORDS = sorted(
    set(PARTICLES)
    | {KW_TO, KW_TOWA, KW_NO, KW_GA, KW_IF, KW_THEN, KW_ELSE, KW_PROVISO, KW_KA, KW_WA, KW_TOIU, KW_SOREKARA, KW_KATSU, KW_MATAHA, KW_DAKE}
    | {"それぞれ", KOTO, SURU, SHITEKARA, SHITE, SHITA, DEARUKOTO, DEARU, DENAI, DESU}
    | set(POLITE_FORMS),
    key=len,
    reverse=True,
)
CALL_FORMS = (KOTO, SURU, SHITEKARA, SHITE, SHITA, DEARUKOTO, DEARU, DENAI, *POLITE_FORMS)


def _nfkc(c: str) -> str:
    n = unicodedata.normalize("NFKC", c)
    return n if len(n) == 1 else c


def _char_class(c: str) -> str:
    if is_hiragana(c):
        return "HIRA"
    n = _nfkc(c)
    if n.isascii() and n.isdigit():
        return "DIGIT"
    if c in OPERATOR_CHARS or n in OPERATOR_CHARS:
        return "OP"
    if n.isalpha() or n == "_":
        return "NAME"
    return "OTHER"


def _mixed_word_at(text: str, i: int) -> str | None:
    for w in MIXED_WORDS + MIXED_NAMES:
        if text.startswith(w, i):
            return w
    return None


def _split_operators(text: str, line: int) -> list[Token]:
    norm = unicodedata.normalize("NFKC", text)
    out = []
    i = 0
    while i < len(norm):
        for size in (2, 1):
            op = norm[i : i + size]
            if len(op) == size and op in OPERATORS:
                out.append(Token(T_OP, OPERATORS[op], line))
                i += size
                break
        else:
            raise SuruError(f"演算子「{norm[i:]}」が分かりません", line)
    return out


def _decompose(text: str) -> list[str] | None:
    """ひらがなの並びを辞書の言葉に分ける。長い言葉から試し、読めなければ短い言葉でやり直す"""
    if not text:
        return []
    for w in HIRAGANA_WORDS:
        if text.startswith(w):
            rest = _decompose(text[len(w):])
            if rest is not None:
                return [w] + rest
    return None


def _split_hiragana(text: str, line: int, after_name: bool, after_value: bool) -> list[str]:
    words = _decompose(text)
    if words is not None:
        return words
    # 読めないひらがなを、前の助詞と後ろの「とは」「する」などから切り出してエラーにする
    start = 0
    if after_value:
        lead = next((w for w in HIRAGANA_WORDS if text.startswith(w) and w not in CALL_FORMS), "")
        start = len(lead)
    # 名前の後に直接来にくい「か」「は」「という」から始まる切り方は避ける(「するめいか」を1語に)
    ends = [e for e in range(start + 1, len(text) + 1) if _decompose(text[e:]) is not None]
    end = next((e for e in ends if not text[e:].startswith((KW_KA, KW_WA, KW_TOIU))), ends[0])
    unknown, rest = text[start:end], text[end:]
    if after_name and start == 0:
        raise SuruError(
            f"名前にひらがな「{unknown}」が混ざっています。ひらがなを含む名前は "
            f"{NAME_OPEN}割った数に{NAME_CLOSE}する のように{NAME_OPEN}{NAME_CLOSE}で囲んでください",
            line,
        )
    if rest.startswith(CALL_FORMS):
        raise hiragana_function_error(unknown, line)
    raise hiragana_name_error(unknown, line)


def _hiragana_word_token(w: str, line: int) -> Token:
    if w in PARTICLES:
        return Token(T_PART, w, line)
    if w in KEYWORDS:
        return Token(T_KW, w, line)
    if w == "それぞれ":
        return Token(T_WORD, w, line)
    raise SuruError(f"「{w}」の前に関数名(漢字かカタカナ)が必要です", line)


def segment_run(pieces: list[tuple[str, bool, int]], line: int) -> list[Token]:
    """空白で区切られた1つの並び(『』で囲んだ部分を含む)を単語に分ける"""
    # 1. 文字の種類で切る
    parts: list[tuple[str, str]] = []  # (種類, 文字列)
    cols: list[int] = []  # 各部分が何文字目から始まるか
    for text, quoted, col in pieces:
        if quoted:
            parts.append(("QNAME", text))
            cols.append(col)
            continue
        i = 0
        while i < len(text):
            mixed = _mixed_word_at(text, i)
            cols.append(col + i)
            if mixed:
                parts.append(("NAME" if mixed in MIXED_NAMES else "MIXED", mixed))
                i += len(mixed)
                continue
            cls = _char_class(text[i])
            if cls == "OTHER":
                raise SuruError(f"「{text[i]}」は使えない文字です", Pos(line, col + i))
            j = i + 1
            if cls == "NAME":
                while j < len(text) and not _mixed_word_at(text, j):
                    k = _char_class(text[j])
                    # 数字は英字の後ならば名前の続き(x1 など)
                    if k == "NAME" or (k == "DIGIT" and _nfkc(text[j - 1]).isascii()):
                        j += 1
                    else:
                        break
            elif cls == "DIGIT":
                while j < len(text) and (
                    _char_class(text[j]) == "DIGIT"
                    or (_nfkc(text[j]) == "." and j + 1 < len(text) and _char_class(text[j + 1]) == "DIGIT")
                ):
                    j += 1
            else:
                while j < len(text) and _char_class(text[j]) == cls and not _mixed_word_at(text, j):
                    j += 1
            parts.append((cls, text[i:j]))
            i = j

    # 2. 単語にする。ひらがなの「する/して/すること」は直前の名前とつなげて関数名にする
    tokens: list[Token] = []
    for idx, (cls, text) in enumerate(parts):
        here = Pos(line, cols[idx])
        if cls in ("NAME", "QNAME"):
            if cls == "NAME" and text in ("真", "偽"):
                tokens.append(Token(T_NUM, text == "真", here))
            elif cls == "NAME" and text == KW_EMPTY:
                tokens.append(Token(T_NUM, (), here))
            elif cls == "NAME" and text in KANJI_KEYWORDS:
                tokens.append(Token(T_KW, text, here))
            else:
                tokens.append(Token(T_WORD, text, here, quoted=cls == "QNAME"))
        elif cls == "MIXED":
            kind = T_KW if text in KEYWORDS else T_WORD
            tokens.append(Token(kind, text, here))
        elif cls == "DIGIT":
            norm = unicodedata.normalize("NFKC", text)
            tokens.append(Token(T_NUM, float(norm) if "." in norm else int(norm), here))
        elif cls == "OP":
            tokens.extend(_split_operators(text, here))
        else:  # HIRA
            words = _split_hiragana(text, here, idx > 0 and parts[idx - 1][0] in ("NAME", "QNAME"), idx > 0)
            k = next((n for n, w in enumerate(words) if w in CALL_FORMS), None)
            if k is not None:
                # 「三倍にする」「絶対値にする」: 「する」の前のひらがなは関数名の一部
                stem = "".join(words[:k])
                prev = parts[idx - 1] if idx > 0 else None
                if prev is None or prev[0] not in ("NAME", "QNAME"):
                    if stem:
                        raise hiragana_function_error(stem, here)
                    raise SuruError(f"「{words[k]}」の前に関数名(漢字かカタカナ)が必要です", here)
                name_tok = tokens.pop()
                if is_all_hiragana(name_tok.value + stem):
                    raise hiragana_function_error(name_tok.value + stem, here)
                tokens.append(call_token(name_tok.value + stem, words[k], name_tok.line))
                words = words[k + 1 :]
            for w in words:
                if w in CALL_FORMS:
                    raise SuruError(f"「{w}」の前に関数名(漢字かカタカナ)が必要です", here)
                tokens.append(_hiragana_word_token(w, here))
    return tokens


def tokenize_punct_line(text: str, line: int) -> list[Token]:
    """句読点の書き方の1行を字句解析する。「。」は PERIOD トークンになる"""
    tokens: list[Token] = []
    run: list[tuple[str, bool, int]] = []
    buf = ""
    start = 0
    i, n = 0, len(text)

    def flush() -> None:
        nonlocal buf
        if buf:
            run.append((buf, False, start + 1))
            buf = ""
        if run:
            tokens.extend(segment_run(run, here))
            run.clear()

    while i < n:
        c = text[i]
        here = Pos(line, i + 1)
        if not buf and c not in SPACES and c != NAME_OPEN:
            start = i
        if c in SPACES:
            flush()
        elif c == COMMA:
            flush()
            tokens.append(Token(T_SEP, COMMA, here))
        elif c in COMMENT_STARTS and not buf and not run:
            break
        elif c == "「":
            flush()
            j = find_string_close(text, i)
            if j < 0:
                raise SuruError("文字列の「に対応する」がありません", here)
            tokens.append(Token(T_STR, text[i + 1 : j], here))
            i = j
        elif c == NAME_OPEN:
            j = _find_name_close(text, i, here)
            if buf:
                run.append((buf, False, start + 1))
                buf = ""
            run.append((text[i + 1 : j], True, i + 1))
            i = j
        elif c in OPEN_PARENS:
            flush()
            tokens.append(Token(T_LP, "(", here))
        elif c in CLOSE_PARENS:
            flush()
            tokens.append(Token(T_RP, ")", here))
        elif c == PERIOD:
            flush()
            tokens.append(Token(T_PERIOD, PERIOD, here))
        elif c in RESERVED_MARKS:
            raise SuruError(f"{RESERVED_MARKS[c]}は将来の書き方のために予約されています(文字列の中では使えます)", here)
        elif c in (QUASI_OPEN, QUASI_CLOSE):
            raise SuruError("「【】」は「以下は【道】です」のような準クォートの頭にだけ書けます(文字列の中では使えます)", here)
        else:
            buf += c
        i += 1
    flush()
    return join_ika(tokens)


def is_punct_line(text: str) -> bool:
    """文字列・名前・コメントの外に「。」か「、」があるか"""
    i, n = 0, len(text)
    at_token_start = True
    while i < n:
        c = text[i]
        if c in ("「", NAME_OPEN):
            j = find_string_close(text, i) if c == "「" else text.find(NAME_CLOSE, i + 1)
            if j < 0:
                return False
            i = j
        elif c in COMMENT_STARTS and at_token_start:
            return False
        elif c in (PERIOD, COMMA):
            return True
        at_token_start = c in SPACES or c in OPEN_PARENS or c in CLOSE_PARENS
        i += 1
    return False


@dataclass
class Line:
    indent: int
    tokens: list[Token]
    number: int
    closed: bool = False  # 「。」で終わった文(後ろの深い行を続きとみなさない)
    # 準クォート「以下は【道】です … 以上です」の中身(字下げを除いた文字列)。tokens の最後が QUASI の字句
    quasi: str | None = None
    quasi_end: int = 0  # 準クォートの「以上」の行の番号
    # 導出「会員 は 【JSON】 と 【表】 を 導出する」の【】の名前(tokens は DERIVE の字句1つで、値は型の名前)
    derive: list[str] | None = None


# --- 準クォート(#192): 「以下は【道】です」+ 中身 + 「以上です」。中身はライブラリの「道展開する」で する に展開する ---
QUASI_OPEN, QUASI_CLOSE = "【", "】"
_QUASI_TOP = re.compile(r"^以下[ \t　]*は[ \t　]*【([^【】 \t　]+)】[ \t　]*(?:です)?[ \t　]*。?[ \t　]*(?:#.*)?$")
_QUASI_EXPR = re.compile(r"^(.*?[^ \t　])[ \t　]*とは[ \t　]*以下[ \t　]*の[ \t　]*【([^【】 \t　]+)】[ \t　]*(?:です)?[ \t　]*。?[ \t　]*(?:#.*)?$")
_QUASI_END = re.compile(r"^以上[ \t　]*(?:です)?[ \t　]*。?[ \t　]*(?:#.*)?$")
QUASI_UNCLOSED = "を閉じる「以上です」がありません"  # 対話モードは、このエラーなら続きの行を待つ
QUASI_SUFFIX = "展開する"  # 【道】の展開の関数は「道展開する」
QUASI_MAX_DEPTH = 20  # 展開したコードの中の準クォートを展開する深さの上限
# 導出(#192): 「会員 は 【JSON】 と 【表】 を 導出する」。【JSON】の導出の関数は「JSON導出する」
DERIVE_SUFFIX = "導出する"
DERIVE_LIB = "導出"  # 導出の関数が受け取る型の記述(型記述・形記述・欄記述・型式)を定義した lib のファイル
_DERIVE = re.compile(r"^([^ \t　【】「」『』()（）#]+)[ \t　]*は[ \t　]*(【[^【】 \t　]+】(?:[ \t　]*と[ \t　]*【[^【】 \t　]+】)*)"
                     r"[ \t　]*を[ \t　]*導出(?:する|します)[ \t　]*。?[ \t　]*(?:#.*)?$")


def _indent_of(raw: str) -> tuple[int, int]:
    """行の字下げの幅と、字下げの文字数"""
    width = 0
    for i, c in enumerate(raw):
        if c not in INDENT_WIDTH:
            return width, i
        width += INDENT_WIDTH[c]
    return width, len(raw)


def _quasi_header(raw: str) -> tuple[str, str | None] | None:
    """準クォートの頭の行なら (名前, 式の形の「x とは」の部分 か None)"""
    text = raw.strip()
    if QUASI_OPEN not in text:
        return None
    m = _QUASI_TOP.match(text)
    if m:
        return m.group(1), None
    m = _QUASI_EXPR.match(text)
    # 「x とは」の前に注釈の字があれば、注釈の中に書いたもの(準クォートではない)
    if m and "「" not in m.group(1) and not any(c in m.group(1) for c in COMMENT_STARTS):
        return m.group(2), m.group(1)
    return None


def _quasi_block(raws: list[str], k: int, indent: int, name: str) -> tuple[str, int]:
    """頭の行 k の後ろの中身(字下げを除いて改行でつないだもの)と、「以上」の行の位置"""
    body: list[str] = []
    j = k + 1
    while j < len(raws):
        raw = raws[j]
        if raw.strip():
            width, _ = _indent_of(raw)
            if width <= indent:
                if _QUASI_END.match(raw.strip()) and width == indent:
                    break
                raise SuruError(f"「以下は【{name}】です」の中身は頭より深く字下げして、頭と同じ字下げの「以上です」で閉じてください",
                                Pos(j + 1))
        body.append(raw)
        j += 1
    else:
        raise SuruError(f"「以下は【{name}】です」{QUASI_UNCLOSED}", Pos(k + 1))
    while body and not body[-1].strip():
        body.pop()
    while body and not body[0].strip():
        body.pop(0)
    if not body:
        raise SuruError(f"「以下は【{name}】です」と「以上です」の間に中身がありません", Pos(k + 1))
    least = min(_indent_of(b)[0] for b in body if b.strip())
    out = []
    for b in body:
        width, n = 0, 0
        while n < len(b) and b[n] in INDENT_WIDTH and width + INDENT_WIDTH[b[n]] <= least:
            width += INDENT_WIDTH[b[n]]
            n += 1
        out.append(b[n:].rstrip())
    return "\n".join(out), j


def _depth_zero_periods(tokens: list[Token]) -> list[int]:
    depth = 0
    out = []
    for i, t in enumerate(tokens):
        if t.kind == T_LP:
            depth += 1
        elif t.kind == T_RP:
            depth -= 1
        elif t.kind == T_PERIOD and depth <= 0:
            out.append(i)
    return out


def split_sentences(tokens: list[Token]) -> list[list[Token]]:
    """括弧の外の「。」で文に分ける(最後の「。」の後ろは捨てる)"""
    out, start = [], 0
    for i in _depth_zero_periods(tokens):
        if i > start:
            out.append(tokens[start:i])
        start = i + 1
    return out


def strip_seps(tokens: list[Token]) -> list[Token]:
    """前後の区切り(「、」)を取り除く"""
    i, j = 0, len(tokens)
    while i < j and tokens[i].kind == T_SEP:
        i += 1
    while j > i and tokens[j - 1].kind == T_SEP:
        j -= 1
    return tokens[i:j]


def nosep(tokens: list[Token]) -> list[Token]:
    return [t for t in tokens if t.kind != T_SEP]


def _opens_punct(raws: list[str], k: int) -> bool:
    """「手順（」のように開き括弧で終わる行は、次の行が句読点の書き方ならそれに合わせる"""
    text = raws[k].split("#")[0].rstrip()
    if not text or text[-1] not in OPEN_PARENS:
        return False
    nxt = next((r for r in raws[k + 1 :] if r.strip()), None)
    return nxt is not None and is_punct_line(nxt)


def split_lines(source: str, at: int | None = None) -> list[Line]:
    """行に分ける。at を渡すと、すべての行の番号をそれにする(準クォートを展開したコードは、頭の行を指す)"""
    lines = []
    raws = source.splitlines()
    k = 0
    if at is not None:
        lines = split_lines(source)
        for ln in lines:  # 展開したコードの位置は、準クォートの頭の行(何文字目かは示さない)
            ln.number = Pos(at)
            for t in ln.tokens:
                t.line = Pos(at)
            ln.quasi_end = 0
        return lines
    while k < len(raws):
        raw, number = raws[k], k + 1
        indent = 0
        for c in raw:
            if c in INDENT_WIDTH:
                indent += INDENT_WIDTH[c]
            else:
                break
        derive = _DERIVE.match(raw.strip())
        if derive is not None:
            names = re.findall(r"【([^【】]+)】", derive.group(2))
            lines.append(Line(indent, [Token(T_DERIVE, derive.group(1), number)], Pos(number), derive=names))
            k += 1
            continue
        head = _quasi_header(raw)
        if head is not None:
            name, before = head
            body, k = _quasi_block(raws, k, indent, name)
            toks = tokenize_line(before, number) if before is not None else []
            if before is not None:
                toks.append(Token(T_KW, KW_TOWA, number))  # 「x とは」の「とは」(before は「とは」の前)
            toks.append(Token(T_QUASI, name, number))
            lines.append(Line(indent, toks, Pos(number), quasi=body, quasi_end=k + 1))
            k += 1
            continue
        if not is_punct_line(raw) and not _opens_punct(raws, k):
            tokens = tokenize_line(raw, number)
            if tokens:
                lines.append(Line(indent, tokens, Pos(number)))
            k += 1
            continue
        # 句読点の書き方: 「。」で文が終わるまで次の行も読む
        tokens = tokenize_punct_line(raw, number)
        while True:
            ends = _depth_zero_periods(tokens)
            if not tokens or (ends and ends[-1] == len(tokens) - 1):
                break
            k += 1
            if k >= len(raws):
                first = tokens[(ends[-1] + 1) if ends else 0]
                raise SuruError("文の終わりに「。」が必要です(句読点の書き方では文を「。」で終えます)", first.line)
            tokens += tokenize_punct_line(raws[k], k + 1)
        for sentence in split_sentences(drop_desu(tokens)):
            sentence = strip_seps(sentence)
            if sentence:
                lines.append(Line(indent, sentence, sentence[0].line, closed=True))
        k += 1
    return lines


# ---------------------------------------------------------------------------
# 構文解析
# ---------------------------------------------------------------------------


def is_kw(tok: Token | None, value: str) -> bool:
    return tok is not None and tok.kind == T_KW and tok.value == value


def is_part(tok: Token | None, value: str | None = None) -> bool:
    return tok is not None and tok.kind == T_PART and (value is None or tok.value == value)
