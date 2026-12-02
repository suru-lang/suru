// ブラウザの中で する のプログラムを WebAssembly(WASI の実行ファイル)にする Web Worker。
// 1. Go 版コンパイラを WebAssembly にした suru.wasm で LLVM IR にする
// 2. WebAssembly 版の clang(YoWASP)で、実行時ライブラリ suru_rt.c といっしょに .wasm にする
const CLANG_URL = 'https://cdn.jsdelivr.net/npm/@yowasp/clang@22.0.0-git20695-13/gen/bundle.js';
// clang の引数。setjmp・longjmp(「試行する」)は新しい WebAssembly の例外(exnref)で作る
const FLAGS = ['--target=wasm32-wasip1', '-O2', '-w', '-mllvm', '-wasm-enable-sjlj', '-mllvm', '-wasm-use-legacy-eh=false'];

let compilerReady = null;
let clang = null;
let runtimeObject = null;

function say(text) { postMessage({ type: 'progress', text }); }

async function loadCompiler() {
  await import('./wasm_exec.js');
  const go = new globalThis.Go();
  const { instance } = await WebAssembly.instantiateStreaming(fetch('./suru.wasm'), go.importObject);
  go.run(instance);
}

async function loadClang() {
  if (clang) return clang;
  say('clang(WebAssembly 版、約 30MB)を読み込んでいます…');
  clang = (await import(CLANG_URL)).runClang;
  return clang;
}

async function run(args, files) {
  const runClang = await loadClang();
  let err = '';
  const dec = new TextDecoder();
  try {
    return await runClang(['clang', ...args], files, { stderr: (b) => { if (b) err += dec.decode(b, { stream: true }); } });
  } catch (e) {
    const text = (err || e.message || String(e)).trim();
    const missing = [...new Set([...text.matchAll(/undefined symbol: (\S+)/g)].map((m) => m[1]))];
    if (missing.length) {
      throw new Error('WASI(ブラウザや wasmtime)には無い C の関数を使っています: ' + missing.join('・') +
        '\nプロセス・シグナル・動的リンク・通信は、WebAssembly ではまだ使えません');
    }
    throw new Error(text);
  }
}

onmessage = async (ev) => {
  const { source, name } = ev.data;
  try {
    let t0 = performance.now();
    compilerReady ??= loadCompiler();
    await compilerReady;
    say('する のプログラムを LLVM IR にしています…');
    const r = globalThis.suruCompile(source, name);
    if (r.error) { postMessage({ type: 'error', message: r.error }); return; }
    if (r.cshim) { postMessage({ type: 'error', message: 'C構造体を値で渡すプログラムは、まだブラウザの中では作れません' }); return; }
    const irMs = performance.now() - t0;
    if (!runtimeObject) {
      await loadClang();
      say('実行時ライブラリ(suru_rt.c)をコンパイルしています(初めの1回だけ)…');
      const out = await run([...FLAGS, '-D_WASI_EMULATED_SIGNAL', '-D_WASI_EMULATED_PTHREAD', '-c', 'suru_rt.c', '-o', 'rt.o'],
        { 'suru_rt.c': globalThis.suruRuntimeSource });
      runtimeObject = out['rt.o'];
    }
    say('clang で WebAssembly にしています…');
    t0 = performance.now();
    const out = await run([...FLAGS, 'prog.ll', 'rt.o', '-o', 'prog.wasm',
      '-lwasi-emulated-signal', '-lsetjmp', '-Wl,-z,stack-size=16777216', '-Wl,--strip-debug'],
      { 'prog.ll': r.ir, 'rt.o': runtimeObject });
    const wasm = out['prog.wasm'];
    postMessage({ type: 'done', wasm, ir: r.ir, irMs, linkMs: performance.now() - t0 }, [wasm.buffer]);
  } catch (e) {
    postMessage({ type: 'error', message: e.message || String(e) });
  }
};
