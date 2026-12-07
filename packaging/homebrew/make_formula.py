#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""Homebrew の formula(suru.rb)を作る。

    python3 packaging/homebrew/make_formula.py [--repo 持ち主/suru] 0.1.0 <ソースの tar.gz の sha256> > suru.rb

ソースは GitHub がタグから作る https://github.com/持ち主/suru/archive/refs/tags/v版.tar.gz。
--repo を省くと、環境変数 GITHUB_REPOSITORY か suru-lang/suru を使う。
formula は Go 版の suruc・suru-ls をソースからビルドし、Python 版の suru も入れる。
"""
import os
import re
import sys

TEMPLATE = '''\
# このファイルは {repo} の packaging/homebrew/make_formula.py が作ったものです
class Suru < Formula
  desc "日本語の関数型プログラミング言語「する」(インタプリタ・型検査・コンパイラ・言語サーバー)"
  homepage "https://github.com/{repo}"
  url "https://github.com/{repo}/archive/refs/tags/v{version}.tar.gz"
  sha256 "{sha256}"
  license all_of: ["GPL-3.0-or-later", "MIT"]
  head "https://github.com/{repo}.git", branch: "main"

  depends_on "go" => :build
  depends_on "python@3.13"

  def install
    ldflags = "-s -w -X main.version=#{{version}}"
    system "go", "build", *std_go_args(output: bin/"suruc", ldflags:), "./cmd/suruc"
    system "go", "build", *std_go_args(output: bin/"suru-ls", ldflags:), "./cmd/suru-ls"
    system "go", "build", *std_go_args(output: bin/"kumu", ldflags:), "./cmd/kumu"

    # Python 版はリポジトリと同じ並び(suru.py の隣に suru_lang/・lib/・runtime/)で libexec に置く
    libexec.install "suru.py", "suru_lang", "suru_check.py", "suru_compile.py", "lib", "runtime"
    (libexec/"docs").install "docs/AIの手引き.md"  # suru --手引き で出す
    python = Formula["python@3.13"].opt_bin/"python3.13"
    (bin/"suru").write <<~SH
      #!/bin/sh
      exec "#{{python}}" "#{{libexec}}/suru.py" "$@"
    SH
    pkgshare.install "examples"
  end

  # clang が見つからないときだけ案内する(入っているのに毎回出ると紛らわしい)。
  # macOS の /usr/bin/clang はコマンドラインツールが無くてもある入口なので、
  # PATH ではなくコマンドラインツールか Xcode が入っているかで見る。
  def caveats
    if OS.mac?
      return if MacOS::CLT.installed? || MacOS::Xcode.installed?

      <<~EOS
        バイナリを作る(suru --翻訳、suruc)には clang が要ります。
        Xcode のコマンドラインツールを入れてください: xcode-select --install
      EOS
    else
      return if which("clang")

      <<~EOS
        バイナリを作る(suru --翻訳、suruc)には clang が要ります。
        ディストリビューションの clang を入れてください(PATH の上で clang という名前で見つかるように)。
      EOS
    end
  end

  test do
    (testpath/"t.suru").write "1 と 2 を 加算する\\n"
    assert_equal "3", shell_output("#{{bin}}/suru t.suru").strip
    assert_match version.to_s, shell_output("#{{bin}}/suruc --version")
    assert_match version.to_s, shell_output("#{{bin}}/suru-ls --version")
    assert_match version.to_s, shell_output("#{{bin}}/kumu --version")
  end
end
'''


def main(argv):
    repo = os.environ.get("GITHUB_REPOSITORY") or "suru-lang/suru"
    if len(argv) >= 3 and argv[1] == "--repo":
        repo = argv[2]
        argv = argv[:1] + argv[3:]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    if len(argv) != 3 or not re.fullmatch(r"\d+\.\d+\.\d+\S*", argv[1]) or not re.fullmatch(r"[0-9a-f]{64}", argv[2]):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    sys.stdout.write(TEMPLATE.format(repo=repo, version=argv[1], sha256=argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
