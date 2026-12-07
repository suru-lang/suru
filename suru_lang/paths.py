# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""lib/ と runtime/ の場所、ソースの拡張子、標準ライブラリと基本のファイルの名前"""
from __future__ import annotations

import os


SOURCE_SUFFIX = ".suru"


# ---------------------------------------------------------------------------
# 標準ライブラリ(「「標準」 を 読み込む」で「標準内の…」として使う)
# ---------------------------------------------------------------------------

STD_NAME = "標準"


def data_path(*parts: str) -> str:
    """lib/ や runtime/ の場所。リポジトリでは suru.py の隣、pip で入れたときは隣の suru_data/ の中"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # suru_lang/ の1つ上
    for base in (here, os.path.join(here, "suru_data")):
        if os.path.exists(os.path.join(base, parts[0])):
            return os.path.join(base, *parts)
    return os.path.join(here, *parts)


LIB_DIR = data_path("lib")  # 見つからないファイルはここから探す
STD_PATH = os.path.join(LIB_DIR, STD_NAME + SOURCE_SUFFIX)
NET_NAME = "通信"
NET_PATH = os.path.join(LIB_DIR, NET_NAME + SOURCE_SUFFIX)
THREAD_NAME = "スレッド"
THREAD_PATH = os.path.join(LIB_DIR, THREAD_NAME + SOURCE_SUFFIX)
# 基本(成否・有無)は、その名前を書いたファイルが自動で「読み込んで 使う」
PRELUDE_NAME = "基本"
PRELUDE_PATH = os.path.join(LIB_DIR, PRELUDE_NAME + SOURCE_SUFFIX)
PRELUDE_NONE = "無"
PRELUDE_TRY = "試行する"
PRELUDE_TYPES = ("成否", "有無")
PRELUDE_WORDS = frozenset(("成否", "有無", "成功", "失敗", "有"))
PRELUDE_CALLS = frozenset(("成否にする", "有無にする", "中断する", "失敗説明する", "失敗詳細にする", "数値確認する", "入力確認する", "試算する"))  # 取出する は性質の関数なので入れない
