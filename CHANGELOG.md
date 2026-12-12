# Changelog

[日本語](CHANGELOG_jp.md)

Changes to Suru itself (`suru`, `suruc`, `suru-ls`, `kumu` and the bundled `lib/`). Versions before 0.7.0 are listed on [GitHub Releases](https://github.com/suru-lang/suru/releases). The VS Code extension has its own version.

## 0.17.0

### New

1. **Compile inside the browser.** `cmd/suru-wasm` is the Go compiler built as WebAssembly: a page calls `suruCompile(source, name)` and gets LLVM IR (or the errors as JSON), then makes a WASI program with clang running in WebAssembly. The site's compile page uses it (README "Compiling inside the browser", #290).
2. **Audit logs with a key and one file a day.** 「監査」 gets `鍵付監査記録する` and `鍵付監査ファイル検証する`, which chain the lines with HMAC-SHA256 so that rewriting the whole file is found too, and `日別監査記録する` and `日別監査検証する`, which write one file a day that carries the last hash of the day before. The key `「」` is plain SHA-256, so old logs still check (README "Audit logs", #294).

### Changed

1. **The interpreter is split into the `suru_lang` package and is about 30% faster.** `suru.py`, `suru_check.py` and `suru_compile.py` are now thin entry points, and `import suru` works as before. Names that other modules use lost their leading `_` (for example `suru._FFI_LIBS` is now `suru_lang.builtins.ffi.FFI_LIBS`); code that changed those names from outside has to use the new ones. Behaviour is the same; walking the tree by node type made the interpreter about 30% faster (#298, #299–#312).
2. **Homebrew shows the clang hint only when clang is missing** (#289).

### Fixed

1. **Steps in a 「もし」 branch closed with 以上です are fully processed.** Constructors of a loaded file, `部品内の …` names, 基本 (成否・有無) and quasi-quotes used only inside such a step block now work (#288).
2. **`数` arguments of C functions on wasm32.** `--対象 browser` apps that used 時間, files or C functions crashed with `unreachable`; `数` is now passed as 32 bits there (#290).
3. **A compiled program could be ended by a signal it had accepted.** A SIGTERM that arrived just after start went to the waiting thread before it blocked signals; now signals are blocked before the program thread starts (#311).

The VS Code extension is 0.17.0 (no changes of its own; it goes with Suru 0.17.0).

## 0.16.0

### New

1. **Pages in the browser with WebAssembly.** `suruc --対象 browser` builds a program into a `.wasm` with [wasi-sdk](https://github.com/WebAssembly/wasi-sdk) and writes the loader `suru-browser.js` and a page. The page is written in the style of Elm with 「ブラウザ」: `初期 から 更新 へ 描画 より 頁アプリ作成する`, given out under the C name `app`. Only the parts that changed are drawn again, and `時計付けする`, `開始時付けする` and `読上部品にする` bring in ticks, a random seed and speech as messages (README "Running in the browser", "For the browser (WebAssembly)", #284).
2. **【画面】 lays out the screen one part per line.** `札.組名 内容 → 知らせ`, with children indented, `差込 式` for lists of parts and `@名前 式` for attributes. `頁文字列化する` turns parts into JSON for tests (#284).
3. **kumu builds for the browser.** `対象 とは 「browser」` in 組.suru makes `kumu 作る` put the `.wasm`, `suru-browser.js` and the files of `公開/` into `出力/ブラウザ/`, and `kumu 実行` shows them at `http://localhost:8000/` (`--ポート`). `kumu 新規 名前 --対象 browser` creates a counter app with a page and tests (#284).
4. **Example: soroban practice.** `examples/ブラウザ/そろばん.suru` is an abacus with clickable beads that scores mental addition and reads numbers aloud for read-aloud addition (#284).
5. **otel v0.1.0 in the official libraries.** [suru-lang/otel](https://github.com/suru-lang/otel) adds OpenTelemetry tracing: spans, W3C traceparent, OTLP/HTTP (JSON) export, and spans for the http server and client and for 屋台 routes (#285).

The VS Code extension is 0.16.0 (no changes of its own; it goes with Suru 0.16.0).

## 0.15.0

### New

1. **Exact decimals and yen in 「十進」 and 「金額」.** `「1234.50」 を 十進にする` is a decimal kept as an integer and the number of digits after the point, so 0.1 + 0.2 is exactly 0.3. Adding, multiplying, dividing with a number of digits and a rounding method (`切捨`, `切上`, `四捨五入`, `五捨六入`, `『銀行丸め』`), comparing with `十進等価である`, and writing as yen (`円書式にする` 「1,234円」, `円記号書式にする` 「¥1,234」) and consumption tax (`税額計算する`, `税込計算する`, `内税額計算する`) (README "Decimals and money", #273).
2. **Interest and repayment schedules in 「利息」.** Day-count interest on a 365-day year, the tax on interest, equal-payment and equal-principal schedules, compound interest, the number of payments for prepayment, and schedules with bonus payments (README "Interest and repayment schedules", #275, #280, #282).
3. **Half-width kana and account names in 「仮名」.** Converting between hiragana, full-width and half-width katakana, `振込名義にする` for Zengin account names, and `略語付振込名義にする`, which shortens company words such as 株式会社 to `ｶ` (README "Half-width kana and account names", #276, #279).
4. **Check digits in 「検査数字」.** The Individual Number, the Corporate Number, Luhn card numbers and JAN codes (README "Check digits", #277).
5. **Audit logs in 「監査」.** Append-only logs where each line holds the SHA-256 of the line before, so a changed line is found by `監査ファイル検証する` (README "Audit logs", #278).
6. **Decimals with JSON and other uses.** `JSON十進解析する` reads JSON numbers as decimals with all their digits, decimals can be written to JSON and used in 【JSON】 derivations, and the decimals section of the README says where decimals don't go (microcontrollers, C functions) (README "Decimals with JSON, databases and other uses", #281).

### Changed

1. **Decimals have at most 18 digits, and products are divided without overflow.** `十進読取する` reports a longer number as a `失敗` in the interpreter too, so compiled programs (±2^62) and the interpreter agree. `十進積除算する` multiplies and divides with one rounding and no overflow on the way; `十進除算する`, the interest functions and `内税額計算する` use it (#281).
2. **`=` on decimals is reported by the linter, and operators on decimals by the type checker.** The lint rule 「十進の等号」 points to `十進等価である` (1.5 = 1.50 is 偽 with `=`). `+`, `-`, `*`, `/` and `<` on decimals is a type error that names the function to use (Python and Go, so also in VS Code) (#281).
3. **`小数書式にする` is fast again,** and `振込名義にする` and the other functions of 「仮名」 are about five times faster (#281).

### Fixed

1. **kumu: dependency hashes match on Windows.** Dependencies are cloned with LF line endings, and the stand-in files Git writes for symlinks without symlink support are removed, so `組.lock` hashes are the same on Windows (#274).

The VS Code extension is 0.15.0 (suru-ls gives the hint for operators on decimals).

## 0.14.0

### New

1. **Folders and file information in 「ファイル」.** `道 を ファイル内のフォルダ一覧取得する` lists the names in a folder, and `道 を ファイル内の情報取得する` returns a `ファイル情報` record of `大きさ` (bytes) and `更新時刻` (seconds since 1970-01-01 UTC). `大きさ取得する` and `更新時刻取得する` return just one of them. They work in the interpreter and in both compilers, on Linux, macOS and Windows (README "Files and the environment", #262 stage 1).
2. **Reading ISO 8601 dates in 「時間」.** `s を 時間内の国際書式読取する` reads a string like 「2026-11-27T09:05:00+09:00」 as `（日時 と 文字列） の 成否`. A date only, no seconds, a space for T, and the offsets Z, +09:00, +0900 and +09 are accepted. Without an offset the time is UTC, and a fraction of a second is dropped. A date or time that doesn't exist fails with the reason (README "Time and calendars", #262 stage 3).
3. **The AI guide comes with suru.** `suru --手引き` (also `suruc --手引き`) prints docs/AIの手引き.md from the installed version. `kumu 新規` and `kumu 初期化` write a CLAUDE.md and an AGENTS.md that point to it and to the check, test, lint and format commands (README "Reading the AI guide from an installed suru", #262 stage 4).
4. **Several type errors at once.** The type checker no longer stops at the first mistake. It reports up to 20 mistakes that don't depend on each other, one per top-level definition or sentence, in the text output and in `--json` (one line each). A sentence that uses a broken definition doesn't repeat its mistake. Python and Go do the same (README "Several type errors at once", #262 stage 5).
5. **`ビット反転する` (bitwise NOT) in 「標準」.** `5 を ビット反転する` is -6, the same as `~5` in C (README "Bitwise NOT", #267 stage 4).
6. **Suggested fixes for errors.** A `--json` error that can be fixed mechanically gets `fixes`, a list of replacements (`line`, `column`, `end_line`, `end_column`, `text`). For now there are two kinds: a missing 「標準」 import adds a line at the top, and a typo of a nearby name replaces it (only the stem of a verb). In VS Code the same fixes are light-bulb quick fixes (README "Suggested fixes for errors", #267 stage 5).

The VS Code extension is 0.14.0 (suru-ls offers the quick fixes).

## 0.13.2

### Fixed

1. **Windows: files with Japanese names can be opened.** On Windows, compiled programs call the runtime library's UTF-8 versions of `fopen`, `access`, `unlink`, `mkdir`, `opendir`, `getcwd`, `getenv`, `system`, `popen`, `mkstemp` and others, which convert the path to UTF-16 and call the W functions (`_wfopen` and so on). The program's arguments are read as UTF-8 too. Before, these read the path in the system code page, so 「ファイル」 couldn't find a file like `取得時刻.txt` after writing it, and a `%TEMP%` under a Japanese user name didn't work (README "Building programs for Windows", #259).

The VS Code extension stays at 0.13.0 (suru-ls is unchanged).

## 0.13.1

### Fixed

1. **`kumu 文書` works without clang.** A file using a quasi-quote such as 【JSON物】 made `kumu 文書` (and `suru --文書`, `suruc --文書`) run the expansion function, which needs clang, so the build failed on Read the Docs. Documentation no longer expands quasi-quotes or derives: `x とは 以下の【…】です` is listed as `x`, and names made only by an expansion are not listed. Projects that added `apt_packages: [clang]` to `.readthedocs.yaml` for this can remove it (README "API documentation (--文書)", #252).

The VS Code extension stays at 0.13.0 (suru-ls is unchanged).

## 0.13.0

### New

1. **Field types can be written in parentheses.** `品 とは 番号 （数） と 名前 （文字列） の 組` is the same type as `番号 は 数 で 名前 は 文字列 の 組`. Mixing the two forms in one type is an error. The final `の組` of a type definition may be written without a space ("Field types in parentheses" in README.md, #242).
2. **Choose the files for `kumu 文書`.** `文書 とは 「rclsuru.suru」 と 「型/」` in 組.suru lists the files and folders to document (folders with their subfolders, written to `docs/api/型/…md`), and `文書から除く` leaves files out. The scaffold's `index.md` uses `api/**`, and `.readthedocs.yaml` notes that its kumu version is bumped together with CI (README "Choosing the files for kumu 文書", #235).
3. **C structs as types.** `時間 とは 秒 は 符号付き64 で ナノ秒 は 符号なし32 の C構造体` declares a record whose field types are C types (README "C structs as types", #241 stage 1). They can be passed to and returned from external functions by value (`T add_time(T a, T b)`), in the interpreter and in both compilers (#241 stages 2 and 3).
4. **Lint rules for hard-to-read code.** `長い行` (a line wider than 200 without string contents and comments; full-width characters count 2), `かっこが深い` (5 nested parentheses) and `無名関数の入れ子` (an anonymous function inside another), and `して入りの名前` (a defined name with 「して」 inside, like `足して二倍する`, which reads like two calls). The AI guide has a new section on naming. The bundled `lib/` was rewritten to pass them. A `… は 非公開とする` list continued on a deeper-indented line is now read as one list by the linter, and a line continued on the next one doesn't count as a sentence end for `丁寧語の混在` (README "Linter (「点検」, written in Suru)", #250).
5. **`X だけ` for a one-element list.** `404 だけ` is the list with only 404, the same as `404 を 空 に 挿入する`. It can be used wherever a 「と」 list can and as a field value (README "Lists of one with だけ", #250).
6. **【JSON物】: JSON objects one member per line.** `x とは 以下の【JSON物】です` with lines `「名前」 は 値` and an inner object under a line with nothing after `は`. Values of 数, 文字列, 真偽, JSON and lists become JSON by themselves through the new property `JSON化可能` (README "JSON objects one member per line (【JSON物】)", #250).
7. **`suru --整える` tidies white space.** One space between words, no spaces at line ends, half-width indentation of the same width, at most two blank lines in a row. It checks that the tokens stay the same and leaves quasi-quotes alone. Also `suruc --整える`, `kumu 整える` and "Format Document" in VS Code (README "Tidying white space (suru --整える)", #250).

### Changed

1. **The first lint is faster.** The linter's binary is now built at `-O0`, which is about 5 seconds quicker and lints at about the same speed. `suru --点検` uses the bundled `suruc` (`suruc --点検`, new) to build it, so the first run in a cloud container went from about 18 seconds to about 3 seconds. Later runs use the cached binary as before (#250).

### Fixed

1. **Record field types accept `X を 返す 動作`.** `書込 は （数 を 受け取って 数 を 返す 入出力動作 を 返すこと） の 組` and `読込 は 数 を 返す 動作` are read as `数 の 動作`, the same as in a type declaration, in the interpreter, `suruc`, `lib/構文.suru` and suru-ls (#206).

The VS Code extension 0.13.0 bundles suru-ls 0.13.0, which knows field types in parentheses and `C構造体`, and highlights `C構造体`.

## 0.12.0

### New

1. **Fast with pip too.** PyPI gets wheels for Linux, macOS and Windows that also install `suruc`, `suru-ls` and `kumu`. `suru prog.suru` compiles the program into a cache and runs it when a C compiler (clang) is available (fib(25): from 1.57 s down to 0.08 s from the second run). Add `--インタプリタ` to run it the old way. Without a C compiler it uses the interpreter. Checking and `--翻訳` also use the bundled `suruc`. `suruc --実行` does the same (#229).
2. **`ホスト に ポート で 秒 を 通信内の期限付き接続する`.** Connecting gives up after that many seconds, with the runtime error 「「期限付き接続する」で通信に失敗しました(時間切れ)」 (README "Connecting with a time limit").
3. **`接続 を 通信内の記述子取得する`** gives the OS socket number, to hand a connection to a C library such as OpenSSL.
4. **`kumu 導入` installs commands.** It builds the project and copies the command to `~/.local/bin` (`--先` chooses another folder). `kumu 導入 github.com/suru-lang/surl` installs the newest tag of a Git repository, and `kumu 導入 ../surl` a project in a folder. It says how to add the folder to PATH when it is missing (README "Installing commands (kumu 導入)").

### Improved

1. **Network timeouts say 「(時間切れ)」.** A receive or send that passes the time of `待機時間設定する` now fails with 「…で通信に失敗しました(時間切れ)」 on every OS, instead of the OS's own text.

### Fixed

1. **`kumu 文書 --雛形` also adds `__pycache__/` to `.gitignore`.** Sphinx writes `docs/_ext/__pycache__/` when it loads the lexer, and it was easy to commit by mistake (#209).

The VS Code extension 0.12.0 bundles suru-ls 0.12.0, which knows `期限付き接続する` and `記述子取得する`.

## 0.11.0

### New

1. **Build shared libraries that other languages can call.** List exported functions and their C names with `以下は外部に出す関数です` … `二倍する は 「nibai」` … `以上です`, and build a .so or .dylib with `suruc --共有ライブラリ 計算.suru -o libkeisan.so` (`suru --翻訳 --共有ライブラリ` in the Python version). Types come from the type declaration (数, 整数, 小数, 単精度, 真偽, 文字列, 番地, 無), and the functions can be called from Python's ctypes, C and so on. Runtime errors return 0 and can be read with `keisan_last_error()`, and calls work from any thread. This is stage 1 of #208.
2. **`suruc --共有ライブラリ` also writes a C header.** Building `libkeisan.so` writes `keisan.h` next to it, with the prototypes, the Suru name and types of each function, and notes on errors and freeing strings. `examples/他の言語から/` has examples that call the library from Python, C, C++, Go and Rust. This is stage 2 of #208.
3. **SHA-256 and HMAC-SHA256 in 「ハッシュ」.** `b を ハッシュ内のSHA256にする` and `b を 鍵 で ハッシュ内のHMACSHA256にする` give 32 bytes, the same in the interpreter and compiled binaries. They are for signing cookies in suru-lang/web (#192).
4. **`kumu 新規 店 --対象 web` creates a web app for 屋台 (suru-lang/web).** It writes `組.suru` (depending on `github.com/suru-lang/web@0.1.0`), `店.suru` with routes in 【道】, `本体.suru` that opens the server on port 8080, pages in `画面/`, a stylesheet in `公開/` and tests of the routes in `試験/道.suru`. `kumu 初期化 --対象 web` works the same in the current folder (#192).
5. **Lists, byte sequences and handles cross the boundary.** `バイト列` and lists of numbers, decimals or strings are passed as a pointer and a length (results as a new block plus `int64_t *out_len`), and any other value (records, functions, other lists) as a `keisan_value *` handle with helper functions (`keisan_get`, `keisan_field`, `keisan_to_int`, `keisan_call`, `keisan_release` and so on). Libraries that use self-recursive functions, such as ones that load 「標準」, now link as shared libraries too. This is stage 3 of #208.
6. **kumu builds shared libraries.** Write `種類 とは 「共有ライブラリ」` in 組.suru and `kumu 作る` writes `出力/libNAME.so` (or `.dylib`) and `出力/NAME.h` (`ライブラリ名 とは 「…」` sets NAME when the project name isn't ASCII). `kumu 新規 NAME --共有ライブラリ` creates a library project with a test. A library whose code doesn't use self-recursion now also builds at `-O0`. This is stage 4 of #208.
7. **Shared libraries on Windows.** `suruc --共有ライブラリ` (and kumu) now builds a `.dll` on Windows (MSYS2 UCRT64), together with the import library `libNAME.dll.a` for linking and the header. Only the exported and helper functions are exported. The shared library tests run on Windows in CI. This is stage 5 of #208.
8. **`docs/AIの手引き.md` explains shared libraries.** A new section shows how to export functions, the type mapping, errors and kumu, and the remaining ideas are listed in `docs/今後/共有ライブラリ.md`. This is stage 6 of #208.
9. **Descriptions of definitions.** The comment right above a definition is its description, and the comment at the head of a file describes the file. No new syntax: existing comments already work. The language server shows the description on hover, also for names of imported files. This is stage 1 of #209.
10. **API documentation with `--文書`.** `suru --文書` and `suruc --文書` write Markdown (or JSON with `--json`) listing each public name of a file or folder with its type declaration, usage, description and examples. `--出力 フォルダ` writes one file per source file. The Python and Go versions give the same output. This is stage 2 of #209.
11. **`kumu 文書` and Read the Docs.** `kumu 文書` writes the API pages of the project's top-level files to `docs/api/`, and `kumu 文書 --雛形` writes the Sphinx (MyST, furo) and Read the Docs settings, with a lexer that highlights Suru code. Connect the repository on readthedocs.org and the docs are published on every push. This is stage 3 of #209.
12. **The standard library is documented in English.** Every public definition in `lib/` has an English description, and the API pages use the English labels `Usage:` and `Examples:`. The documentation of Suru itself is published at https://suru.readthedocs.io/en/latest/ . `ファイル内の作成する` (the C `mkdir`), which was public by mistake, is now private; use `ファイル内のフォルダ作成する`. This is stage 4 of #209.

### Fixed

1. **A quasi-quote head written in a comment is no longer read as code.** A line like `# 例: 道群 とは 以下の【道】です` (or with `＃`/`※` before `とは`) used to start a quasi-quote and then fail with 「中身は頭より深く字下げして…」. The interpreter, `suruc` and `suru --点検` now treat it as a comment (#192).
2. **`suru --点検` reads type declarations with `と` between parameter types.** `lib/構文.suru` now reads `数 を 数 と 数 と 数 で 三回転和にする は 数` (a list whose items have their own types, added in #119) like `suru.py`, instead of failing on the whole file.
3. **A deriver or expander from a dependency can read that dependency's own dependencies.** `suruc` and `kumu` compiled the expander with the packages of the dependency's folder, which has no `組.lock`, so `会員 は 【表】 を 導出する` with only suru-lang/orm as a dependency failed with 「ファイル「蔵.suru」が見つかりません」. The expander now uses the packages of the program being built (#192).

The VS Code extension 0.11.0 highlights `以下は外部に出す関数` and shows descriptions of definitions on hover.

## 0.10.1

### Fixed

1. **`kumu 試験` and `kumu 点検` skip folders that are projects of their own.** A folder below the project with its own `組.suru` (such as a project in `例/`) is a separate project, so its files are no longer tested or linted with the outer project's dependencies. Since 0.10.0 such files made `kumu 試験` fail with 「ファイル「蔵.suru」が見つかりません」 (#193).

## 0.10.0

### New

1. **`外部の（f）`, which calls through a function pointer, can be written on one line or in a block.** `p を f で 呼出する とは 外部の（f） で 番地 を 番地 で 受け取って 無 を 返す 入出力動作です` fits on one line. Inside `以下は外部の入出力動作です` it is `p を f で 呼出する とは （f） で 番地 を 番地 で 受け取って 無 を 返します` (#189).
2. **`そうでなければ` can follow `もし … ならば 以下の手順です`.** After the procedure is closed by a deeper `以上`, a `そうでなければ …` line can come at the indent of the `もし` line. Previously the long branch had to be moved to the `そうでなければ` side (#190).
3. **Record definitions can give field types.** Write `field は type` separated by `で`, as in `会員 とは 番号 は 数 で 名前 は 文字列 の 組`. Values are checked against the written types, and `甲`, `乙` … become the type's parameters. This is the first stage of the plan for deriving and quasi-quotes (#192).
4. **Quasi-quotes.** `以下は【X】です` … `以上です` (top level) and `x とは 以下の【X】です` … `以上です` hand the block to `X展開する` (`文字列 を X展開する は 文字列 の 成否`, defined in a file the program reads) and put the returned Suru code in its place. `suruc` compiles the expander into a cached program. `suru --展開` and `suruc --展開` print the expanded source. `【` and `】` outside strings are now reserved for this (#192).
5. **Tests in the same file, and examples.** A `以下は「二倍」の試験です … 以上です` block at the top level is a test that can use the file's private names, and `例えば （2 を 二倍する） は 4 です` under a definition is an example. Both are always type checked, are dropped in a normal run or build, and are ignored when the file is imported (#193).
6. **`suru --試験 ファイルかフォルダ [名前]` runs tests.** It runs the test blocks, the examples and the top-level `…試験する` procedures of the files, and reports like `kumu 試験`. Words that are not paths select tests by part of their name (#193).
7. **Deriving.** `会員 は 【JSON】 と 【表】 を 導出する` hands a description of the type (`型記述` from the new `lib/導出.suru`) to `JSON導出する` and `表導出する` from a file the program reads, and puts the definitions they return in place of the line. The type must be defined in the same file with field types (#192).
8. **`suruc --試験 ファイルかフォルダ [名前]` runs the same tests with the Go compiler.** Each file becomes one test binary (built with -O0 unless another -O is given), and each test runs in its own process. The output is the same as `suru --試験` (#193).
9. **Deriving JSON.** `会員 は 【JSON】 を 導出する` defines `会員JSON化する` and `会員JSON復元する` (`（会員 と 文字列） の 成否`). Records become objects, and types with several forms get a `形` item. Fields can be `数`, `文字列`, `真偽`, `JSON`, `X の リスト` and other types that derive 【JSON】 (#192).
10. **`kumu 試験` also runs the test blocks and examples in the project's source files.** Each source file (other than `組.suru` and the files in `試験/` and `出力/`) with tests becomes one test binary, linked with the project's C sources, and runs in the project folder. `kumu 試験 名前` selects them by name as before (#193).
11. **The interactive mode (REPL) reads quasi-quotes and deriving.** It waits for `以上です` before running a `以下は【X】です` block, and finds expanders, derivers and types from earlier inputs, so `「道」 を 読み込む` and `会員 とは …` can be typed before the line that uses them (#192).
12. **The tools read test blocks and examples.** `lib/字句.suru` and `lib/構文.suru` (and so `suru --点検`) read `以下は「二倍」の試験です … 以上です` and `例えば … は … です` like `suru.py`, so files in `lib/` can now have tests. The language server lists test blocks and examples in the outline by their test names (`二倍`, `二倍するの例(4行)`), and the VS Code grammar highlights the test head and `例えば` (#193).
13. **`lib/` has tests in the same file.** `lib/算術.suru`, `lib/乱数.suru` and the number and string formatting of `lib/標準.suru` now have examples and test blocks, which `suru --試験 lib/` and `suruc --試験 lib/` run on every PR. `suru --試験` on a file of `lib/` itself (such as `lib/標準.suru`) can use that file's built-in primitives. The language server shows a definition's examples when hovering over its name (#193).

### Fixed

1. **The interpreter shows what it printed before it waits.** Like a compiled program, it now flushes standard output before waiting for a connection (`接続受付する`) or for data from a connection, so a server whose output goes to a pipe shows `ポート 9000 で待っています` right away (#195).
2. **A deadlock between threads is always reported.** When two threads started waiting at almost the same moment (for example `合流する` and `通路受信する`), a compiled program could sometimes hang instead of failing with 「すべてのスレッドが待っていて、先に進めません」 (#195).
3. **A program inside the repository's `lib/` folder could not use `標準内の…` built-ins when compiled with `suruc`.** The compiled program stopped with 「「標準内の引数取得する」は定義されていません」 because `lib/標準.suru` was read from that folder instead of the bundled copy. Now a file with the same contents as the bundled one gets the same built-ins (#193).

The VS Code extension 0.10.0 highlights quasi-quotes (`以下は【X】です` … `以上です`, with the block left uncolored as another language), `【X】` and `導出する`.

## 0.9.1

### New

1. **The external function block can start with 「以下は」.** `以下は外部の関数です` / `以下は外部の入出力動作です` (and `以下 は 外部 の …`) read like the start of a sentence, and are now the documented form. The 0.9.0 spelling `以下の外部の…` keeps working with the same meaning. Programs that use `以下は外部の…` need this release (#186).

### Improved

1. **The bundled `lib/` writes its C functions in the new way.** The two-line external definitions are now one-line definitions or `以下は外部の入出力動作です` … `以上です` blocks. Nothing changes for programs that use the library.
2. **The test runner that `kumu 試験` writes leaves a blank line between definitions,** so `suru --点検` on it no longer reports 「定義の間の空行」.

The VS Code extension 0.9.1 highlights `以下は外部の入出力動作` and `以下は外部の関数` too.

## 0.9.0

### Changes that need edits when moving from 0.8

1. **New lint rule 「定義の間の空行」 (blank line between definitions).** `suru --点検` and `kumu 点検` report a function definition of two or more lines that is followed on the very next line by another function's definition. Add a blank line, or write `# 点検しない: 定義の間の空行` on that line (#175).
2. **`以下の外部の入出力動作` and `以下の外部の関数` are read as one word.** `以下 の 外部 の 入出力動作` also works (#174).

### New

1. **External functions with their type on one line.** Writing the type after the definition, as in `n を 確保する とは 外部の「SDL_malloc」 で 数 を 受け取って 番地 を 返す 入出力動作です`, names the function only once (#173).
2. **A block of external functions.** Between `以下の外部の入出力動作です` and `以上です`, write one function per line, as in `数 を 確保する は 「SDL_malloc」 で 番地 を 返します`. Functions that are not actions go in `以下の外部の関数です` (#174).
3. **The lint rule 「定義の間の空行」** (#175).

### Improved

1. **The libm functions in `lib/算術.suru` are written with `以下の外部の関数です`, and the definitions in `lib/` are separated by blank lines.**
2. **The parser written in する (`lib/構文.suru`) reads `外部の「f」（a と 0）`, which lists the arguments passed to C.**

The VS Code extension 0.9.0 highlights `以下の外部の入出力動作` and `以下の外部の関数`.

## 0.8.0

### New

1. **Windows support (MSYS2 UCRT64).** `suruc`, `kumu 作る` and `suru --翻訳` make Windows .exe files, and `SURU_TARGET` (for example `x86_64-w64-mingw32`) builds them from Linux or macOS. Use MSYS2's clang and lld (`pacman -S mingw-w64-ucrt-x86_64-clang mingw-w64-ucrt-x86_64-lld`). A built .exe needs no extra DLLs and handles UTF-8 paths and text (#176, #177, #180).
2. **The standard library works in Windows programs.** 「ファイル」, 「時間」, 「乱数」, 「動的リンク」, 「共有メモリ」, 「環境」, 「プロセス」 (through `cmd.exe`) and the others work. `分岐する`, `子実行する`, the System V semaphores and 「シグナル」 say 「…は Windows ではまだ使えません」 ("not available on Windows yet") when called (#178, #181).
3. **GitHub Releases has `suruc.exe` and `kumu.exe` for Windows** (amd64 and arm64), next to `suru-ls.exe`. The release workflow runs them on Windows before publishing (#182).

### Fixed

1. **The lint binary is always built for the machine you are on**, even when `SURU_TARGET` is set (#177).

The libraries regex, sqlite, http and gui-sdl3 also run their tests on Windows now, and their READMEs explain the MSYS2 packages.

## 0.7.0

### Changes that need edits when moving from 0.6

1. **`以上` is a reserved word.** `以上` can no longer be used as a name, and `以下の手順` / `以下の入出力手順` are read as one word (#161, #162).
2. **Indentation ends a nested case analysis.** A line back at the indent of the outer cases ends the inner `もし 値 が`. Before, the inner one took the outer cases after it (`2 ならば …`, `そうでなければ …`) as its own, so a program that relied on that reading now means something else (#162).
3. **Undefined names are type errors.** Typos in branches or functions that never run are reported by `suru --検査`, `suruc` and `kumu 作る` before running. A program that ran before because the typo was never reached now fails the check (#149).
4. **A sentence in a procedure whose value is a list of actions is an error.** `xs の それぞれ を 表示する` in a procedure did nothing; write `（xs の それぞれ を 表示する） を 実行する` (#151).
5. **A procedure local that holds an action cannot go into a record.** `番号 とは n を 番号作成する` (without 「した 結果」) followed by `番号 の 数値` is an error at the definition. Write `n を 番号作成した 結果`, or write the action directly in the record if you mean to store it (#168).
6. **`整列する` sorts numbers or strings only.** It is now a builtin stable merge sort. Elements must be all numbers or all strings; other element types are type errors (#153).
7. **Runtime errors inside libraries are shown at the caller's position.** The line and column in the message and in `--json` point to your program, with the library position in parentheses. Tools that read these positions see different numbers (#154).
8. **New lint rule 「値の再定義」.** `suru --点検` and `kumu 点検` report the second definition of the same value (#155).

### New

1. **`X とは 以下の手順です` … `以上`** for procedures, and `以上` to close a nested `もし 値 が` on one line (#161, #162).
2. **`基準整列する`** sorts by a key, and `整列する` sorts strings (#153).
3. **`kumu 試験` shows the line of a failed check**, and `kumu 新規` writes `試験/例.suru`. The new builtin `呼出場所取得する` (「標準」) returns the caller's position (#155).

### Improved

1. **Hints on errors**: close names for typos, missing `読み込んで 使う`, spaces around operators (#149); 「それぞれ」 with an anonymous function, a call in 「もし 値 が」, indented 「ただし」, a constructor used as a function (#155).
2. **`a と b を 受け取って`**: a and b may have different types, so folds with a different accumulator type work (#150).
3. **Deep recursion in the interpreter** runs about 200,000 levels, and stops with a Suru error instead of a Python traceback (#152).
4. **`整列する` is O(n log n)** in the interpreter and compiled code (#153).
5. **The type checker sees names opened by a loaded file**, as running does (#149).
6. **`最大値にする` / `最小値にする` of an empty list** explain the error (#154).

### Fixed

1. **「プロセス」 and 「ファイル」 can be loaded together** (and so can http and 「プロセス」). Both declared C `fread` with different types, so compiling failed. When two files declare the same C function with different types, the error now also shows where the other declaration is (#120).
