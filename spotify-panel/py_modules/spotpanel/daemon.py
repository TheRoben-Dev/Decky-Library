"""Runs go-librespot (the Spotify Connect receiver) and talks to its local API.

The daemon only runs while it is useful: when signed in (and autostart is on, or the panel
started it), or while the sign-in screen waits for a spotify.com/pair approval. Events come
from its /events WebSocket, so nothing is polled; each event refreshes one cached status
snapshot that the panel reads and that is pushed to the frontend.
"""
import asyncio
import json
import os
import signal
import socket
import time
import urllib.error
import urllib.request

from . import config
from .ws import Client, WsError

HOST = "127.0.0.1"
PREFERRED_PORT = 36781
BACKOFF = (2, 5, 15, 30, 60)
SIGNIN_WINDOW = 15 * 60  # stop waiting for a pairing after this long
LOG_CAP = 512 * 1024
REFUSAL_LIMIT = 3


def free_port() -> int:
    for port in (PREFERRED_PORT, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((HOST, port))
            return s.getsockname()[1]
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("no free local port")


def child_env(home: str) -> dict:
    """Clean environment for the daemon: Decky's frozen Python sets LD_LIBRARY_PATH to its own
    bundle, which must not leak into a normal binary."""
    env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME")}
    uid = os.getuid()
    env["HOME"] = home
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    return env


def pulse_socket(env: dict) -> str:
    return "unix:" + os.path.join(env["XDG_RUNTIME_DIR"], "pulse", "native")


class Daemon:
    def __init__(self, binary: str, config_dir: str, log_path: str, home: str, logger, on_change):
        self.binary = binary
        self.config_dir = config_dir
        self.log_path = log_path
        self.home = home
        self.log = logger
        self.on_change = on_change  # async (kind, data) -> None
        self.proc: asyncio.subprocess.Process | None = None
        self.port = 0
        self.want = False            # supervisor keeps it running while True
        self.signin_until = 0.0      # > now: running to show a pairing code
        self.task: asyncio.Task | None = None
        self.events: asyncio.Task | None = None
        self.prefs = dict(config.DEFAULTS)
        self.status: dict | None = None
        self.devices: dict | None = None
        self.last_error: str | None = None
        self.failures = 0
        self._refresh_pending = False
        self._lock = asyncio.Lock()
        self.refusals = 0  # audio keys Spotify refused in a row

    # ------------------------------------------------------------ credentials

    @property
    def state_path(self) -> str:
        return os.path.join(self.config_dir, "state.json")

    def account(self) -> str | None:
        """Username stored by go-librespot after a successful pairing, else None."""
        try:
            with open(self.state_path) as f:
                c = json.load(f).get("credentials") or {}
            return (c.get("username") or "?") if c.get("data") else None
        except (OSError, ValueError):
            return None

    def forget_credentials(self) -> None:
        try:
            with open(self.state_path) as f:
                st = json.load(f)
        except (OSError, ValueError):
            return
        st["credentials"] = {"username": "", "data": None}
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.state_path)

    # ------------------------------------------------------------ lifecycle

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def ensure(self, want: bool, signin: bool = False):
        """Make the supervisor match the wanted state."""
        async with self._lock:
            if signin:
                self.signin_until = time.monotonic() + SIGNIN_WINDOW
            self.want = want or signin
            if self.want and (self.task is None or self.task.done()):
                self.failures = 0
                self.task = asyncio.create_task(self._supervise())
            elif not self.want:
                await self._halt()

    async def restart(self):
        """Apply new prefs: the next run writes a fresh config.yml."""
        if self.running:
            await self._kill()  # the supervisor loop starts it again

    async def shutdown(self):
        self.want = False
        self.signin_until = 0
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
                await asyncio.wait_for(p.wait(), 4)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()
            except ProcessLookupError:
                pass

    def _keep_running(self) -> bool:
        if not self.want:
            return False
        if self.account():
            return True
        return time.monotonic() < self.signin_until

    async def _supervise(self):
        try:
            while self._keep_running():
                started = time.monotonic()
                code = await self._run_once()
                if not self._keep_running():
                    break
                # A run that lasted a while (or an expired pairing code) restarts at once;
                # quick crashes back off so a broken setup doesn't spin.
                self.failures = self.failures + 1 if time.monotonic() - started < 20 else 0
                delay = BACKOFF[min(self.failures, len(BACKOFF) - 1)] if self.failures else 1
                self.log.info(f"librespot exited ({code}); restarting in {delay}s")
                await asyncio.sleep(delay)
        finally:
            self.want = self.want and self._keep_running()
            await self._set_status(None)
            await self.on_change("daemon", None)

    async def _run_once(self) -> int:
        os.makedirs(self.config_dir, mode=0o700, exist_ok=True)
        env = child_env(self.home)
        self.port = free_port()
        cfg = config.render(self.prefs, self.port, pulse_socket(env))
        with open(os.path.join(self.config_dir, "config.yml"), "w") as f:
            f.write(cfg)
        try:
            if os.path.getsize(self.log_path) > LOG_CAP:
                os.replace(self.log_path, self.log_path + ".1")
        except OSError:
            pass
        logf = open(self.log_path, "ab", buffering=0)
        try:
            self.proc = await asyncio.create_subprocess_exec(
                self.binary, "--config_dir", self.config_dir,
                stdin=asyncio.subprocess.DEVNULL, stdout=logf, stderr=logf, env=env,
                start_new_session=True)
        except OSError as e:
            logf.close()
            self.last_error = f"couldn't start librespot: {e}"
            self.log.error(self.last_error)
            return 127
        self.last_error = None
        await self.on_change("daemon", None)
        self.events = asyncio.create_task(self._pump())
        try:
            code = await self.proc.wait()
        finally:
            logf.close()
            self.events.cancel()
            try:
                await self.events
            except (asyncio.CancelledError, Exception):
                pass
            self.events = None
        if code not in (0, -15):
            self.last_error = self._tail_error() or f"librespot stopped (exit {code})"
        return code

    def _tail_error(self) -> str | None:
        try:
            with open(self.log_path, "rb") as f:
                f.seek(max(0, os.path.getsize(self.log_path) - 4096))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return None
        for line in reversed(lines):
            if "level=error" in line or "level=fatal" in line:
                i = line.find('msg="')
                return line[i + 5:].rstrip('"')[:200] if i >= 0 else line[-200:]
        return None

    # ------------------------------------------------------------ API

    def _request(self, method: str, path: str, body=None, timeout=8.0):
        if not self.running or not self.port:
            raise RuntimeError("Spotify isn't running")
        data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
        req = urllib.request.Request(f"http://{HOST}:{self.port}{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data is not None else {})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                raw = r.read()
                if r.status == 204 or not raw:
                    return None
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            detail = e.read()[:200].decode("utf-8", "replace").strip()
            if e.code == 204:
                return None
            raise RuntimeError(detail or f"HTTP {e.code}") from None

    async def call(self, method: str, path: str, body=None, timeout=8.0):
        return await asyncio.to_thread(self._request, method, path, body, timeout)

    async def auth_code(self):
        try:
            return await self.call("GET", "/auth/code", timeout=3)
        except Exception:
            return None

    # ------------------------------------------------------------ events

    async def _set_status(self, st):
        self.status = st
        await self.on_change("status", st)

    async def refresh(self):
        try:
            st = await self.call("GET", "/status", timeout=4)
        except Exception:
            st = None
        await self._set_status(st)
        return st

    def _schedule_refresh(self):
        # Bursts (will_play, metadata, playing...) collapse into one /status read.
        if self._refresh_pending:
            return
        self._refresh_pending = True

        async def later():
            await asyncio.sleep(0.15)
            self._refresh_pending = False
            await self.refresh()
        asyncio.create_task(later())

    async def _playback_error(self, data: dict):
        """A few refused tracks are normal (Spotify gates some per context). A run of them means
        Spotify refuses this player for the account: skipping on only burns the rate limit
        (go-librespot 0.10.7 skips up to 50 tracks in seconds), so stop and say why."""
        await self.on_change("error", data)
        refused = data.get("unplayable") or data.get("kind") in ("restricted", "rejected")
        self.refusals = self.refusals + 1 if refused else 0
        if self.refusals == REFUSAL_LIMIT:
            self.last_error = ("Spotify refused to play to this player (audio key refused). "
                               "Stopped to avoid a rate limit.")
            self.log.warning(f"{REFUSAL_LIMIT} refused tracks in a row; pausing")
            try:
                await self.call("POST", "/player/pause")
            except Exception:
                pass
            await self.on_change("daemon", None)
        self._schedule_refresh()

    async def _pump(self):
        """Follow /events for the life of one daemon process."""
        delay = 0.3
        while self.running:
            ws = None
            try:
                await asyncio.sleep(delay)
                ws = await Client.connect(HOST, self.port, "/events")
                delay = 0.3
                await self.refresh()
                try:
                    self.devices = await self.call("GET", "/connect/devices", timeout=4)
                    await self.on_change("devices", self.devices)
                except Exception:
                    pass
                while True:
                    ev = await ws.recv_json()
                    if ev is None:
                        break
                    kind, data = ev.get("type"), ev.get("data")
                    if kind == "cluster":
                        self.devices = data
                        await self.on_change("devices", data)
                    elif kind == "metadata":
                        await self.on_change("track", data)
                        self._schedule_refresh()
                    elif kind == "playback_error":
                        await self._playback_error(data or {})
                    elif kind == "playing":
                        if self.refusals:
                            self.refusals = 0
                            self.last_error = None
                        self._schedule_refresh()
                    else:
                        self._schedule_refresh()
            except asyncio.CancelledError:
                raise
            except (OSError, WsError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                delay = min(5.0, delay * 2)
            finally:
                if ws:
                    await ws.close()
