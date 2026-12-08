# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 sugarsweetrobotics
"""組み込み関数: 「通信」の中で使えるもの(TCP・UDP)"""
from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from ..errors import SuruError
from ..lexer import WO
from ..values import Action, Builtin, Record, need_num, format_value
from .std import need_bytes, need_str

if TYPE_CHECKING:  # 注釈にだけ使う名前
    from ..interp import Interpreter


# --- 通信(「通信」を読み込んだときだけ使える)。待受口と接続は番号で表す -----------

NET_TIMEOUT = 5  # 接続の受信・送信を待つ秒数(超えると「通信に失敗しました」)


class _Net:
    """インタプリタごとの、開いている待受口と接続(番号 → ソケット)"""

    def __init__(self) -> None:
        self.socks: dict = {}
        self.files: dict = {}  # 接続の読み込み用(行で読むため)
        self.raw: set = set()  # 記述子取得する で C に渡した接続(待つ時間は OS の設定で決める)
        self.next = 1

    def add(self, sock: Any) -> int:
        n, self.next = self.next, self.next + 1
        self.socks[n] = sock
        return n

    def get(self, v: Any, what: str, line: int) -> Any:
        sock = self.socks.get(v) if isinstance(v, int) and not isinstance(v, bool) else None
        if sock is None:
            raise SuruError(f"「{format_value(v)}」は開いている{what}ではありません", line)
        return sock

    def reader(self, v: Any, line: int) -> Any:
        sock = self.get(v, "接続", line)
        if v not in self.files:
            self.files[v] = sock.makefile("rb")
        return self.files[v]

    def read(self, v: Any, line: int, how: Any) -> Any:
        """読み込み用で読む。時間切れになった読み込み用はもう読めないので、次は作り直す"""
        sys.stdout.flush()  # 待つ前に、それまでの表示を出しておく(コンパイルしたものと同じ)
        try:
            return how(self.reader(v, line))
        except TimeoutError:
            f = self.files.pop(v, None)
            if f is not None:
                f.close()
            raise


def _net(it: "Interpreter") -> _Net:
    net = getattr(it, "_net", None)
    if net is None:
        net = it._net = _Net()
    return net


def _net_action(name: str, run: Any) -> Any:
    """通信の動作。OS のエラーは「通信に失敗しました」の実行時エラーにする"""
    def fn(it: "Interpreter", a: dict, line: int) -> Any:
        def perform(it2: "Interpreter") -> Any:
            try:
                return run(_net(it2), a, line)
            except TimeoutError:  # 待機時間設定する・期限付き接続する の時間切れ(OS によらず同じ文に)
                raise SuruError(f"「{name}」で通信に失敗しました(時間切れ)", line) from None
            except OSError as e:
                raise SuruError(f"「{name}」で通信に失敗しました({e.strerror or e})", line) from None
        return Action(name, perform)
    return fn


def _bind_addr(name: str, a: dict, line: int) -> tuple:
    """「ポート を アドレス に 待受開始する」の、アドレスの種類と待ち受けるアドレス(「に」がなければ 0.0.0.0。IPv6 のアドレスなら IPv6)"""
    import socket
    port = need_num(a[WO], line)
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise SuruError(f"「{format_value(a[WO])}」はポートの番号ではありません", line)
    if "に" not in a:
        return socket.AF_INET, ("0.0.0.0", port)
    host = need_str(a["に"], f"「{name}」の「に」", line)
    try:
        found = socket.getaddrinfo(host, port, socket.AF_UNSPEC, 0, 0, socket.AI_PASSIVE)
    except socket.gaierror as e:
        raise SuruError(f"「{name}」で通信に失敗しました({e.strerror or e})", line) from None
    pick = next((r for r in found if r[0] == socket.AF_INET), found[0])  # 名前なら IPv4 を先に(今までどおり)
    return pick[0], pick[4]


def _listen(net: _Net, a: dict, line: int) -> int:
    import socket
    family, addr = _bind_addr("待受開始する", a, line)
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(addr)
    except OSError:
        sock.close()
        raise
    sock.listen(16)
    return net.add(sock)


def _connect(net: _Net, a: dict, line: int, name: str = "接続する") -> int:
    import socket
    host = need_str(a["に"], "「接続する」の「に」", line)
    port = need_num(a["で"], line)
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise SuruError(f"「{format_value(a['で'])}」はポートの番号ではありません", line)
    limit = None  # 期限付き接続する の秒
    if WO in a:
        limit = need_num(a[WO], line)
        if isinstance(limit, bool) or not limit > 0:
            raise SuruError(f"「{format_value(a[WO])}」は待つ秒数ではありません(0 より大きい数です)", line)
    try:
        sock = socket.create_connection((host, port), timeout=limit)
    except socket.gaierror as e:
        raise SuruError(f"「{name}」で通信に失敗しました({e.strerror or e})", line) from None
    sock.settimeout(None)
    # 応答を待つ時間は区切らない(LLM のように最初の応答まで長くかかる相手もいるため)
    return net.add(sock)


def _accept(net: _Net, a: dict, line: int) -> int:
    sys.stdout.flush()  # 待つ前に、それまでの表示を出しておく(コンパイルしたものと同じ)
    conn, _ = net.get(a["から"], "待受口", line).accept()
    conn.settimeout(NET_TIMEOUT)  # 何も送ってこない相手で止まらないように
    return net.add(conn)


def _recv_line(net: _Net, a: dict, line: int) -> str:
    # 行の終わりの改行も含めて返す。相手が閉じていれば空の文字列
    return net.read(a["から"], line, lambda f: f.readline(65536)).decode("utf-8", "replace")


def _recv(net: _Net, a: dict, line: int) -> str:
    n = need_num(a[WO], line)
    if not isinstance(n, int) or n < 0:
        raise SuruError(f"「{format_value(a[WO])}」は受信するバイト数ではありません", line)
    return net.read(a["から"], line, lambda f: f.read(n)).decode("utf-8", "replace")


def _recv_bytes(net: _Net, a: dict, line: int) -> bytes:
    """「接続 から n を バイト列受信する」: n バイトまでをバイト列のまま(文字の途中で切れても壊さない)"""
    n = need_num(a[WO], line)
    if not isinstance(n, int) or n < 0:
        raise SuruError(f"「{format_value(a[WO])}」は受信するバイト数ではありません", line)
    return net.read(a["から"], line, lambda f: f.read(n))


def _send(net: _Net, a: dict, line: int) -> int:
    data = need_str(a[WO], "「送信する」の「を」", line).encode("utf-8")
    net.get(a["へ"], "接続", line).sendall(data)
    return len(data)


def _send_bytes(net: _Net, a: dict, line: int) -> int:
    data = need_bytes(a[WO], "「バイト列送信する」の「を」", line)
    net.get(a["へ"], "接続", line).sendall(data)
    return len(data)


def _set_timeout(net: _Net, a: dict, line: int) -> int:
    """「接続 を 秒 で 待機時間設定する」: 受信・送信を待つ秒数(0 なら待ち続ける)"""
    sec = need_num(a["で"], line)
    if isinstance(sec, bool) or sec < 0:
        raise SuruError(f"「{format_value(a['で'])}」は待つ秒数ではありません(0 以上の数です)", line)
    sock = net.get(a[WO], "接続", line)
    if a[WO] in net.raw:
        _os_timeout(sock, sec)
    else:
        sock.settimeout(sec if sec > 0 else None)
    return a[WO]


def _close(net: _Net, a: dict, line: int) -> int:
    v = a[WO]
    sock = net.get(v, "待受口か接続", line)
    f = net.files.pop(v, None)
    net.raw.discard(v)
    if f is not None:
        f.close()
    sock.close()
    del net.socks[v]
    return v


def _udp_open(net: _Net, a: dict, line: int) -> int:
    """「ポート を UDP開始する」: 0.0.0.0(「に」があればそのアドレス)のそのポートで受け取る UDP の口(0 なら OS が選ぶ)"""
    import socket
    family, addr = _bind_addr("UDP開始する", a, line)
    sock = socket.socket(family, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(addr)
    except OSError:
        sock.close()
        raise
    return net.add(sock)


def _udp_send(net: _Net, a: dict, line: int) -> int:
    """「バイト列 を 口 から ホスト に ポート で UDPバイト列送信する」: 1つの便りとして送る"""
    import socket
    data = need_bytes(a[WO], "「UDPバイト列送信する」の「を」", line)
    sock = net.get(a["から"], "UDPの口", line)
    host = need_str(a["に"], "「UDPバイト列送信する」の「に」", line)
    port = need_num(a["で"], line)
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise SuruError(f"「{format_value(a['で'])}」はポートの番号ではありません", line)
    try:
        addr = socket.getaddrinfo(host, port, sock.family, socket.SOCK_DGRAM)[0][4]  # 口と同じ種類のアドレス
    except socket.gaierror as e:
        raise SuruError(f"「UDPバイト列送信する」で通信に失敗しました({e.strerror or e})", line) from None
    return sock.sendto(data, addr)


def _udp_recv(net: _Net, a: dict, line: int) -> Record:
    """「口 から UDPバイト列受信する」: 次の便りを1つ丸ごと(中身はバイト列)。送り主の IP アドレスとポートも"""
    sys.stdout.flush()  # 待つ前に、それまでの表示を出しておく(コンパイルしたものと同じ)
    data, addr = net.get(a["から"], "UDPの口", line).recvfrom(65536)
    return Record("UDP便", "UDP便", ("中身", "送り主", "ポート"), (data, addr[0], addr[1]))


def _sock_fd(net: _Net, a: dict, line: int) -> int:
    """「接続 を 記述子取得する」: OS のソケットの番号(OpenSSL などの C の関数に渡す)"""
    sock = net.get(a[WO], "接続", line)
    net.raw.add(a[WO])
    return sock.fileno()


def _os_timeout(sock: Any, sec: float) -> None:
    """C が読み書きするソケットは、ブロックするまま OS に待つ時間を決めさせる(コンパイルしたものと同じ)"""
    import socket
    import struct
    sock.settimeout(None)
    if sys.platform == "win32":
        v = struct.pack("I", int(sec * 1000))
    else:
        v = struct.pack("ll", int(sec), int((sec - int(sec)) * 1e6))
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, v)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, v)


def _local_port(net: _Net, a: dict, line: int) -> int:
    """「口 を ポート取得する」: 待受口・接続・UDP の口の、こちらのポート(0 で開いたときに OS が選んだもの)"""
    return net.get(a[WO], "待受口か接続かUDPの口", line).getsockname()[1]


def _peer_addr(net: _Net, a: dict, line: int) -> str:
    """「接続 を 相手アドレス取得する」: つながっている相手の IP アドレス"""
    return net.get(a[WO], "接続", line).getpeername()[0]


def _peer_port(net: _Net, a: dict, line: int) -> int:
    """「接続 を 相手ポート取得する」: つながっている相手のポート"""
    return net.get(a[WO], "接続", line).getpeername()[1]


def _broadcast(net: _Net, a: dict, line: int) -> int:
    """「口 を ブロードキャスト許可する」: 255.255.255.255 などへ送れるようにする"""
    import socket
    net.get(a[WO], "UDPの口", line).setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    return a[WO]


def _multicast(join: bool) -> Any:
    """「口 を アドレス に マルチキャスト参加する」「口 を アドレス から マルチキャスト離脱する」"""
    def run(net: _Net, a: dict, line: int) -> int:
        import ipaddress
        import socket
        import struct
        name, part = ("マルチキャスト参加する", "に") if join else ("マルチキャスト離脱する", "から")
        sock = net.get(a[WO], "UDPの口", line)
        text = need_str(a[part], f"「{name}」の「{part}」", line)
        try:
            group = ipaddress.ip_address(text)
        except ValueError:
            group = None
        if group is None or not group.is_multicast:
            raise SuruError(f"「{text}」はマルチキャストのアドレスではありません(IPv4 は 224.0.0.0〜239.255.255.255、IPv6 は ff で始まる)", line)
        if group.version == 4:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP if join else socket.IP_DROP_MEMBERSHIP,
                            group.packed + socket.inet_aton("0.0.0.0"))
        else:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP if join else socket.IPV6_LEAVE_GROUP,
                            group.packed + struct.pack("@I", 0))
        return a[WO]
    return run


NET_PRIMITIVES = [
    Builtin("待受開始する", [(WO, True), ("に", False)], _net_action("待受開始する", _listen)),
    Builtin("接続受付する", [("から", True)], _net_action("接続受付する", _accept)),
    Builtin("接続する", [("に", True), ("で", True)], _net_action("接続する", _connect)),
    Builtin("期限付き接続する", [("に", True), ("で", True), (WO, True)],
            _net_action("期限付き接続する", lambda net, a, line: _connect(net, a, line, "期限付き接続する"))),
    Builtin("行受信する", [("から", True)], _net_action("行受信する", _recv_line)),
    Builtin("受信する", [("から", True), (WO, True)], _net_action("受信する", _recv)),
    Builtin("バイト列受信する", [("から", True), (WO, True)], _net_action("バイト列受信する", _recv_bytes)),
    Builtin("送信する", [(WO, True), ("へ", True)], _net_action("送信する", _send)),
    Builtin("バイト列送信する", [(WO, True), ("へ", True)], _net_action("バイト列送信する", _send_bytes)),
    Builtin("切断する", [(WO, True)], _net_action("切断する", _close)),
    Builtin("待機時間設定する", [(WO, True), ("で", True)], _net_action("待機時間設定する", _set_timeout)),
    Builtin("UDP開始する", [(WO, True), ("に", False)], _net_action("UDP開始する", _udp_open)),
    Builtin("UDPバイト列送信する", [(WO, True), ("から", True), ("に", True), ("で", True)], _net_action("UDPバイト列送信する", _udp_send)),
    Builtin("UDPバイト列受信する", [("から", True)], _net_action("UDPバイト列受信する", _udp_recv)),
    Builtin("ポート取得する", [(WO, True)], _net_action("ポート取得する", _local_port)),
    Builtin("記述子取得する", [(WO, True)], _net_action("記述子取得する", _sock_fd)),
    Builtin("相手アドレス取得する", [(WO, True)], _net_action("相手アドレス取得する", _peer_addr)),
    Builtin("相手ポート取得する", [(WO, True)], _net_action("相手ポート取得する", _peer_port)),
    Builtin("ブロードキャスト許可する", [(WO, True)], _net_action("ブロードキャスト許可する", _broadcast)),
    Builtin("マルチキャスト参加する", [(WO, True), ("に", True)], _net_action("マルチキャスト参加する", _multicast(True))),
    Builtin("マルチキャスト離脱する", [(WO, True), ("から", True)], _net_action("マルチキャスト離脱する", _multicast(False))),
]
