#!/usr/bin/env python3
"""Stand-in for Spotify Soloist in tests: CLI flags, ws.port discovery and the WebSocket API.

Pairing: "logged in" once <data-dir>/session exists; FAKE_PAIR_AFTER seconds after start the fake
creates it, like a user picking the device in the Spotify app. FAKE_EXPIRED=1 exits with code 10.
"""
import argparse, asyncio, base64, hashlib, json, os, signal, struct, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("-n", "--device-name", required=True)
ap.add_argument("-k", "--api-key", required=True)
ap.add_argument("-D", "--data-dir")
ap.add_argument("-C", "--cache-dir")
ap.add_argument("-z", "--cache-size")
ap.add_argument("-w", "--ws")
a = ap.parse_args()
if os.environ.get("FAKE_EXPIRED"):
    print("build expired", file=sys.stderr); sys.exit(10)
if a.api_key == "badkeybadkeybadkey":
    print("error: invalid api key", file=sys.stderr); sys.exit(1)
session = os.path.join(a.data_dir, "session")
pair_after = float(os.environ.get("FAKE_PAIR_AFTER", "0.3"))
started = time.monotonic()
S = {"status": "idle", "volume": 50, "shuffle": False, "repeat": "off", "item": None, "context": None}
clients = set()

def ent(uri, name, **dec):
    return {"uri": uri, "entity_type": uri.split(":")[1], "decorations": {"identity": {"name": name}, **dec}}

def logged(): return os.path.exists(session)

def pb():
    return {"type": "playback_state", "status": S["status"], "item": S["item"], "context": S["context"],
            "position": {"position_ms": 5000, "timestamp_ms": int(time.time() * 1000), "speed": 1.0 if S["status"] == "playing" else 0.0},
            "volume": S["volume"], "is_active": True, "options": {"shuffle": S["shuffle"], "repeat": S["repeat"]}}

def frame(o):
    b = json.dumps(o).encode(); n = len(b)
    head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big") if n < 65536 else bytes([127]) + n.to_bytes(8, "big"))
    return head + b

async def send(w, o):
    try: w.write(frame(o)); await w.drain()
    except Exception: clients.discard(w)

async def broadcast(o):
    for w in list(clients): await send(w, o)

async def read_frame(r):
    b0, b1 = await r.readexactly(2)
    n = b1 & 0x7F
    if n == 126: n = struct.unpack(">H", await r.readexactly(2))[0]
    elif n == 127: n = struct.unpack(">Q", await r.readexactly(8))[0]
    key = await r.readexactly(4)
    data = bytes(c ^ key[i % 4] for i, c in enumerate(await r.readexactly(n)))
    return b0 & 0x0F, data

async def handle(r, w):
    head = (await r.readuntil(b"\r\n\r\n")).decode()
    h = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in head.split("\r\n")[1:] if x)}
    acc = base64.b64encode(hashlib.sha1((h["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    w.write(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode())
    await w.drain(); clients.add(w)
    await send(w, {"type": "auth_state", "logged_in": logged(), "is_active": logged(), "device_name": a.device_name})
    if logged(): await send(w, pb())
    try:
        while True:
            op, data = await read_frame(r)
            if op == 8: break
            if op != 1: continue
            m = json.loads(data); c = m.get("command")
            if c == "get_state":
                await send(w, pb()) if logged() else await send(w, {"type": "error", "message": "not logged in"}); continue
            if not logged():
                await send(w, {"type": "error", "message": "not logged in"}); continue
            await send(w, {"type": "command_result", "command": c})
            if c == "play":
                if m.get("uri"):
                    if m["uri"].startswith("spotify:bad"):
                        await send(w, {"type": "error", "message": "unplayable uri"}); continue
                    S["context"] = ent(m["uri"], "Mix")
                    S["item"] = ent("spotify:track:t1", "Song", creators=[ent("spotify:artist:a", "Artist")],
                                    parent={"entity": ent("spotify:album:b", "Album", visual_identity={"cover": [{"url": "https://i/c.jpg", "size": "default"}]})},
                                    playback={"duration_ms": 200000})
                    await broadcast({"type": "track_changed", "item": S["item"]})
                    await broadcast({"type": "context_changed", "context": S["context"]})
                S["status"] = "playing"; await broadcast({"type": "playback_changed", "status": "playing"})
            elif c == "pause":
                S["status"] = "paused"; await broadcast({"type": "playback_changed", "status": "paused"})
            elif c == "set_volume":
                S["volume"] = m["volume"]; await broadcast({"type": "volume_changed", "volume": m["volume"]})
            elif c == "set_shuffle":
                S["shuffle"] = m["enabled"]; await broadcast({"type": "options_changed", "options": {"shuffle": S["shuffle"], "repeat": S["repeat"]}})
            elif c in ("set_repeat_track", "set_repeat_context"):
                if m["enabled"]: S["repeat"] = "track" if c == "set_repeat_track" else "context"
                elif S["repeat"] == ("track" if c == "set_repeat_track" else "context"): S["repeat"] = "off"
                await broadcast({"type": "options_changed", "options": {"shuffle": S["shuffle"], "repeat": S["repeat"]}})
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        clients.discard(w)

async def pairer():
    while not logged():
        await asyncio.sleep(0.05)
        if time.monotonic() - started > pair_after:
            open(session, "w").write("ok")
            await broadcast({"type": "auth_state", "logged_in": True, "is_active": True, "device_name": a.device_name})

async def main():
    os.makedirs(a.data_dir, exist_ok=True)
    host, port = a.ws.rsplit(":", 1)
    srv = await asyncio.start_server(handle, host, int(port))
    real = srv.sockets[0].getsockname()[1]
    open(os.path.join(a.data_dir, "ws.port"), "w").write(str(real))
    loop = asyncio.get_running_loop(); stop = loop.create_future()
    loop.add_signal_handler(signal.SIGTERM, lambda: stop.done() or stop.set_result(None))
    asyncio.create_task(pairer())
    async with srv:
        await stop
    os.remove(os.path.join(a.data_dir, "ws.port"))

asyncio.run(main())
