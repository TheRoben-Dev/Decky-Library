"""Spotify Panel - Decky backend.

Runs as the normal user (no "root" flag). Two helpers do the work:
- Spotify Soloist (Spotify's own headless Connect receiver) plays the audio. It may not be
  redistributed, so it is downloaded from Spotify's CDN on the user's request (and refreshed
  before builds expire). It needs the user's own Soloist API key and is paired by picking the
  device in the Spotify app once.
- go-librespot (bundled, GPL-3.0) is signed in through spotify.com/pair and used only for what
  Soloist has no API for: library lists, Liked Songs and the Connect device list. It registers as
  an observer device and never plays audio, and it only runs while the panel is open (plus a few
  minutes), because Spotify refuses its audio keys on some accounts anyway.
"""
import asyncio
import os
import shutil
import sys
import time

PLUGIN_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(PLUGIN_DIR, "py_modules"))

import decky  # noqa: E402

from spotpanel import config, net  # noqa: E402
from spotpanel.daemon import Daemon  # noqa: E402
from spotpanel.soloist import KEY_PAGE, DOWNLOADS_PAGE, Soloist  # noqa: E402

BIN_NAME = "go-librespot"
URI_PREFIXES = ("spotify:playlist:", "spotify:album:", "spotify:artist:", "spotify:track:",
                "spotify:show:", "spotify:episode:", "spotify:user:", "spotify:collection")
HELPER_IDLE = 180  # stop the library helper this long after the panel was last open


def _err(e) -> dict:
    return {"ok": False, "error": str(e) or e.__class__.__name__}


def _uri(u) -> str:
    u = str(u or "")
    if not u.startswith(URI_PREFIXES) or len(u) > 200:
        raise ValueError("not a Spotify URI")
    return u


def _clean_key(k) -> str:
    k = "".join(str(k or "").split())
    if not (16 <= len(k) <= 512) or not all(c.isalnum() or c in "-_.=+/:" for c in k):
        raise ValueError("That doesn't look like a Soloist API key")
    return k


class Plugin:
    def __init__(self):
        self.settings_dir = decky.DECKY_PLUGIN_SETTINGS_DIR
        self.prefs_path = os.path.join(self.settings_dir, "prefs.json")
        self.key_path = os.path.join(self.settings_dir, "soloist.key")
        self.prefs = config.load_prefs(self.prefs_path)
        self.binary = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "bin", BIN_NAME)
        self.helper = Daemon(
            binary=self.binary,
            config_dir=os.path.join(self.settings_dir, "librespot"),
            log_path=os.path.join(decky.DECKY_PLUGIN_LOG_DIR, "librespot.log"),
            home=decky.DECKY_USER_HOME,
            logger=decky.logger,
            on_change=self._changed,
        )
        self.sol = Soloist(
            runtime_dir=decky.DECKY_PLUGIN_RUNTIME_DIR,
            data_dir=os.path.join(self.settings_dir, "soloist"),
            log_path=os.path.join(decky.DECKY_PLUGIN_LOG_DIR, "soloist.log"),
            home=decky.DECKY_USER_HOME,
            ssl_ctx=net.context(),
            logger=decky.logger,
            on_change=self._changed,
        )
        self.sol.api_key = self._read_key()
        self.sol.device_name = self._name()
        self.setup_error = None
        self.touched = 0.0
        self.janitor = None

    # ------------------------------------------------------------ setup

    def _name(self) -> str:
        return self.prefs["deviceName"] or config.detect_name()

    def _read_key(self):
        try:
            with open(self.key_path) as f:
                return _clean_key(f.read())
        except (OSError, ValueError):
            return None

    def _install_helper(self):
        """Decky's plugin folder is root-owned and zips lose the exec bit, so the helper runs from
        a private copy in the runtime dir (refreshed when the plugin updates)."""
        src = os.path.join(PLUGIN_DIR, "bin", BIN_NAME)
        if not os.path.isfile(src):
            raise FileNotFoundError("bin/go-librespot is missing from the plugin")
        st = os.stat(src)
        try:
            dt = os.stat(self.binary)
            if dt.st_size == st.st_size and int(dt.st_mtime) == int(st.st_mtime) and os.access(self.binary, os.X_OK):
                return
        except OSError:
            pass
        os.makedirs(os.path.dirname(self.binary), exist_ok=True)
        tmp = self.binary + ".new"
        shutil.copy2(src, tmp)
        os.chmod(tmp, 0o755)
        os.replace(tmp, self.binary)

    async def _changed(self, kind, data):
        try:
            if kind == "status" and data is None and self.sol.running:
                data = self.sol.status()
            await decky.emit("sp_update", {"kind": kind, "data": data, "state": self._summary()})
        except Exception as e:
            decky.logger.debug(f"emit failed: {e!r}")

    def _summary(self) -> dict:
        p = self.sol
        return {
            "hasKey": bool(p.api_key),
            "installed": p.installed,
            "download": p.download,
            "running": p.running,
            "paired": p.logged_in,
            "pairedBefore": p.paired_before(),
            "account": self.helper.account(),
            "helper": self.helper.running,
            "signingIn": self.helper.want and not self.helper.account(),
            "error": self.setup_error or p.last_error,
            "libraryError": self.helper.last_error,
        }

    async def _main(self):
        os.makedirs(self.settings_dir, exist_ok=True)
        try:
            await asyncio.to_thread(self._install_helper)
        except Exception as e:
            self.setup_error = f"setup failed: {e}"
            decky.logger.exception("installing go-librespot failed")
        if self.prefs["autostart"] and self.sol.api_key and self.sol.installed:
            await self.sol.ensure(True)
        self.janitor = asyncio.create_task(self._housekeeping())

    async def _unload(self):
        if self.janitor:
            self.janitor.cancel()
        await asyncio.gather(self.sol.shutdown(), self.helper.shutdown(), return_exceptions=True)

    async def _uninstall(self):
        await self._unload()

    async def _housekeeping(self):
        """Every 30 s: stop the library helper once the panel has been closed a while; twice a day,
        refresh the Soloist build (restart only while nothing plays)."""
        while True:
            await asyncio.sleep(30)
            try:
                if self.helper.running and time.monotonic() - self.touched > HELPER_IDLE and self.helper.account():
                    await self.helper.shutdown()
                    self.helper.devices = None
                if self.sol.installed and await self.sol.check_update():
                    st = self.sol.status()
                    if self.sol.running and (not st or st["paused"] or st["stopped"]):
                        await self.sol.restart()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                decky.logger.info(f"housekeeping: {e!r}")

    # ------------------------------------------------------------ state

    async def get_state(self):
        try:
            return {"ok": True, **self._summary(), "prefs": self.prefs, "status": self.sol.status(),
                    "devices": self.helper.devices, "deviceName": self._name(),
                    "keyPage": KEY_PAGE, "downloadsPage": DOWNLOADS_PAGE}
        except Exception as e:
            return _err(e)

    async def touch(self):
        """The panel is open: keep (or start) the library helper."""
        try:
            self.touched = time.monotonic()
            if self.helper.account() and not self.helper.running and not self.setup_error:
                await self.helper.ensure(True)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def set_prefs(self, patch):
        try:
            old = self.prefs
            self.prefs = config.clean_prefs({**old, **(patch or {})})
            config.save_prefs(self.prefs_path, self.prefs)
            if self.prefs["deviceName"] != old["deviceName"]:
                self.sol.device_name = self._name()
                await self.sol.restart()
            return {"ok": True, "prefs": self.prefs}
        except Exception as e:
            return _err(e)

    # ------------------------------------------------------------ Soloist setup

    async def set_key(self, key: str):
        try:
            key = _clean_key(key)
            os.makedirs(self.settings_dir, exist_ok=True)
            fd = os.open(self.key_path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(key + "\n")
            os.replace(self.key_path + ".tmp", self.key_path)
            changed = key != self.sol.api_key
            self.sol.api_key = key
            if changed and self.sol.running:
                await self.sol.restart()
            elif self.sol.installed:
                await self.sol.ensure(True)
            await self._changed("soloist", None)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def reload_key(self):
        """Pick up a key placed in soloist.key by hand."""
        try:
            self.sol.api_key = self._read_key()
            if self.sol.api_key and self.sol.installed:
                await self.sol.ensure(True)
            await self._changed("soloist", None)
            return {"ok": True, "hasKey": bool(self.sol.api_key)}
        except Exception as e:
            return _err(e)

    async def install_player(self):
        """Download Soloist from Spotify (the user pressed the button)."""
        try:
            await self.sol.install(force=self.sol.installed)
            if self.sol.api_key:
                if self.sol.running:
                    await self.sol.restart()
                else:
                    await self.sol.ensure(True)
            return {"ok": True}
        except Exception as e:
            decky.logger.exception("Soloist download failed")
            return _err(f"Download failed: {e}")

    async def power(self, on: bool):
        try:
            await self.sol.ensure(bool(on))
            await self._changed("soloist", None)
            return {"ok": True, **self._summary()}
        except Exception as e:
            return _err(e)

    # ------------------------------------------------------------ library sign-in (spotify.com/pair)

    async def signin_start(self):
        try:
            if self.setup_error:
                raise RuntimeError(self.setup_error)
            self.touched = time.monotonic()
            await self.helper.ensure(True, signin=True)
            await self._changed("daemon", None)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def signin_poll(self):
        try:
            self.touched = time.monotonic()
            acct = self.helper.account()
            code = None if acct else await self.helper.auth_code()
            return {"ok": True, "account": acct, "code": code, "running": self.helper.running, "error": self.helper.last_error}
        except Exception as e:
            return _err(e)

    async def signin_cancel(self):
        try:
            if not self.helper.account():
                await self.helper.shutdown()
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def sign_out(self):
        """Forget the library sign-in and unpair Soloist (the API key stays)."""
        try:
            await asyncio.gather(self.helper.shutdown(), self.sol.shutdown())
            await asyncio.to_thread(self.helper.forget_credentials)
            await asyncio.to_thread(shutil.rmtree, self.sol.data_dir, True)
            self.helper.devices = None
            if self.sol.api_key and self.sol.installed:
                await self.sol.ensure(True)  # back to waiting for a pairing
            await self._changed("soloist", None)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    # ------------------------------------------------------------ playback (Soloist)

    async def player(self, action: str, value=None):
        try:
            p = self.sol
            if action == "playpause":
                st = p.status()
                await p.command("pause" if st and not st["paused"] and not st["stopped"] else "play")
            elif action == "pause":
                await p.command("pause")
            elif action == "resume":
                await p.command("play")
            elif action == "next":
                await p.command("skip_next")
            elif action == "prev":
                await p.command("skip_prev")
            elif action == "volume":
                await p.command("set_volume", volume=max(0, min(100, int(value or 0))))
            elif action == "seek":
                await p.command("seek", position_ms=max(0, int(value or 0)))
            elif action == "shuffle":
                await p.command("set_shuffle", enabled=bool(value))
            elif action == "repeat":  # off -> context -> track -> off, as the panel cycles it
                mode = str(value or "off")
                if mode not in ("off", "context", "track"):
                    raise ValueError("bad repeat mode")
                if mode == "track":
                    await p.command("set_repeat_context", enabled=False)
                    await p.command("set_repeat_track", enabled=True)
                else:
                    await p.command("set_repeat_track", enabled=False)
                    await p.command("set_repeat_context", enabled=mode == "context")
            else:
                raise ValueError(f"unknown action {action}")
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def play(self, uri: str, shuffle: bool = False):
        try:
            uri = _uri(uri)
            await self.sol.command("set_shuffle", enabled=bool(shuffle))
            await self.sol.command("play", uri=uri)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    # ------------------------------------------------------------ library (go-librespot helper)

    async def library(self, kind: str):
        try:
            self.touched = time.monotonic()
            await self._helper_ready()
            if kind == "playlists":
                r = await self.helper.call("GET", "/library/playlists?limit=200", timeout=15)
                items = [{"uri": p["uri"], "name": p.get("name") or "Untitled", "sub": f"{p.get('length') or 0} tracks",
                          "image": p.get("image_url"), "folder": " / ".join(p.get("folder") or [])}
                         for p in (r or {}).get("items", [])]
            elif kind == "albums":
                r = await self.helper.call("GET", "/library/albums?limit=200", timeout=15)
                items = [{"uri": a["uri"], "name": a.get("name") or "Untitled",
                          "sub": ", ".join(a.get("artist_names") or []), "image": a.get("image_url")}
                         for a in (r or {}).get("items", [])]
            elif kind == "artists":
                r = await self.helper.call("GET", "/library/artists?limit=200", timeout=15)
                items = [{"uri": a["uri"], "name": a.get("name") or "Unknown", "sub": "Artist", "image": a.get("image_url")}
                         for a in (r or {}).get("items", [])]
            else:
                raise ValueError("unknown library")
            return {"ok": True, "items": items, "total": (r or {}).get("total", len(items))}
        except Exception as e:
            return _err(e)

    async def _helper_ready(self, wait: float = 12.0):
        if not self.helper.account():
            raise RuntimeError("Sign in for your library first")
        if not self.helper.running:
            await self.helper.ensure(True)
        for _ in range(int(wait / 0.25)):
            if self.helper.running and self.helper.port:
                try:
                    if (await self.helper.call("GET", "/", timeout=2) or {}).get("playback_ready") is not None:
                        return
                except Exception:
                    pass
            await asyncio.sleep(0.25)

    async def liked(self, uri: str):
        try:
            if not self.helper.running:
                return {"ok": True, "liked": None}
            r = await self.helper.call("GET", f"/library/liked?uris={_uri(uri)}")
            items = (r or {}).get("items") or []
            return {"ok": True, "liked": bool(items and items[0].get("liked"))}
        except Exception as e:
            return _err(e)

    async def set_liked(self, uri: str, liked: bool):
        try:
            await self._helper_ready()
            await self.helper.call("POST", "/library/liked", {"uris": [_uri(uri)], "liked": bool(liked)})
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def transfer(self, device_id: str):
        """Move playback to another Connect device; "here" activates Soloist."""
        try:
            device_id = str(device_id or "")
            if device_id == "here":
                await self.sol.command("activate")
                return {"ok": True}
            if not device_id or len(device_id) > 100:
                raise ValueError("no device")
            await self._helper_ready()
            await self.helper.call("POST", "/connect/transfer", {"device_id": device_id}, timeout=10)
            return {"ok": True}
        except Exception as e:
            return _err(e)
