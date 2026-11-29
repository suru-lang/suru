"""docs/AIの手引き.md のコード例のテスト。```suru の例は型の検査が通り、```suru-誤り の例はエラーになるか"""

import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import suru  # noqa: E402
from suru_check import check  # noqa: E402

GUIDE = ROOT / "docs" / "AIの手引き.md"


def blocks(lang: str) -> list[str]:
    text = GUIDE.read_text(encoding="utf-8")
    return re.findall(rf"^```{re.escape(lang)}\n(.*?)^```$", text, re.M | re.S)


GOOD = blocks("suru")
BAD = blocks("suru-誤り")


def test_例がある():
    assert len(GOOD) >= 5 and len(BAD) >= 3


@pytest.mark.parametrize("source", GOOD, ids=[f"例{k + 1}" for k in range(len(GOOD))])
def test_例は型の検査が通る(source, tmp_path):
    check(source, str(tmp_path), str(tmp_path / "例.suru"))


@pytest.mark.parametrize("source", BAD, ids=[f"誤り{k + 1}" for k in range(len(BAD))])
def test_誤りの例はエラーになる(source, tmp_path):
    with pytest.raises(Exception) as e:
        check(source, str(tmp_path), str(tmp_path / "誤り.suru"))
    assert type(e.value).__name__ == "SuruError"
    assert isinstance(e.value, Exception) and suru  # suru を読み込んでおく(suru_check と同じモジュール)


def test_suru_の手引きは_docs_と同じ():
    """suru --手引き で、入れた する からも手引きを読める(#262)"""
    r = subprocess.run([sys.executable, str(ROOT / "suru.py"), "--手引き"], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode()
    assert r.stdout.decode("utf-8").replace("\r\n", "\n") == GUIDE.read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("go"), reason="go がない")
def test_suruc_の手引きは埋め込んだ_docs_と同じ():
    r = subprocess.run(["go", "run", "./cmd/suruc", "--手引き"], cwd=ROOT, capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr.decode()
    assert r.stdout.decode("utf-8") == GUIDE.read_text(encoding="utf-8")


def test_wheel_と_Homebrew_に手引きを入れる():
    """pip で入れたときは suru_data/docs/、Homebrew では libexec/docs/ に置く(suru.py の隣か suru_data/ の中を探す)"""
    toml = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"docs/AIの手引き.md" = "suru_data/docs/AIの手引き.md"' in toml
    formula = (ROOT / "packaging" / "homebrew" / "make_formula.py").read_text(encoding="utf-8")
    assert '(libexec/"docs").install "docs/AIの手引き.md"' in formula
