"""試験で共通に使うフィクスチャ(#298)。フィクスチャでない補助は helpers.py にあります"""

import pathlib

import pytest

from helpers import go_suruc


@pytest.fixture(scope="session")
def suruc() -> pathlib.Path:
    """Go 版の suruc(1回だけ作る)。go がなければ、その試験を飛ばす"""
    exe = go_suruc()
    if exe is None:
        pytest.skip("go がありません")
    return exe
