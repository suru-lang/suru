// SPDX-License-Identifier: MIT
// Copyright (c) 2026 sugarsweetrobotics
// (作った頁と一緒に配るので、本体の GPL ではなく MIT です。runtime/LICENSE)
//
// 「する」のブラウザ向けのプログラム(suruc --対象 browser が作る .wasm)を頁で動かす小さな読み込み役。
// プログラムが「app」として出した 頁アプリ(lib/ブラウザ.suru)の 表示・処理・刻み・間隔 を呼び、
// 部品(JSON)を DOM に描き、押下・入力を番号で返し、読上の部品を声にし、時計を動かす。
//
//   <div id="suru-app"></div>
//   <script type="module">
//     import { start } from "./suru-browser.js";
//     start("そろばん.wasm", document.getElementById("suru-app"));
//   </script>
//
// DOM を使わずに動かすときは load(バイト列) で PageApp を作り、view()・send(番号, 値)・tick(時刻)・interval() を呼ぶ。
//
// WebAssembly は WASI(preview1)の形で作るので、使う分だけの WASI をここに持つ(画面への表示は console に出す)。

const enc = new TextEncoder();
const BOOLEAN_ATTRS = new Set(["disabled", "checked", "selected", "hidden", "readonly", "required", "multiple", "autofocus", "open"]);
const dec = new TextDecoder();

// --- WASI(必要な分だけ)---
function makeWasi(getMemory) {
  const ENOSYS = 52, EBADF = 8, ENOENT = 44;
  const view = () => new DataView(getMemory().buffer);
  const bytes = () => new Uint8Array(getMemory().buffer);
  const lines = { 1: "", 2: "" };
  const out = (fd, text) => {
    lines[fd] += text;
    let i;
    while ((i = lines[fd].indexOf("\n")) >= 0) {
      const line = lines[fd].slice(0, i);
      lines[fd] = lines[fd].slice(i + 1);
      (fd === 2 ? console.error : console.log)(line);
    }
  };
  return {
    fd_write(fd, iovs, n, written) {
      const v = view();
      let total = 0;
      for (let k = 0; k < n; k++) {
        const p = v.getUint32(iovs + k * 8, true), len = v.getUint32(iovs + k * 8 + 4, true);
        if (fd === 1 || fd === 2) out(fd, dec.decode(bytes().subarray(p, p + len)));
        total += len;
      }
      v.setUint32(written, total, true);
      return fd === 1 || fd === 2 ? 0 : EBADF;
    },
    fd_read() { return EBADF; },
    fd_close() { return 0; },
    fd_seek() { return EBADF; },
    fd_fdstat_get(fd, p) {
      if (fd > 2) return EBADF;
      const v = view();
      v.setUint8(p, 2); // 文字の装置
      v.setUint16(p + 2, 0, true);
      v.setBigUint64(p + 8, 0n, true);
      v.setBigUint64(p + 16, 0n, true);
      return 0;
    },
    fd_fdstat_set_flags() { return 0; },
    fd_prestat_get() { return EBADF; },
    fd_prestat_dir_name() { return EBADF; },
    path_open() { return ENOENT; },
    path_filestat_get() { return ENOENT; },
    path_unlink_file() { return ENOENT; },
    environ_sizes_get(count, size) {
      view().setUint32(count, 0, true);
      view().setUint32(size, 0, true);
      return 0;
    },
    environ_get() { return 0; },
    args_sizes_get(count, size) {
      view().setUint32(count, 0, true);
      view().setUint32(size, 0, true);
      return 0;
    },
    args_get() { return 0; },
    clock_time_get(id, precision, p) {
      const ns = id === 0 ? BigInt(Date.now()) * 1000000n : BigInt(Math.round(performance.now() * 1e6));
      view().setBigUint64(p, ns, true);
      return 0;
    },
    clock_res_get(id, p) {
      view().setBigUint64(p, 1000n, true);
      return 0;
    },
    random_get(p, len) {
      for (let off = 0; off < len; off += 65536) crypto.getRandomValues(bytes().subarray(p + off, p + Math.min(len, off + 65536)));
      return 0;
    },
    sched_yield() { return 0; },
    poll_oneoff() { return ENOSYS; },
    proc_exit(code) { throw new Error("プログラムが終了しました(" + code + ")"); },
  };
}

// --- する の世界とのやりとり(共有ライブラリと同じ手札の補助の関数)---
class Suru {
  constructor(exports) {
    this.x = exports;
  }
  cstr(p) {
    const u = new Uint8Array(this.x.memory.buffer);
    let n = p;
    while (u[n]) n++;
    return dec.decode(u.subarray(p, n));
  }
  withStr(s, f) {
    const b = enc.encode(s + "\0");
    const p = this.x.malloc(b.length);
    new Uint8Array(this.x.memory.buffer).set(b, p);
    try { return f(p); } finally { this.x.free(p); }
  }
  check(r) {
    const e = this.x.rt_lib_last_error();
    if (e) throw new Error(this.cstr(e));
    return r;
  }
  field(h, name) { return this.check(this.withStr(name, (p) => this.x.rt_lib_field(h, p))); }
  call(f, args) {
    const p = this.x.malloc(4 * Math.max(1, args.length));
    new Uint32Array(this.x.memory.buffer, p, args.length).set(args);
    try { return this.check(this.x.rt_lib_call(f, p, BigInt(args.length))); } finally { this.x.free(p); }
  }
  // 「a と b を 受け取って」の無名関数は、値を並べたリストを1つ受け取る
  callList(f, args) {
    const p = this.x.malloc(4 * args.length);
    new Uint32Array(this.x.memory.buffer, p, args.length).set(args);
    let l;
    try { l = this.check(this.x.rt_lib_list(p, BigInt(args.length))); } finally { this.x.free(p); }
    try { return this.call(f, [l]); } finally { this.release(l); }
  }
  int(n) { return this.check(this.x.rt_lib_from_int(BigInt(n))); }
  str(s) { return this.check(this.withStr(s, (p) => this.x.rt_lib_from_string(p))); }
  toInt(h) { return Number(this.check(this.x.rt_lib_to_int(h))); }
  toStr(h) {
    const p = this.check(this.x.rt_lib_to_string(h));
    try { return this.cstr(p); } finally { this.x.rt_lib_free(p); }
  }
  release(...hs) { for (const h of hs) this.x.rt_lib_release(h); }
}

// --- 部品を DOM に(前の木と比べて、変わったところだけ直す)---
function create(node, send, spoken) {
  if (typeof node === "string") return document.createTextNode(node);
  if ("読" in node) {
    const el = document.createElement("span");
    el.hidden = true;
    sync(el, node, send, spoken);
    return el;
  }
  const el = document.createElement(node.札);
  sync(el, node, send, spoken);
  return el;
}

function sameKind(el, node) {
  if (typeof node === "string") return el.nodeType === Node.TEXT_NODE;
  if ("読" in node) return el.nodeType === Node.ELEMENT_NODE && el.dataset.suruSpeak !== undefined;
  return el.nodeType === Node.ELEMENT_NODE && el.dataset.suruSpeak === undefined && el.localName === node.札;
}

function speak(text) {
  if (!("speechSynthesis" in window)) return;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = "ja-JP";
  speechSynthesis.speak(u);
}

function sync(el, node, send, spoken) {
  if (typeof node === "string") {
    if (el.data !== node) el.data = node;
    return;
  }
  if ("読" in node) {
    el.dataset.suruSpeak = "";
    if (!spoken.has(node.鍵)) {
      spoken.add(node.鍵);
      speak(node.読);
    }
    return;
  }
  const cls = node.組.join(" ");
  if ((el.getAttribute("class") || "") !== cls) {
    if (cls) el.setAttribute("class", cls);
    else el.removeAttribute("class");
  }
  const attrs = {};
  for (const [k, v] of Object.entries(node.属)) {
    // 真偽の属性(disabled など)は、値が 「」・「偽」・「false」 なら付けない
    if (!(BOOLEAN_ATTRS.has(k) && (v === "" || v === "偽" || v === "false"))) attrs[k] = v;
  }
  for (const a of [...el.attributes]) {
    if (a.name !== "class" && !(a.name in attrs)) el.removeAttribute(a.name);
  }
  if ("checked" in el && !("checked" in attrs)) el.checked = false;
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "value" && "value" in el) {
      if (el.value !== v) el.value = v; // 打っている途中の入力欄はそのまま
    } else {
      if (k === "checked" && "checked" in el) el.checked = true;
      if (el.getAttribute(k) !== v) el.setAttribute(k, v);
    }
  }
  const handlers = el.__suruHandlers || {};
  for (const name of Object.keys(handlers)) {
    if (!(name in node.出)) {
      el.removeEventListener(name, handlers[name]);
      delete handlers[name];
    }
  }
  el.__suruEvents = node.出;
  for (const name of Object.keys(node.出)) {
    if (!handlers[name]) {
      handlers[name] = (ev) => {
        if (name === "submit") ev.preventDefault();
        const i = el.__suruEvents[name];
        if (i !== undefined) send(i, "value" in el ? String(el.value) : "");
      };
      el.addEventListener(name, handlers[name]);
    }
  }
  el.__suruHandlers = handlers;
  syncChildren(el, node.子, send, spoken);
  // 選択(select)の値は、選択肢ができてから合わせる
  if (el.localName === "select" && "value" in node.属 && el.value !== node.属.value) el.value = node.属.value;
}

function syncChildren(parent, nodes, send, spoken) {
  const kids = [...parent.childNodes];
  nodes.forEach((n, i) => {
    const el = kids[i];
    if (el && sameKind(el, n)) sync(el, n, send, spoken);
    else if (el) parent.replaceChild(create(n, send, spoken), el);
    else parent.appendChild(create(n, send, spoken));
  });
  for (let i = nodes.length; i < kids.length; i++) parent.removeChild(kids[i]);
}

function showError(root, message) {
  console.error(message);
  let box = root.querySelector(":scope > .suru-error");
  if (!box) {
    box = document.createElement("pre");
    box.className = "suru-error";
    box.style.cssText = "color:#b00020;background:#fff0f0;padding:8px;white-space:pre-wrap";
    root.prepend(box);
  }
  box.textContent = "エラー: " + message;
}

// .wasm(URL・Response・バイト列)を読み込んで、頁アプリ(PageApp)にする。DOM を使わないので Node.js でも動く
export async function load(source, options = {}) {
  let memory;
  const wasi = makeWasi(() => memory);
  const imports = { wasi_snapshot_preview1: wasi, env: options.env || {} };
  let instance;
  if (typeof source === "string" || (typeof URL !== "undefined" && source instanceof URL)) source = fetch(source);
  if (source && typeof source.then === "function") source = await source;
  if (typeof Response !== "undefined" && source instanceof Response) {
    if (WebAssembly.instantiateStreaming && source.headers.get("content-type") === "application/wasm") {
      ({ instance } = await WebAssembly.instantiateStreaming(source, imports));
    } else {
      ({ instance } = await WebAssembly.instantiate(await source.arrayBuffer(), imports));
    }
  } else {
    ({ instance } = await WebAssembly.instantiate(source, imports));
  }
  memory = instance.exports.memory;
  if (instance.exports._initialize) instance.exports._initialize();
  return new PageApp(new Suru(instance.exports), options.seed);
}

// 頁アプリ: 今のモデルを持ち、表示(部品の木)・知らせ(番号と値)・時計を受け持つ
export class PageApp {
  constructor(s, seed) {
    this.s = s;
    if (!s.x.app) throw new Error("プログラムが「app」を出していません(以下は外部に出す関数です … 頁アプリ作成する … は 「app」)");
    if (s.x.rt_lib_init() !== 0) throw new Error(s.cstr(s.x.rt_lib_last_error()) || "初期化に失敗しました");
    const app = s.check(s.x.app());
    this.show = s.field(app, "表示");
    this.handle = s.field(app, "処理");
    this.tickFn = s.field(app, "刻み");
    this.intervalFn = s.field(app, "間隔");
    this.model = s.field(app, "初期");
    // 始まりの知らせ(開始時付けする)に、乱数の種(1 から 2147483646)を渡す
    const begin = s.field(app, "開始");
    if (seed === undefined) seed = 1 + (crypto.getRandomValues(new Uint32Array(1))[0] % 2147483646);
    const hs = s.int(seed);
    try { this.replace(s.callList(begin, [this.model, hs])); } finally { s.release(begin, hs, app); }
  }
  replace(next) {
    this.s.release(this.model);
    this.model = next;
  }
  // 今のモデルの部品(JSON にした木)
  view() {
    const h = this.s.call(this.show, [this.model]);
    try { return JSON.parse(this.s.toStr(h)); } finally { this.s.release(h); }
  }
  // 番号 i の出来事が、値 v(入力欄の文字)で起きた
  send(i, v = "") {
    const s = this.s, hi = s.int(i), hv = s.str(v);
    try { this.replace(s.callList(this.handle, [this.model, hi, hv])); } finally { s.release(hi, hv); }
  }
  // 時計の刻み(t は 1970 年からのミリ秒)
  tick(t = Date.now()) {
    const s = this.s, ht = s.int(t);
    try { this.replace(s.callList(this.tickFn, [this.model, ht])); } finally { s.release(ht); }
  }
  // 次の刻みまでのミリ秒(0 なら時計を止める)
  interval() {
    const h = this.s.call(this.intervalFn, [this.model]);
    try { return this.s.toInt(h); } finally { this.s.release(h); }
  }
}

// .wasm を読み込んで、root の中で頁アプリを動かす。止める関数を返す
export async function start(source, root, options = {}) {
  let app;
  try {
    app = await load(source, options);
  } catch (e) {
    showError(root, e.message);
    throw e;
  }
  return mount(app, root);
}

// 頁アプリを root に描き、出来事と時計で動かす。止める関数を返す
export function mount(app, root) {
  const spoken = new Set();
  let timer = null, stopped = false;
  const step = (f) => {
    if (stopped) return;
    try {
      f();
      render();
    } catch (e) {
      showError(root, e.message);
    }
  };
  const send = (i, v) => step(() => app.send(i, v));
  const render = () => {
    const nodes = app.view();
    const box = root.querySelector(":scope > .suru-error");
    if (box) box.remove();
    syncChildren(root, nodes, send, spoken);
    clearTimeout(timer);
    timer = null;
    const ms = app.interval();
    if (ms > 0 && !stopped) timer = setTimeout(() => { timer = null; step(() => app.tick(Date.now())); }, ms);
  };
  step(() => {});
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}
