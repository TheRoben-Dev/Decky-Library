"""Spotify Soloist: Spotify's own headless Connect receiver, which plays the audio.

Soloist may not be redistributed, so the plugin never ships it: on the user's request it
downloads the official build from Spotify's CDN to the runtime dir, and fetches a new one when
Spotify publishes one or the installed build expires (builds stop after 90 days, exit code 10).
It runs as the user with the user's own API key, pairs when the user picks it in the Spotify app
on the same network, and is controlled over its local WebSocket API (127.0.0.1, random port
read from <data-dir>/ws.port). Its events update one state snapshot; nothing polls.
"""
import asyncio
import json
import os
import shutil
import signal
import ssl
import tarfile
import time
import urllib.request

from .ws import Client, WsError

BUILD_URL = "https://soloist-builds.spotifycdn.com/soloist_release_x86_64.tar.gz"
DOWNLOADS_PAGE = "https://developer.spotify.com/documentation/soloist/reference/downloads-and-updates"
KEY_PAGE = "https://developer.spotify.com/dashboard/soloist"
EXIT_EXPIRED = 10
BACKOFF = (2, 5, 15, 30, 60)
UPDATE_CHECK = 12 * 3600       # look for a newer build at most twice a day
REFRESH_AGE = 60 * 86400       # re-download a build this old even if the CDN says nothing changed
CACHE_MB = 300
LOG_CAP = 512 * 1024
MAX_DOWNLOAD = 400 * 1024 * 1024


def child_env(home: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME")}
    uid = os.getuid()
    env["HOME"] = home
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={env['XDG_RUNTIME_DIR']}/bus")
    for k in ("STATE_DIRECTORY", "CACHE_DIRECTORY"):  # our --data-dir/--cache-dir must win
        env.pop(k, None)
    return env


def entity_name(e) -> str:
    return (((e or {}).get("decorations") or {}).get("identity") or {}).get("name") or ""


def cover(e, size="default") -> str | None:
    covers = (((e or {}).get("decorations") or {}).get("visual_identity") or {}).get("cover") or []
    by = {c.get("size"): c.get("url") for c in covers if c.get("url")}
    return by.get(size) or by.get("large") or by.get("small") or next(iter(by.values()), None)


def to_status(pb: dict | None, auth: dict) -> dict | None:
    """Soloist's playback_state, in the shape the panel draws (same as before the switch)."""
    if not pb:
        return None
    item = pb.get("item") or {}
    dec = item.get("decorations") or {}
    pos = pb.get("position") or {}
    now = time.time() * 1000
    at = pos.get("position_ms") or 0
    if pos.get("timestamp_ms") and pos.get("speed"):
        at += (now - pos["timestamp_ms"]) * pos["speed"]
    dur = ((dec.get("playback") or {}).get("duration_ms")) or 0
    opts = pb.get("options") or {}
    st = pb.get("status") or "idle"
    return {
        "device_name": auth.get("device_name") or "",
        "active": bool(pb.get("is_active", auth.get("is_active"))),
        "stopped": st == "idle" or not item.get("uri"),
        "paused": st == "paused",
        "buffering": st == "buffering",
        "volume": int(pb.get("volume") or 0),
        "volume_steps": 100,
        "shuffle_context": bool(opts.get("shuffle")),
        "repeat_context": opts.get("repeat") == "context",
        "repeat_track": opts.get("repeat") == "track",
        "context_uri": (pb.get("context") or {}).get("uri") or None,
        "context_name": entity_name(pb.get("context")) or None,
        "track": {
            "uri": item.get("uri") or "",
            "name": entity_name(item),
            "artist_names": [entity_name(c) for c in dec.get("creators") or [] if entity_name(c)],
            "album_name": entity_name((dec.get("parent") or {}).get("entity")),
            "album_cover_url": cover(item) or cover((dec.get("parent") or {}).get("entity")),
            "position": int(max(0, min(at, dur or at))),
            "duration": int(dur),
        } if item.get("uri") else None,
    }


class Soloist:
    def __init__(self, runtime_dir: str, data_dir: str, log_path: str, home: str, ssl_ctx: ssl.SSLContext,
                 logger, on_change):
        self.dir = os.path.join(runtime_dir, "soloist")
        self.binary = os.path.join(self.dir, "soloist")
        self.meta_path = os.path.join(self.dir, "build.json")
        self.cache_dir = os.path.join(runtime_dir, "soloist-cache")
        self.data_dir = data_dir
        self.log_path = log_path
        self.home = home
        self.ssl = ssl_ctx
        self.log = logger
        self.on_change = on_change
        self.api_key: str | None = None
        self.device_name = "Game Mode"
        self.proc: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task | None = None
        self.pump: asyncio.Task | None = None
        self.ws: Client | None = None
        self.want = False
        self.failures = 0
        self.auth: dict = {}
        self.playback: dict | None = None
        self.last_error: str | None = None
        self.download: dict | None = None  # {"done": bytes, "total": bytes} while downloading
        self._dl_lock = asyncio.Lock()
        self._lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future] = {}
        self._cmd_lock = asyncio.Lock()

    # ------------------------------------------------------------ install / update

    def build(self) -> dict | None:
        try:
            with open(self.meta_path) as f:
                meta = json.load(f)
            return meta if os.access(self.binary, os.X_OK) else None
        except (OSError, ValueError):
            return None

    @property
    def installed(self) -> bool:
        return self.build() is not None

    def _head(self) -> dict:
        req = urllib.request.Request(BUILD_URL, method="HEAD", headers={"User-Agent": "SpotifyPanel"})
        with urllib.request.urlopen(req, timeout=15, context=self.ssl) as r:
            return {"etag": r.headers.get("ETag"), "modified": r.headers.get("Last-Modified")}

    def _fetch(self) -> dict:
        """Download and unpack the official build into a fresh folder, then swap it in."""
        tmp = self.dir + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        archive = os.path.join(tmp, "soloist.tar.gz")
        req = urllib.request.Request(BUILD_URL, headers={"User-Agent": "SpotifyPanel"})
        with urllib.request.urlopen(req, timeout=30, context=self.ssl) as r, open(archive, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            meta = {"etag": r.headers.get("ETag"), "modified": r.headers.get("Last-Modified")}
            done = 0
            self.download = {"done": 0, "total": total}
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > MAX_DOWNLOAD:
                    raise RuntimeError("download is unexpectedly large")
                out.write(chunk)
                self.download = {"done": done, "total": total}
        with tarfile.open(archive) as tf:
            member = next((m for m in tf.getmembers() if m.isfile() and os.path.basename(m.name) == "soloist"), None)
            if member is None:
                raise RuntimeError("the download has no soloist program in it")
            src = tf.extractfile(member)
            dest = os.path.join(tmp, "soloist")
            with open(dest, "wb") as f:
                shutil.copyfileobj(src, f)
        os.chmod(os.path.join(tmp, "soloist"), 0o755)
        os.remove(archive)
        meta["installed"] = time.time()
        with open(os.path.join(tmp, "build.json"), "w") as f:
            json.dump(meta, f)
        old = self.dir + ".old"
        shutil.rmtree(old, ignore_errors=True)
        if os.path.isdir(self.dir):
            os.replace(self.dir, old)
        os.replace(tmp, self.dir)
        shutil.rmtree(old, ignore_errors=True)
        return meta

    async def install(self, force=False) -> dict:
        """Download the build if missing, stale, expired or replaced on the CDN."""
        async with self._dl_lock:
            cur = self.build()
            if cur and not force:
                return cur
            await self.on_change("soloist", None)
            try:
                meta = await asyncio.to_thread(self._fetch)
                self.log.info(f"Soloist build installed ({meta.get('modified')})")
                return meta
            finally:
                self.download = None
                await self.on_change("soloist", None)

    async def check_update(self) -> bool:
        """True if a newer build was installed (the caller restarts when it suits)."""
        cur = self.build()
        if not cur:
            return False
        if time.time() - (cur.get("checked") or 0) < UPDATE_CHECK and time.time() - cur.get("installed", 0) < REFRESH_AGE:
            return False
        try:
            head = await asyncio.to_thread(self._head)
        except Exception as e:
            self.log.info(f"Soloist update check failed: {e!r}")
            return False
        stale = time.time() - cur.get("installed", 0) > REFRESH_AGE
        changed = (head.get("etag") and head["etag"] != cur.get("etag")) or \
                  (head.get("modified") and head["modified"] != cur.get("modified"))
        if changed or stale:
            await self.install(force=True)
            return True
        cur["checked"] = time.time()
        with open(self.meta_path, "w") as f:
            json.dump(cur, f)
        return False

    # ------------------------------------------------------------ lifecycle

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    @property
    def logged_in(self) -> bool:
        return bool(self.auth.get("logged_in"))

    def paired_before(self) -> bool:
        try:
            return any(n not in ("ws.addr", "ws.port", "soloist.pid") for n in os.listdir(self.data_dir))
        except OSError:
            return False

    async def ensure(self, want: bool):
        async with self._lock:
            self.want = want and bool(self.api_key) and self.installed
            if self.want and (self.task is None or self.task.done()):
                self.failures = 0
                self.task = asyncio.create_task(self._supervise())
            elif not self.want:
                await self._halt()

    async def restart(self):
        if self.running:
            await self._kill()

    async def shutdown(self):
        self.want = False
        await self._halt()

    async def _halt(self):
        t, self.task = self.task, None
        if t:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        await self._kill()

    async def _kill(self):
        p = self.proc
        if p and p.returncode is None:
            try:
                p.send_signal(signal.SIGTERM)
                await asyncio.wait_for(p.wait(), 5)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()
            except ProcessLookupError:
                pass

    async def _supervise(self):
        try:
            while self.want:
                started = time.monotonic()
                code = await self._run_once()
                if not self.want:
                    break
                if code == EXIT_EXPIRED:
                    self.log.warning("Soloist build expired; fetching a new one")
                    try:
                        await self.install(force=True)
                        continue
                    except Exception as e:
                        self.last_error = f"Soloist expired and the update failed: {e}"
                self.failures = self.failures + 1 if time.monotonic() - started < 20 else 0
                delay = BACKOFF[min(self.failures, len(BACKOFF) - 1)] if self.failures else 1
                self.log.info(f"Soloist exited ({code}); restarting in {delay}s")
                await asyncio.sleep(delay)
        finally:
            self.auth, self.playback = {}, None
            await self.on_change("soloist", None)

    async def _run_once(self) -> int:
        for d in (self.data_dir, self.cache_dir):
            os.makedirs(d, mode=0o700, exist_ok=True)
        for n in ("ws.port", "ws.addr"):
            try:
                os.remove(os.path.join(self.data_dir, n))
            except OSError:
                pass
        try:
            if os.path.getsize(self.log_path) > LOG_CAP:
                os.replace(self.log_path, self.log_path + ".1")
        except OSError:
            pass
        logf = open(self.log_path, "ab", buffering=0)
        args = [self.binary, "--device-name", self.device_name, "--api-key", self.api_key or "",
                "--data-dir", self.data_dir, "--cache-dir", self.cache_dir, "--cache-size", str(CACHE_MB),
                "--ws", "127.0.0.1:0"]
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *args, stdin=asyncio.subprocess.DEVNULL, stdout=logf, stderr=logf,
                env=child_env(self.home), start_new_session=True)
        except OSError as e:
            logf.close()
            self.last_error = f"couldn't start Soloist: {e}"
            return 127
        self.last_error = None
        await self.on_change("soloist", None)
        self.pump = asyncio.create_task(self._follow())
        try:
            code = await self.proc.wait()
        finally:
            logf.close()
            self.pump.cancel()
            try:
                await self.pump
            except (asyncio.CancelledError, Exception):
                pass
            self.pump, self.ws = None, None
        if code == EXIT_EXPIRED:
            self.last_error = "This Soloist build expired."
        elif code not in (0, -15):
            self.last_error = self._tail_error() or f"Soloist stopped (exit {code})"
        return code

    def _tail_error(self) -> str | None:
        try:
            with open(self.log_path, "rb") as f:
                f.seek(max(0, os.path.getsize(self.log_path) - 4096))
                lines = [l.strip() for l in f.read().decode("utf-8", "replace").splitlines() if l.strip()]
        except OSError:
            return None
        for line in reversed(lines):
            low = line.lower()
            if "error" in low or "fatal" in low or "invalid" in low or "expired" in low:
                return line[-220:]
        return lines[-1][-220:] if lines else None

    # ------------------------------------------------------------ WebSocket

    async def _port(self) -> int | None:
        p = os.path.join(self.data_dir, "ws.port")
        for _ in range(100):
            if not self.running:
                return None
            try:
                with open(p) as f:
                    v = int(f.read().strip())
                if v > 0:
                    return v
            except (OSError, ValueError):
                pass
            await asyncio.sleep(0.1)
        return None

    async def _follow(self):
        delay = 0.3
        while self.running:
            try:
                port = await self._port()
                if not port:
                    await asyncio.sleep(1)
                    continue
                self.ws = await Client.connect("127.0.0.1", port, "/")
                delay = 0.3
                while True:
                    msg = await self.ws.recv_json()
                    if msg is None:
                        break
                    await self._event(msg)
            except asyncio.CancelledError:
                raise
            except (OSError, WsError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                pass
            finally:
                self.ws = None
            await asyncio.sleep(delay)
            delay = min(5.0, delay * 2)

    async def _event(self, m: dict):
        t = m.get("type")
        pb = self.playback
        if t == "auth_state":
            was = self.logged_in
            self.auth = {k: m.get(k) for k in ("logged_in", "is_active", "device_name")}
            if self.logged_in and not was:
                await self.send({"type": "command", "command": "get_state"})
            if not self.logged_in:
                self.playback = None
        elif t == "playback_state":
            self.playback = {k: m.get(k) for k in ("status", "item", "context", "position", "volume", "is_active", "options")}
        elif pb is None and t in ("track_changed", "playback_changed", "volume_changed", "context_changed",
                                  "options_changed", "position_sync"):
            await self.send({"type": "command", "command": "get_state"})
            return
        elif t == "track_changed":
            pb["item"] = m.get("item")
            await self.on_change("track", to_status(pb, self.auth))
        elif t == "playback_changed":
            pb["status"] = m.get("status")
        elif t == "volume_changed":
            pb["volume"] = m.get("volume")
        elif t == "context_changed":
            pb["context"] = m.get("context")
        elif t == "options_changed":
            pb["options"] = m.get("options")
        elif t == "position_sync":
            pb["position"] = m.get("position")
        elif t == "device_changed":
            self.auth.update({k: m[k] for k in ("is_active", "device_name") if k in m})
            if pb is not None and "is_active" in m:
                pb["is_active"] = m["is_active"]
        elif t == "error":
            self.log.info(f"Soloist said: {m.get('message')}")
            fut = self._pending.pop("error", None)
            if fut and not fut.done():
                fut.set_result(m.get("message") or "Soloist refused the command")
            return
        elif t == "command_result":
            fut = self._pending.pop("result", None)
            if fut and not fut.done():
                fut.set_result(None)
            return
        else:
            return
        await self.on_change("status", self.status())

    def status(self) -> dict | None:
        return to_status(self.playback, self.auth)

    async def send(self, msg: dict):
        ws = self.ws
        if ws is None:
            raise RuntimeError("Spotify isn't running")
        await ws._send(0x1, json.dumps(msg).encode())

    async def command(self, name: str, **fields):
        """Send one control command; raise with Soloist's message if it refuses it."""
        if not self.logged_in:
            raise RuntimeError("Pick this device in Spotify once to finish pairing")
        async with self._cmd_lock:
            await self._command(name, **fields)

    async def _command(self, name: str, **fields):
        loop = asyncio.get_running_loop()
        res, err = loop.create_future(), loop.create_future()
        self._pending["result"], self._pending["error"] = res, err
        await self.send({"type": "command", "command": name, **fields})
        done, _ = await asyncio.wait({res, err}, timeout=6, return_when=asyncio.FIRST_COMPLETED)
        self._pending.pop("result", None)
        self._pending.pop("error", None)
        if err in done:
            raise RuntimeError(err.result())
