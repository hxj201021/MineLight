"""服务器列表（servers.dat）读写 + 局域网世界扫描。

servers.dat 是 gzip 压缩的 NBT：根是一个 compound，里面 "servers" 是一条 compound 列表，
每条有 name / ip / icon（可选）/ acceptTextures。
"""

from __future__ import annotations

import gzip
import os
import socket
import struct
import time

TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12

LAN_GROUP = "224.0.2.60"
LAN_PORT = 4445


def servers_path(game_dir: str) -> str:
    return os.path.join(game_dir, "servers.dat")


# ------------------------------------------------------------------ NBT 读
def _read_string(blob: bytes, offset: int) -> tuple[str, int]:
    length = int.from_bytes(blob[offset:offset + 2], "big", signed=False)
    offset += 2
    return blob[offset:offset + length].decode("utf-8", "replace"), offset + length


def _read_value(blob: bytes, offset: int, tag: int):
    if tag == TAG_BYTE:
        return blob[offset], offset + 1
    if tag == TAG_SHORT:
        return int.from_bytes(blob[offset:offset + 2], "big", signed=True), offset + 2
    if tag == TAG_INT:
        return int.from_bytes(blob[offset:offset + 4], "big", signed=True), offset + 4
    if tag == TAG_LONG:
        return int.from_bytes(blob[offset:offset + 8], "big", signed=True), offset + 8
    if tag in (TAG_FLOAT, TAG_DOUBLE):
        size = 4 if tag == TAG_FLOAT else 8
        return 0.0, offset + size
    if tag == TAG_BYTE_ARRAY:
        length = int.from_bytes(blob[offset:offset + 4], "big", signed=True)
        offset += 4
        return blob[offset:offset + max(0, length)], offset + max(0, length)
    if tag == TAG_STRING:
        return _read_string(blob, offset)
    if tag == TAG_LIST:
        item_type = blob[offset]
        length = int.from_bytes(blob[offset + 1:offset + 5], "big", signed=True)
        offset += 5
        values = []
        for _ in range(max(0, length)):
            value, offset = _read_value(blob, offset, item_type)
            values.append(value)
        return values, offset
    if tag == TAG_COMPOUND:
        result = {}
        while True:
            child_type = blob[offset]
            offset += 1
            if child_type == TAG_END:
                return result, offset
            name, offset = _read_string(blob, offset)
            value, offset = _read_value(blob, offset, child_type)
            result[name] = value
    if tag in (TAG_INT_ARRAY, TAG_LONG_ARRAY):
        length = int.from_bytes(blob[offset:offset + 4], "big", signed=True)
        unit = 4 if tag == TAG_INT_ARRAY else 8
        return None, offset + 4 + unit * max(0, length)
    return None, offset


def _read_file(path: str) -> list[dict]:
    try:
        with gzip.open(path, "rb") as handle:
            blob = handle.read()
    except (OSError, EOFError):
        return []
    try:
        offset = 1  # 根 tag 类型，必然是 TAG_COMPOUND
        _root_name, offset = _read_string(blob, offset)
        root, _ = _read_value(blob, offset, TAG_COMPOUND)
    except (IndexError, ValueError):
        return []
    raw = root.get("servers") or []
    items: list[dict] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or ""
        ip = entry.get("ip") or ""
        if not isinstance(ip, str) or not ip:
            continue
        pieces = ip.rsplit(":", 1)
        host, port = (pieces[0], pieces[1]) if len(pieces) == 2 and pieces[1].isdigit() \
            else (ip, "25565")
        items.append({"name": name if isinstance(name, str) and name else host,
                      "ip": ip, "host": host, "port": port})
    return items


# ------------------------------------------------------------------ NBT 写
def _w_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def _w_compound(name: str, payload: bytes) -> bytes:
    return bytes([TAG_COMPOUND]) + _w_string(name) + payload + b"\x00"


def _w_string_tag(name: str, value: str) -> bytes:
    return bytes([TAG_STRING]) + _w_string(name) + _w_string(value)


def _w_byte_tag(name: str, value: int) -> bytes:
    return bytes([TAG_BYTE]) + _w_string(name) + bytes([value & 0xFF])


def _write_file(path: str, items: list[dict]) -> None:
    # 列表里的 compound 元素只有「内容 + 结束标记」，不带类型字节和名字
    entries = b""
    for item in items:
        entries += (_w_string_tag("name", item.get("name", ""))
                    + _w_string_tag("ip", item["ip"])
                    + _w_byte_tag("acceptTextures", 1)
                    + b"\x00")
    list_tag = (bytes([TAG_LIST]) + _w_string("servers")
                + bytes([TAG_COMPOUND]) + struct.pack(">i", len(items)) + entries)
    body = _w_compound("", list_tag)
    temp = path + ".tmp"
    with gzip.open(temp, "wb") as handle:
        handle.write(body)
    os.replace(temp, path)


# ------------------------------------------------------------------ 对外接口
def load(game_dir: str) -> list[dict]:
    return _read_file(servers_path(game_dir))


def save(game_dir: str, items: list[dict]) -> None:
    os.makedirs(game_dir, exist_ok=True)
    _write_file(servers_path(game_dir), items)


def add(game_dir: str, name: str, ip: str) -> list[dict]:
    items = load(game_dir)
    host, port = parse_address(ip)
    items.append({"name": name.strip() or host, "ip": f"{host}:{port}",
                  "host": host, "port": port})
    save(game_dir, items)
    return items


def remove(game_dir: str, index: int) -> list[dict]:
    items = load(game_dir)
    if 0 <= index < len(items):
        items.pop(index)
        save(game_dir, items)
    return items


def parse_address(text: str) -> tuple[str, str]:
    text = (text or "").strip()
    for prefix in ("minecraft://", "http://", "https://"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    text = text.rstrip("/")
    if ":" in text and text.count(":") == 1:
        host, port = text.split(":", 1)
        return host, port if port.isdigit() else "25565"
    return text, "25565"


def ping(host: str, port: str, timeout: float = 1.6) -> dict:
    """Minecraft 服务器列表 ping（1.7+ 协议），返回在线人数 / MOTD / 延迟。"""
    started = time.time()
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
    except (OSError, ValueError) as error:
        return {"online": False, "error": str(error), "latency": 0}
    try:
        with sock:
            sock.settimeout(timeout)
            handshake = _pack_varint(0) + _pack_varint(47)          # protocol
            handshake += _pack_string(host) + struct.pack(">H", int(port))
            handshake += _pack_varint(1)                            # status
            sock.sendall(_pack_varint(len(handshake)) + handshake)
            sock.sendall(_pack_varint(1) + _pack_varint(0))
            _read_varint(sock)                                       # 包长度
            _read_varint(sock)                                       # packet id
            payload = _recv_string(sock)
        import json

        data = json.loads(payload)
        players = data.get("players") or {}
        version = data.get("version") or {}
        desc = data.get("description")
        if isinstance(desc, dict):
            desc = desc.get("text") or ""
        return {
            "online": True,
            "motd": _strip_codes(str(desc or ""))[:120],
            "players": f"{players.get('online', 0)}/{players.get('max', 0)}",
            "version": str(version.get("name") or ""),
            "latency": int((time.time() - started) * 1000),
        }
    except (OSError, ValueError, struct.error):
        return {"online": False, "error": "没有响应", "latency": 0}


def _pack_varint(value: int) -> bytes:
    value &= 0xFFFFFFFF
    out = b""
    while True:
        temp = value & 0x7F
        value >>= 7
        if value:
            out += bytes([temp | 0x80])
        else:
            out += bytes([temp])
            return out


def _pack_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return _pack_varint(len(raw)) + raw


def _read_varint(sock) -> int:
    value = 0
    for shift in range(0, 35, 7):
        chunk = sock.recv(1)
        if not chunk:
            raise ValueError("连接被关闭")
        byte = chunk[0]
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value
    raise ValueError("varint 太长")


def _recv_string(sock) -> str:
    length = _read_varint(sock)
    data = b""
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise ValueError("连接被关闭")
        data += chunk
    return data.decode("utf-8", "replace")


def _strip_codes(text: str) -> str:
    out, skip = [], False
    for char in text:
        if skip:
            skip = False
            continue
        if char == "\u00a7":
            skip = True
            continue
        out.append(char)
    return "".join(out).strip()


# ------------------------------------------------------------------ 局域网扫描
def scan_lan(duration: float = 3.0, on_found=None) -> list[dict]:
    """监听 Minecraft 的局域网广播（224.0.2.60:4445），返回扫到的世界列表。"""
    found: dict[str, dict] = {}
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", LAN_PORT))
        member = socket.inet_aton(LAN_GROUP) + socket.inet_aton("0.0.0.0")
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member)
        sock.settimeout(0.4)
        deadline = time.time() + duration
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", "replace")
            motd = _between(text, "[MOTD]", "[/MOTD]") or "未命名世界"
            port = _between(text, "[AD]", "[/AD]") or "25565"
            host = addr[0]
            key = f"{host}:{port}"
            if key in found:
                continue
            item = {"name": _strip_codes(motd), "host": host, "port": port,
                    "ip": key, "from": key}
            found[key] = item
            if on_found:
                try:
                    on_found(item)
                except Exception:  # noqa: BLE001
                    pass
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return list(found.values())


def _between(text: str, start: str, end: str) -> str:
    left = text.find(start)
    if left < 0:
        return ""
    left += len(start)
    right = text.find(end, left)
    if right < 0:
        return ""
    return text[left:right]
