"""試験で共通に使うフィクスチャと、CI の実行機への分け方(#298)。フィクスチャでない補助は helpers.py にあります"""

import json
import os
import pathlib
import sys

import pytest

from helpers import go_suruc

HERE = pathlib.Path(__file__).resolve().parent

# 試験は分野ごとのフォルダーにある(#298)。ほかのフォルダーの試験のファイルから読み込む試験があるので
# (test_go_compiler の compare など)、どのフォルダーの試験だけを流しても読み込めるようにする
for _d in sorted(HERE.iterdir()):
    if _d.is_dir() and any(_d.glob("test_*.py")) and str(_d) not in sys.path:
        sys.path.append(str(_d))


@pytest.fixture(scope="session")
def suruc() -> pathlib.Path:
    """Go 版の suruc(1回だけ作る)。go がなければ、その試験を飛ばす"""
    exe = go_suruc()
    if exe is None:
        pytest.skip("go がありません")
    return exe


def shard_of_files(files: list[str], weights: dict[str, float], count: int) -> dict[str, int]:
    """ファイルを count 個の組に分ける。時間の長いファイルから順に、いちばん空いている組に入れる(同じ入力なら同じ分け方)"""
    load = [0.0] * count
    out: dict[str, int] = {}
    for f in sorted(files, key=lambda f: (-weights.get(f, 1.0), f)):
        k = min(range(count), key=lambda i: (load[i], i))
        out[f] = k
        load[k] += weights.get(f, 1.0)
    return out


def pytest_collection_modifyitems(config, items):
    """SURU_TEST_SHARD=「番号/数」(例: 2/3)なら、その組のファイルの試験だけを流す。
    CI で pytest を何台かの実行機に分けるため。時間は shard_weights.json(update_shard_weights.py で作る)"""
    spec = os.environ.get("SURU_TEST_SHARD")
    if not spec:
        return
    index, count = (int(x) for x in spec.split("/"))
    weights = json.loads((HERE / "shard_weights.json").read_text(encoding="utf-8"))
    files = sorted({pathlib.Path(str(item.fspath)).name for item in items})
    shard = shard_of_files(files, weights, count)
    keep, drop = [], []
    for item in items:
        (keep if shard[pathlib.Path(str(item.fspath)).name] == index - 1 else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep
