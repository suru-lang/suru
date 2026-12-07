# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""「する」の静的な型検査の入口。

中身は suru_lang/check.py にあります(#298)。`import suru_check` は suru_lang.check そのものを返すので、
今までどおり suru_check.check などを使えます(内部の名前を見る・変えるのも同じモジュールです)。
"""
import sys

from suru_lang import check as _check

sys.modules[__name__] = _check
