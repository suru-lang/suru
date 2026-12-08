# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""組み込み関数: 「スレッド」の中で使えるもの(スレッド・通路・ロック・箱)"""
from __future__ import annotations

import os
import stat
import sys
from typing import TYPE_CHECKING, Any

from ..paths import THREAD_NAME
from ..errors import SuruError
from ..lexer import WO
from ..values import ACTION_TYPES, Action, Builtin, Record, need_list, need_num, format_value
from .std import deserialize, serialize

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from ..interp import Interpreter


if sys.platform == "win32":
    fcntl = None
else:
    import fcntl


def _lock_fd(fd: int, lock: bool) -> None:
    """ファイルを、ほかの人が書かないように止める(lock)・止めるのをやめる。Windows では名前つきの通路がないので何もしない"""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX if lock else fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# スレッド(「スレッド」の組み込み)。Python の GIL があるので速くはならないが、書いたとおりに動く
# ---------------------------------------------------------------------------

THREAD_STACK = 256 << 20  # 深い再帰のために(仮想のメモリなので、使った分だけ実際に使う)


class _Sched:
    """スレッドどうしの待ち合わせ。通路と合流の状態は cv を持って変え、変えたら notify_all する"""

    import threading as _th

    cv = _th.Condition()
    alive: set = set()  # 動いているスレッド(と、プログラムを動かしているスレッド)
    waiting: dict = {}  # 通路や合流で待っているスレッド → 待つのを終えてよいか


def _sched_wait(ready: Any, line: int) -> None:
    """ready() が真になるまで待つ(cv を持って呼ぶ)。ほかのスレッドがみな待っていて進めないならエラー
    (外部の関数や入力で待っているスレッドは、そのうち進むかもしれないので数えない)"""
    import threading
    me = threading.get_ident()
    _Sched.alive.add(me)
    while not ready():
        others = [t for t in _Sched.alive if t != me]
        if all(t in _Sched.waiting and not _Sched.waiting[t]() for t in others):
            raise SuruError("すべてのスレッドが待っていて、先に進めません(通路や合流の待ち)", line)
        _Sched.waiting[me] = ready
        try:
            _Sched.cv.wait()
        finally:
            del _Sched.waiting[me]


def _start_thread(target: Any) -> Any:
    import threading

    def run() -> None:
        try:
            target()
        finally:
            with _Sched.cv:
                _Sched.alive.discard(threading.get_ident())
                _Sched.cv.notify_all()

    try:
        threading.stack_size(THREAD_STACK)
    except (ValueError, RuntimeError):
        pass
    th = threading.Thread(target=run, daemon=True)  # プログラムの終わりでは待たない(コンパイルしたものと同じ)
    with _Sched.cv:
        _Sched.alive.add(threading.get_ident())
        th.start()
        while th.ident is None:
            pass
        _Sched.alive.add(th.ident)
    return th


def _spawn(it: "Interpreter", a: dict, line: int) -> Any:
    m = a[WO]
    if not isinstance(m, ACTION_TYPES):
        raise SuruError(f"「並行開始する」の「を」は動作でなければなりません(「{format_value(m)}」が渡されました)", line)

    def perform(it2: "Interpreter") -> Any:
        box: dict = {}

        def run() -> None:
            try:
                box["value"] = it2.perform(m)
            except SuruError as e:  # このスレッドだけが終わる。文はその場で書く(1回の write でほかの行と混ざらないように)
                sys.stderr.write(f"エラー: {e}\n")
                sys.stderr.flush()
                box["error"] = True
            except RecursionError:
                sys.stderr.write("エラー: 再帰が深すぎます\n")
                sys.stderr.flush()
                box["error"] = True
            with _Sched.cv:
                box["done"] = True

        sys.stdout.flush()
        _start_thread(run)

        def join(it3: "Interpreter") -> Any:
            with _Sched.cv:
                _sched_wait(lambda: "done" in box, line)
            if "error" in box:
                raise SuruError("並行開始した動作はエラーで終わりました", line)
            return box["value"]

        # 動作の結果を動作にすると続けて行われてしまうので、「スレッド」の組(lib/スレッド.suru)で包む
        return Record(THREAD_CTOR, THREAD_NAME, (THREAD_FIELD,), (Action("合流する", join),))

    return Action("並行開始する", perform)


THREAD_CTOR, THREAD_FIELD = "スレッド", "中身"
CHAN_CTOR = "通路"


def _thread_join(it: "Interpreter", a: dict, line: int) -> Any:
    t = a[WO]
    if not (isinstance(t, Record) and t.ctor == THREAD_CTOR):
        raise SuruError(f"「合流する」の「を」はスレッドでなければなりません(「{format_value(t)}」が渡されました)", line)
    return t.values[0]


def _pmap(it: "Interpreter", a: dict, line: int) -> Any:
    # 純粋な関数なので、順に計算しても結果は同じ(インタプリタは GIL で並列にならないので分けない)
    return tuple(it.apply(a["で"], [x], line) for x in need_list(a[WO], "「並列写像する」の「を」", line))


def _ncpu(it: "Interpreter", a: dict, line: int) -> Any:
    return Action("コア数取得する", lambda it2: os.cpu_count() or 1)


class _Chan:
    """通路の中身(プロセスの中の列)。パイプなど別の種類も、同じ send・take・close の口で足す。
    状態は _Sched.cv を持って変える"""

    def __init__(self, cap: int) -> None:
        import collections
        self.cap, self.size = cap, max(cap, 1)
        self.items: Any = collections.deque()
        self.closed = False
        self.sent = self.taken = 0

    def __str__(self) -> str:
        return "<通路>"

    def send(self, x: Any, line: int) -> Any:
        with _Sched.cv:
            if self.closed:
                raise SuruError("閉じた通路には送れません", line)
            _sched_wait(lambda: self.closed or (len(self.items) < self.size and (self.cap > 0 or not self.items)), line)
            if self.closed:
                raise SuruError("閉じた通路には送れません", line)
            self.items.append(x)
            self.sent += 1
            my = self.sent
            _Sched.cv.notify_all()
            if self.cap == 0:  # 受け取られるまで待つ
                _sched_wait(lambda: self.taken >= my, line)
        return x

    def take(self, line: int) -> tuple:
        """(値があったか, 値)。閉じていて空なら (False, None)"""
        with _Sched.cv:
            _sched_wait(lambda: bool(self.items) or self.closed, line)
            if not self.items:
                return False, None
            x = self.items.popleft()
            self.taken += 1
            _Sched.cv.notify_all()
            return True, x

    def close(self) -> None:
        with _Sched.cv:
            self.closed = True
            _Sched.cv.notify_all()


class PipeChan:
    """パイプの通路: fork したプロセスどうしで値を渡す。値は直列化して、長さ(4 バイト)を前に付けて書く。
    1つのプロセスでは向きは1つ: 初めて送ったら読む口を、初めて受け取ったら書く口を閉じる
    (書く口がすべて閉じると、受け取る側は「閉じた」と分かる)。runtime/suru_rt.c と同じ"""

    def __init__(self, it: "Interpreter", path: "str | None" = None) -> None:
        self.it = it
        self.path = path
        # 名前つきの通路(FIFO)は、初めて送る・受け取るときに開く(-2 はまだ開いていない口)
        self.r, self.w = (-2, -2) if path is not None else os.pipe()
        self.closed = False

    def __str__(self) -> str:
        return "<通路>"

    def _close(self, which: str) -> None:
        fd = getattr(self, which)
        if fd >= 0:
            os.close(fd)
        setattr(self, which, -1)

    def _open_end(self, which: str, other: str, flags: int, line: int) -> None:
        """まだ開いていない口を開き(相手が開くまで待つ)、もう一方の口は使わないことにする"""
        if self.path is None:
            self._close(other)
            return
        if getattr(self, other) == -2:
            setattr(self, other, -1)
        if getattr(self, which) != -2:
            return
        try:
            setattr(self, which, os.open(self.path, flags))
        except OSError as e:
            raise SuruError(f"名前つきの通路『{self.path}』を開けませんでした({e.strerror})", line) from None

    def send(self, x: Any, line: int) -> Any:
        if self.closed or self.w == -1:
            raise SuruError("閉じた通路には送れません", line)
        self._open_end("w", "r", os.O_WRONLY, line)
        d = serialize(x, line)
        data = len(d).to_bytes(4, "little") + d
        # 名前つきなら書く人が何人もいるので、1つの値を書き終えるまでほかの人を待たせる
        if self.path is not None:
            _lock_fd(self.w, True)
        try:
            while data:
                data = data[os.write(self.w, data):]
        except BrokenPipeError:
            raise SuruError("受け取る相手がいないので、通路に送れません", line) from None
        except OSError as e:
            raise SuruError(f"通路に送れませんでした({e.strerror})", line) from None
        finally:
            if self.path is not None:
                _lock_fd(self.w, False)
        return x

    def _read(self, n: int, line: int) -> bytes:
        out = b""
        while len(out) < n:
            try:
                k = os.read(self.r, n - len(out))
            except OSError as e:
                raise SuruError(f"通路から受け取れませんでした({e.strerror})", line) from None
            if not k:
                break
            out += k
        return out

    def take(self, line: int) -> tuple:
        if self.r == -1:
            raise SuruError("この通路から受け取れません(このプロセスはこの通路に送っています)", line)
        self._open_end("r", "w", os.O_RDONLY, line)
        h = self._read(4, line)
        if not h:
            return False, None
        if len(h) < 4:
            raise SuruError("通路の値が途中で切れています", line)
        n = int.from_bytes(h, "little")
        d = self._read(n, line)
        if len(d) < n:
            raise SuruError("通路の値が途中で切れています", line)
        return True, deserialize(self.it, d, line)

    def close(self) -> None:
        self._close("w")
        self.closed = True


def _fifo_chan(it: "Interpreter", p: Any, create: bool, line: int) -> Any:
    """名前つきの通路(FIFO)。作成なら、なければ作る。runtime/suru_rt.c の fifo_new・fifo_open と同じ"""
    name = "名前つき通路作成する" if create else "名前つき通路接続する"
    if not isinstance(p, str):
        raise SuruError(f"「{name}」の「を」は文字列でなければなりません(「{format_value(p)}」が渡されました)", line)
    try:
        st = os.stat(p)
    except OSError as e:
        if not create:
            raise SuruError(f"名前つきの通路『{p}』に接続できませんでした({e.strerror})", line) from None
        try:
            os.mkfifo(p, 0o600)
        except OSError as e2:
            raise SuruError(f"名前つきの通路『{p}』を作れませんでした({e2.strerror})", line) from None
    else:
        if not stat.S_ISFIFO(st.st_mode):
            if create:
                raise SuruError(f"『{p}』はすでにあり、名前つきの通路ではありません", line)
            raise SuruError(f"『{p}』は名前つきの通路ではありません", line)
    return Record(CHAN_CTOR, CHAN_CTOR, (THREAD_FIELD,), (PipeChan(it, p),))


def _fifo_del(p: Any, line: int) -> int:
    if not isinstance(p, str):
        raise SuruError(f"「名前つき通路削除する」の「を」は文字列でなければなりません(「{format_value(p)}」が渡されました)", line)
    try:
        os.unlink(p)
    except OSError as e:
        raise SuruError(f"名前つきの通路『{p}』を消せませんでした({e.strerror})", line) from None
    return 0


def need_chan(v: Any, what: str, line: int) -> _Chan:
    if not (isinstance(v, Record) and v.ctor == CHAN_CTOR and isinstance(v.values[0], (_Chan, PipeChan))):
        raise SuruError(f"{what}は通路でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v.values[0]


def _chan_new(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        cap = need_num(a["で"], line)
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 0:
            raise SuruError(f"「{format_value(a['で'])}」は通路の容量ではありません(0 以上の整数)", line)
        return Record(CHAN_CTOR, CHAN_CTOR, (THREAD_FIELD,), (_Chan(cap),))
    return Action("通路作成する", perform)


def _chan_recv(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        ok, x = need_chan(a["から"], "「通路受信する」の「から」", line).take(line)
        if not ok:
            raise SuruError("通路は閉じていて、もう値がありません", line)
        return x
    return Action("通路受信する", perform)


def _chan_close(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        need_chan(a[WO], "「通路閉鎖する」の「を」", line).close()
        return a[WO]
    return Action("通路閉鎖する", perform)


def _chan_each(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        c = need_chan(a[WO], "「通路処理する」の「を」", line)
        k = 0
        while True:
            ok, x = c.take(line)
            if not ok:
                return k
            it2.perform(it2.apply(a["で"], [x], line))
            k += 1
    return Action("通路処理する", perform)


class _Gate:
    """ロック(owner と depth)と枠(free)。状態は _Sched.cv を持って変える"""

    def __init__(self, free: int = 0) -> None:
        self.owner: Any = None
        self.depth = 0
        self.free = free

    def __str__(self) -> str:
        return "<ロック>"


class _Box:
    """箱の中身。箱更新する は lock を持って計算して置きかえる"""

    def __init__(self, v: Any) -> None:
        import threading
        self.v = v
        self.lock = threading.Lock()

    def __str__(self) -> str:
        return "<箱>"


def _handle(ctor: str, obj: Any) -> Record:
    return Record(ctor, ctor, (THREAD_FIELD,), (obj,))


def _need_handle(v: Any, ctor: str, cls: Any, what: str, line: int) -> Any:
    if not (isinstance(v, Record) and v.ctor == ctor and isinstance(v.values[0], cls)):
        raise SuruError(f"{what}は{ctor}でなければなりません(「{format_value(v)}」が渡されました)", line)
    return v.values[0]


def _need_action(v: Any, what: str, line: int) -> None:
    if not isinstance(v, ACTION_TYPES):
        raise SuruError(f"{what}は動作でなければなりません(「{format_value(v)}」が渡されました)", line)


def _guarded(it: "Interpreter", m: Any, enter: Any, leave: Any) -> Any:
    """持っている間だけ m を行う。エラーで抜けても必ず手放す"""
    with _Sched.cv:
        enter()
    try:
        return it.perform(m)
    finally:
        with _Sched.cv:
            leave()
            _Sched.cv.notify_all()


def _locked(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        import threading
        g = _need_handle(a["で"], "ロック", _Gate, "「排他実行する」の「で」", line)
        _need_action(a[WO], "「排他実行する」の「を」", line)
        me = threading.get_ident()

        def enter() -> None:
            _sched_wait(lambda: g.owner is None or g.owner == me, line)
            g.owner = me
            g.depth += 1

        def leave() -> None:
            g.depth -= 1
            if g.depth == 0:
                g.owner = None
        return _guarded(it2, a[WO], enter, leave)
    return Action("排他実行する", perform)


def _slot_new(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        n = need_num(a["で"], line)
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise SuruError(f"「{format_value(a['で'])}」は枠の数ではありません(1 以上の整数)", line)
        return _handle("枠", _Gate(n))
    return Action("枠作成する", perform)


def _slotted(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        g = _need_handle(a["で"], "枠", _Gate, "「枠内実行する」の「で」", line)
        _need_action(a[WO], "「枠内実行する」の「を」", line)

        def enter() -> None:
            _sched_wait(lambda: g.free > 0, line)
            g.free -= 1

        def leave() -> None:
            g.free += 1
        return _guarded(it2, a[WO], enter, leave)
    return Action("枠内実行する", perform)


def _box_update(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        b = _need_handle(a[WO], "箱", _Box, "「箱更新する」の「を」", line)
        with b.lock:  # 純粋な関数なので、持ったまま計算して置きかえる(ほかのスレッドとぶつからない)
            b.v = it2.apply(a["で"], [b.v], line)
            return b.v
    return Action("箱更新する", perform)


def _box_set(it: "Interpreter", a: dict, line: int) -> Any:
    def perform(it2: "Interpreter") -> Any:
        b = _need_handle(a["へ"], "箱", _Box, "「箱書込する」の「へ」", line)
        with b.lock:
            b.v = a[WO]
        return a[WO]
    return Action("箱書込する", perform)


THREAD_PRIMITIVES = [
    Builtin("並行開始する", [(WO, True)], _spawn),
    Builtin("合流する", [(WO, True)], _thread_join),
    Builtin("並列写像する", [(WO, True), ("で", True)], _pmap),
    Builtin("コア数取得する", [], _ncpu),
    Builtin("通路作成する", [("で", True)], _chan_new),
    Builtin("プロセス間通路作成する", [], lambda it, a, line: Action(
        "プロセス間通路作成する", lambda it2: Record(CHAN_CTOR, CHAN_CTOR, (THREAD_FIELD,), (PipeChan(it2),)))),
    Builtin("名前つき通路作成する", [(WO, True)], lambda it, a, line: Action(
        "名前つき通路作成する", lambda it2: _fifo_chan(it2, a[WO], True, line))),
    Builtin("名前つき通路接続する", [(WO, True)], lambda it, a, line: Action(
        "名前つき通路接続する", lambda it2: _fifo_chan(it2, a[WO], False, line))),
    Builtin("名前つき通路削除する", [(WO, True)], lambda it, a, line: Action(
        "名前つき通路削除する", lambda it2: _fifo_del(a[WO], line))),
    Builtin("通路送信する", [(WO, True), ("へ", True)],
            lambda it, a, line: Action("通路送信する", lambda it2: need_chan(a["へ"], "「通路送信する」の「へ」", line).send(a[WO], line))),
    Builtin("通路受信する", [("から", True)], _chan_recv),
    Builtin("通路閉鎖する", [(WO, True)], _chan_close),
    Builtin("通路処理する", [(WO, True), ("で", True)], _chan_each),
    Builtin("ロック作成する", [], lambda it, a, line: Action("ロック作成する", lambda it2: _handle("ロック", _Gate()))),
    Builtin("排他実行する", [("で", True), (WO, True)], _locked),
    Builtin("枠作成する", [("で", True)], _slot_new),
    Builtin("枠内実行する", [("で", True), (WO, True)], _slotted),
    Builtin("箱作成する", [("で", True)], lambda it, a, line: Action("箱作成する", lambda it2: _handle("箱", _Box(a["で"])))),
    Builtin("箱読取する", [(WO, True)],
            lambda it, a, line: Action("箱読取する", lambda it2: _need_handle(a[WO], "箱", _Box, "「箱読取する」の「を」", line).v)),
    Builtin("箱更新する", [(WO, True), ("で", True)], _box_update),
    Builtin("箱書込する", [(WO, True), ("へ", True)], _box_set),
]
