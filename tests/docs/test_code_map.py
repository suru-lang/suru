"""docs/処理系の地図.md に書いたファイルとフォルダーが、本当にあるか(#298)"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
MAP = ROOT / "docs" / "処理系の地図.md"


def mentioned_paths() -> list[str]:
    """`…` で書いたもののうち、ファイルやフォルダーの名前に見えるもの"""
    out = []
    for name in re.findall(r"`([^`\s]+)`", MAP.read_text(encoding="utf-8")):
        if re.search(r"\.(py|go|c|json|md|toml|conf)$|/$", name) or name.startswith(("cmd/", ".git-blame")):
            out.append(name)
    return out


def where(name: str) -> list[pathlib.Path]:
    """道として、または suru_lang/・compiler/・tests/ の中の名前として探す"""
    cands = [ROOT / name]
    for d in ("suru_lang", "suru_lang/builtins", "compiler", "tests", "docs"):
        cands.append(ROOT / d / name)
    return [p for p in cands if p.exists()]


def test_書いたファイルがある():
    names = mentioned_paths()
    assert len(names) > 50
    missing = [n for n in names if not where(n)]
    assert missing == []


def test_suru_lang_のモジュールを全部書いた():
    text = MAP.read_text(encoding="utf-8")
    mods = [p.name for p in (ROOT / "suru_lang").glob("*.py") if p.name != "__init__.py"]
    assert [m for m in mods if f"`{m}`" not in text] == []


def test_compiler_のファイルを全部書いた():
    text = MAP.read_text(encoding="utf-8")
    files = [p.name for p in (ROOT / "compiler").glob("*.go") if not p.name.endswith("_test.go")]
    assert [f for f in files if f"`{f}`" not in text] == []
