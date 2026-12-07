"""試験を CI の実行機に分けるための、ファイルごとの時間(shard_weights.json)を作り直す(#298)

    python3 -m pytest -n auto --durations=0 tests/ > 出力.txt
    python3 tests/update_shard_weights.py 出力.txt

ファイルを足したり、遅い試験が増えたりしたら作り直します。表にないファイルは 1 秒として分けます。
"""

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
LINE = re.compile(r"^([0-9.]+)s (?:call|setup|teardown)\s+(tests/[^:\s]+\.py)")


def main(log: str) -> None:
    weights: dict[str, float] = {}
    for line in pathlib.Path(log).read_text(encoding="utf-8").splitlines():
        m = LINE.match(line)
        if m:
            name = pathlib.Path(m.group(2)).name
            weights[name] = weights.get(name, 0.0) + float(m.group(1))
    out = {k: round(v, 1) for k, v in sorted(weights.items())}
    (HERE / "shard_weights.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(out)} ファイル、合計 {sum(out.values()):.0f} 秒")


if __name__ == "__main__":
    main(sys.argv[1])
