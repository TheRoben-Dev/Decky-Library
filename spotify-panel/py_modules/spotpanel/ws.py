"""Minimal asyncio WebSocket client (RFC 6455), just enough for go-librespot's /events.

Standard library only, because Decky's bundled Python has no websocket package. Supports text
messages (including fragmented ones), ping/pong and close. Client frames are masked as the RFC
requires; server frames must not be.
"""
import asyncio
import base64
import hashlib
import json
import os
import struct

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 4 * 1024 * 1024  # a cluster update is a few KB; anything this big is a bug


class WsError(Exception):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def mask(payload: bytes, key: bytes) -> bytes:
    if not payload:
        return payload
    n = len(payload)
    k = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(k, "big")).to_bytes(n, "big")


def encode_frame(opcode: int, payload: bytes = b"", key: bytes | None = None) -> bytes:
    """One final, masked client frame."""
    key = key if key is not None else os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 1 << 16:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + key + mask(payload, key)


class Client:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer

    @classmethod
    async def connect(cls, host: str, port: int, path: str, timeout: float = 5.0) -> "Client":
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        writer.write(req.encode())
        await writer.drain()
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
        except Exception:
            writer.close()
            raise WsError("no handshake response")
        lines = head.decode("latin-1").split("\r\n")
        if " 101 " not in lines[0] + " ":
            writer.close()
            raise WsError(f"handshake refused: {lines[0]}")
        headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:] if l)}
        if headers.get("sec-websocket-accept") != accept_key(key):
            writer.close()
            raise WsError("bad Sec-WebSocket-Accept")
        return cls(reader, writer)

    async def _frame(self):
        b0, b1 = await self.reader.readexactly(2)
        fin, opcode = bool(b0 & 0x80), b0 & 0x0F
        if b1 & 0x80:
            raise WsError("server frame is masked")
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", await self.reader.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", await self.reader.readexactly(8))[0]
        if n > MAX_MESSAGE:
            raise WsError("frame too large")
        return fin, opcode, (await self.reader.readexactly(n) if n else b"")

    async def recv(self) -> str | None:
        """Next text message, or None once the server closes."""
        parts: list[bytes] = []
        while True:
            fin, op, data = await self._frame()
            if op == 0x8:  # close: echo it and stop
                await self._send(0x8, data[:2])
                return None
            if op == 0x9:  # ping
                await self._send(0xA, data)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2, 0x0):
                parts.append(data)
                if sum(len(p) for p in parts) > MAX_MESSAGE:
                    raise WsError("message too large")
                if fin:
                    return b"".join(parts).decode("utf-8", "replace")
                continue
            raise WsError(f"unknown opcode {op}")

    async def recv_json(self):
        while True:
            msg = await self.recv()
            if msg is None:
                return None
            try:
                return json.loads(msg)
            except ValueError:
                continue

    async def _send(self, opcode: int, payload: bytes = b""):
        try:
            self.writer.write(encode_frame(opcode, payload))
            await self.writer.drain()
        except (ConnectionError, RuntimeError):
            pass

    async def close(self):
        try:
            await self._send(0x8, struct.pack(">H", 1000))
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 1)
        except Exception:
            pass
