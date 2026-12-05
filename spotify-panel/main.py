"""Spotify Panel - Decky backend.

Runs as the normal user (no "root" flag). The work is done by go-librespot, an open-source
Spotify Connect receiver bundled unmodified in bin/: it plays through PipeWire (pulse protocol)
and exposes a small local API on 127.0.0.1. This backend starts and supervises it, follows its
event stream, and forwards the panel's commands. Nothing runs while signed out.
"""
import asyncio
import os
import shutil
import sys

PLUGIN_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(PLUGIN_DIR, "py_modules"))

import decky  # noqa: E402

from spotpanel import config  # noqa: E402
from spotpanel.daemon import Daemon  # noqa: E402

BIN_NAME = "go-librespot"
URI_PREFIXES = ("spotify:playlist:", "spotify:album:", "spotify:artist:", "spotify:track:",
                "spotify:show:", "spotify:episode:", "spotify:user:")


def _err(e) -> dict:
    return {"ok": False, "error": str(e) or e.__class__.__name__}


def _uri(u) -> str:
    u = str(u or "")
    if not u.startswith(URI_PREFIXES) or len(u) > 200:
        raise ValueError("not a Spotify URI")
    return u


class Plugin:
    def __init__(self):
        self.settings_dir = decky.DECKY_PLUGIN_SETTINGS_DIR
        self.prefs_path = os.path.join(self.settings_dir, "prefs.json")
        self.prefs = config.load_prefs(self.prefs_path)
        self.binary = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "bin", BIN_NAME)
        self.d = Daemon(
            binary=self.binary,
            config_dir=os.path.join(self.settings_dir, "librespot"),
            log_path=os.path.join(decky.DECKY_PLUGIN_LOG_DIR, "librespot.log"),
            home=decky.DECKY_USER_HOME,
            logger=decky.logger,
            on_change=self._changed,
        )
        self.d.prefs = self.prefs
        self.setup_error = None

    # ------------------------------------------------------------ setup

    def _install_binary(self):
        """Decky's plugin folder is root-owned and zips lose the exec bit, so the receiver
        runs from a private copy in the runtime dir (refreshed when the plugin updates)."""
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
            await decky.emit("sp_update", {"kind": kind, "data": data, "state": self._summary()})
        except Exception as e:
            decky.logger.debug(f"emit failed: {e!r}")

    def _summary(self) -> dict:
        return {
            "account": self.d.account(),
            "running": self.d.running,
            "signingIn": self.d.want and not self.d.account(),
            "error": self.setup_error or self.d.last_error,
        }

    async def _main(self):
        os.makedirs(self.settings_dir, exist_ok=True)
        try:
            await asyncio.to_thread(self._install_binary)
        except Exception as e:
            self.setup_error = f"setup failed: {e}"
            decky.logger.exception("installing go-librespot failed")
            return
        if self.d.account() and self.prefs["autostart"]:
            await self.d.ensure(True)

    async def _unload(self):
        await self.d.shutdown()

    async def _uninstall(self):
        await self.d.shutdown()

    # ------------------------------------------------------------ state

    async def get_state(self):
        try:
            if self.d.running and self.d.status is None and self.d.account():
                await self.d.refresh()
            return {"ok": True, **self._summary(), "prefs": self.prefs, "status": self.d.status,
                    "devices": self.d.devices, "deviceName": self.prefs["deviceName"] or config.detect_name()}
        except Exception as e:
            return _err(e)

    async def set_prefs(self, patch):
        try:
            old = self.prefs
            self.prefs = config.clean_prefs({**old, **(patch or {})})
            config.save_prefs(self.prefs_path, self.prefs)
            self.d.prefs = self.prefs
            if any(self.prefs[k] != old[k] for k in ("deviceName", "bitrate", "normalise")) and self.d.running:
                await self.d.restart()
            return {"ok": True, "prefs": self.prefs}
        except Exception as e:
            return _err(e)

    async def power(self, on: bool):
        """Start or stop the receiver by hand (stopping frees its ~25 MB until next start)."""
        try:
            if on and self.setup_error:
                raise RuntimeError(self.setup_error)
            await self.d.ensure(bool(on) and bool(self.d.account()))
            await self._changed("daemon", None)
            return {"ok": True, **self._summary()}
        except Exception as e:
            return _err(e)

    # ------------------------------------------------------------ sign-in

    async def signin_start(self):
        try:
            if self.setup_error:
                raise RuntimeError(self.setup_error)
            await self.d.ensure(True, signin=True)
            await self._changed("daemon", None)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def signin_poll(self):
        """Pairing link/code while waiting, or the account once approved."""
        try:
            acct = self.d.account()
            code = None if acct else await self.d.auth_code()
            if acct and self.d.status is None:
                await self.d.refresh()  # pairing done: no event announces the new session
            return {"ok": True, "account": acct, "code": code, "running": self.d.running, "error": self.d.last_error}
        except Exception as e:
            return _err(e)

    async def signin_cancel(self):
        try:
            if not self.d.account():
                await self.d.shutdown()
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def sign_out(self):
        try:
            await self.d.shutdown()
            await asyncio.to_thread(self.d.forget_credentials)
            self.d.devices = None
            await self._changed("daemon", None)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    # ------------------------------------------------------------ playback

    async def player(self, action: str, value=None):
        try:
            routes = {
                "playpause": ("/player/playpause", None),
                "pause": ("/player/pause", None),
                "resume": ("/player/resume", None),
                "next": ("/player/next", None),
                "prev": ("/player/prev", None),
                "volume": ("/player/volume", {"volume": max(0, min(100, int(value or 0)))}),
                "seek": ("/player/seek", {"position": max(0, int(value or 0))}),
                "shuffle": ("/player/shuffle_context", {"shuffle_context": bool(value)}),
                "repeat": ("/player/repeat_context", {"repeat_context": bool(value)}),
                "repeat_track": ("/player/repeat_track", {"repeat_track": bool(value)}),
            }
            if action not in routes:
                raise ValueError(f"unknown action {action}")
            path, body = routes[action]
            await self.d.call("POST", path, body)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def play(self, uri: str, shuffle: bool = False):
        try:
            uri = _uri(uri)
            # Shuffle has to be set before play to start on a random track.
            await self.d.call("POST", "/player/shuffle_context", {"shuffle_context": bool(shuffle)})
            await self.d.call("POST", "/player/play", {"uri": uri}, timeout=15)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def library(self, kind: str):
        try:
            if kind == "playlists":
                r = await self.d.call("GET", "/library/playlists?limit=200", timeout=15)
                items = [{"uri": p["uri"], "name": p.get("name") or "Untitled", "sub": f"{p.get('length') or 0} tracks",
                          "image": p.get("image_url"), "folder": " / ".join(p.get("folder") or [])}
                         for p in (r or {}).get("items", [])]
            elif kind == "albums":
                r = await self.d.call("GET", "/library/albums?limit=200", timeout=15)
                items = [{"uri": a["uri"], "name": a.get("name") or "Untitled",
                          "sub": ", ".join(a.get("artist_names") or []), "image": a.get("image_url")}
                         for a in (r or {}).get("items", [])]
            elif kind == "artists":
                r = await self.d.call("GET", "/library/artists?limit=200", timeout=15)
                items = [{"uri": a["uri"], "name": a.get("name") or "Unknown", "sub": "Artist", "image": a.get("image_url")}
                         for a in (r or {}).get("items", [])]
            else:
                raise ValueError("unknown library")
            return {"ok": True, "items": items, "total": (r or {}).get("total", len(items))}
        except Exception as e:
            return _err(e)

    async def liked(self, uri: str):
        try:
            r = await self.d.call("GET", f"/library/liked?uris={_uri(uri)}")
            items = (r or {}).get("items") or []
            return {"ok": True, "liked": bool(items and items[0].get("liked"))}
        except Exception as e:
            return _err(e)

    async def set_liked(self, uri: str, liked: bool):
        try:
            await self.d.call("POST", "/library/liked", {"uris": [_uri(uri)], "liked": bool(liked)})
            return {"ok": True}
        except Exception as e:
            return _err(e)

    async def transfer(self, device_id: str):
        """Move playback to a device of the account (this one to "bring it here")."""
        try:
            device_id = str(device_id or "")
            if not device_id or len(device_id) > 100:
                raise ValueError("no device")
            await self.d.call("POST", "/connect/transfer", {"device_id": device_id}, timeout=10)
            return {"ok": True}
        except Exception as e:
            return _err(e)
