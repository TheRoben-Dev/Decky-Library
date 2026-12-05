#!/usr/bin/env python3
"""Stand-in for go-librespot in tests: the API surface the plugin uses, over real HTTP + WebSocket.

Not signed in: serves a pairing code at /auth/code and "approves" it after FAKE_APPROVE_AFTER s by
writing credentials to state.json, like the real daemon. Signed in: /status, player commands and
/events, which pushes an event on every state change.
"""
import asyncio, base64, hashlib, json, os, re, signal, sys, time

cfg_dir = sys.argv[sys.argv.index("--config_dir") + 1]
cfg = open(os.path.join(cfg_dir, "config.yml")).read()
port = int(re.search(r"^  port: (\d+)$", cfg, re.M).group(1))
state_path = os.path.join(cfg_dir, "state.json")
approve_after = float(os.environ.get("FAKE_APPROVE_AFTER", "0.5"))
started = time.monotonic()
S = {"paused": False, "volume": 60, "shuffle": False}
clients = set()

def signed():
    try:
        return bool(json.load(open(state_path))["credentials"]["data"])
    except Exception:
        return False

def status():
    return {"username": "roben", "device_id": "self123", "device_type": "GAME_CONSOLE",
            "device_name": re.search(r'^device_name: (".*")$', cfg, re.M) and json.loads(re.search(r'^device_name: (".*")$', cfg, re.M).group(1)),
            "context_uri": "spotify:playlist:abc", "context_name": "Mix", "stopped": False, "paused": S["paused"],
            "buffering": False, "volume": S["volume"], "volume_steps": 100, "repeat_context": False,
            "repeat_track": False, "shuffle_context": S["shuffle"],
            "track": {"uri": "spotify:track:t1", "name": "Song", "artist_names": ["Artist"], "album_name": "Album",
                      "album_cover_url": None, "position": 1000, "duration": 200000}}

def frame(text):
    b = text.encode(); n = len(b)
    head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big"))
    return head + b

async def push(kind, data=None):
    for w in list(clients):
        try:
            w.write(frame(json.dumps({"type": kind, "data": data or {}}))); await w.drain()
        except Exception:
            clients.discard(w)

async def handle(reader, writer):
    head = (await reader.readuntil(b"\r\n\r\n")).decode()
    line, *hdrs = head.split("\r\n")
    method, path, _ = line.split(" ")
    h = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in hdrs if x)}
    body = b""
    if int(h.get("content-length", 0)):
        body = await reader.readexactly(int(h["content-length"]))
    if path == "/events":
        acc = base64.b64encode(hashlib.sha1((h["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        writer.write(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode())
        await writer.drain(); clients.add(writer)
        try:
            while await reader.read(1024): pass
        finally:
            clients.discard(writer)
        return
    code, out = 200, None
    data = json.loads(body) if body else {}
    if path == "/auth/code":
        if signed(): code = 204
        else: out = {"url": "https://spotify.com/pair?code=ABCD", "code": "ABCD", "expires_at": "2030-01-01T00:00:00Z"}
    elif not signed(): code = 204
    elif path == "/status": out = status()
    elif path == "/connect/devices": out = {"active_device_id": "self123", "devices": [], "now_playing": None}
    elif path == "/player/pause": S["paused"] = True; S["pauses"] = S.get("pauses", 0) + 1; await push("paused")
    elif path == "/player/playpause": S["paused"] = not S["paused"]; await push("paused" if S["paused"] else "playing")
    elif path == "/player/volume" and method == "POST": S["volume"] = data["volume"]; await push("volume", {"value": data["volume"], "max": 100})
    elif path == "/player/shuffle_context": S["shuffle"] = data["shuffle_context"]; await push("shuffle_context")
    elif path == "/player/play":
        if os.environ.get("FAKE_REFUSE"):
            for _ in range(5):
                await push("playback_error", {"stage": "load", "kind": "unknown", "unplayable": True, "message": "aes key code 1"})
        else:
            await push("metadata", {"uri": "spotify:track:t2", "name": "Next"})
    elif path.startswith("/library/playlists"): out = {"total": 1, "offset": 0, "limit": 200, "items": [{"uri": "spotify:playlist:abc", "name": "Mix", "length": 3, "folder": ["F"]}]}
    elif path.startswith("/library/liked"):
        out = {"items": [{"uri": "spotify:track:t1", "liked": True}]} if method == "GET" else None
    else: code = 404
    payload = json.dumps(out).encode() if out is not None else b""
    reason = {200: "OK", 204: "No Content", 404: "Not Found"}[code]
    writer.write(f"HTTP/1.1 {code} {reason}\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode() + payload)
    await writer.drain(); writer.close()

async def approver():
    while not signed():
        await asyncio.sleep(0.05)
        if time.monotonic() - started > approve_after:
            st = {"device_id": "self123", "credentials": {"username": "roben", "data": "c2VjcmV0"}}
            json.dump(st, open(state_path, "w"))

async def main():
    srv = await asyncio.start_server(handle, "127.0.0.1", port)
    loop = asyncio.get_running_loop()
    stop = loop.create_future()
    loop.add_signal_handler(signal.SIGTERM, lambda: stop.done() or stop.set_result(None))
    asyncio.create_task(approver())
    async with srv:
        await stop

asyncio.run(main())
