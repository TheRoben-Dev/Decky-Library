"""Backend tests: WebSocket client, config, and the daemon supervisor against a fake go-librespot."""
import asyncio
import json
import logging
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from spotpanel import config, ws  # noqa: E402
from spotpanel.daemon import Daemon  # noqa: E402

FAKE = os.path.join(HERE, "fake_librespot.py")


class WsTest(unittest.TestCase):
    def test_accept_key_rfc_example(self):
        self.assertEqual(ws.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_masked_frame(self):
        key = b"\x01\x02\x03\x04"
        f = ws.encode_frame(0x1, b"hello", key)
        self.assertEqual(f[0], 0x81)
        self.assertEqual(f[1], 0x80 | 5)
        self.assertEqual(f[2:6], key)
        self.assertEqual(ws.mask(f[6:], key), b"hello")

    def test_long_frame_lengths(self):
        self.assertEqual(ws.encode_frame(0x1, b"x" * 200, b"aaaa")[1], 0x80 | 126)
        self.assertEqual(ws.encode_frame(0x1, b"x" * 70000, b"aaaa")[1], 0x80 | 127)


class ConfigTest(unittest.TestCase):
    def test_clean_prefs(self):
        p = config.clean_prefs({"deviceName": "  My   Ally  ", "toasts": 0, "junk": 1})
        self.assertEqual(p["deviceName"], "My Ally")
        self.assertFalse(p["toasts"])
        self.assertNotIn("junk", p)

    def test_render_helper_config(self):
        y = config.render(4242)
        self.assertIn("  port: 4242", y)
        self.assertIn("  type: device_auth", y)
        self.assertIn("device_type: observer", y)
        self.assertIn("audio_backend: pipe", y)
        self.assertIn("address: 127.0.0.1", y)


class DaemonTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.events = []

        async def on_change(kind, data):
            self.events.append((kind, data))
        self.d = Daemon(FAKE, os.path.join(self.tmp.name, "cfg"), os.path.join(self.tmp.name, "l.log"),
                        self.tmp.name, logging.getLogger("t"), on_change)

    async def asyncTearDown(self):
        await self.d.shutdown()
        self.tmp.cleanup()

    async def wait(self, cond, t=8.0):
        for _ in range(int(t / 0.05)):
            if cond():
                return
            await asyncio.sleep(0.05)
        self.fail("timed out")

    async def test_signed_out_does_not_start(self):
        await self.d.ensure(True)
        await asyncio.sleep(0.3)
        self.assertFalse(self.d.running)
        self.assertIsNone(self.d.account())

    async def test_signin_then_control(self):
        os.environ["FAKE_APPROVE_AFTER"] = "1.0"
        await self.d.ensure(False, signin=True)
        await self.wait(lambda: self.d.running)
        await self.wait(lambda: self.d.port and True)
        code = None
        for _ in range(60):
            code = await self.d.auth_code()
            if code:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(code["code"], "ABCD")
        await self.wait(lambda: self.d.account() == "roben")
        await self.d.refresh()  # what signin_poll does once the account appears
        await self.wait(lambda: self.d.status is not None and self.d.status.get("username") == "roben")
        before = self.d.status["paused"]
        await self.d.call("POST", "/player/playpause")
        await self.wait(lambda: self.d.status and self.d.status["paused"] != before)
        await self.d.call("POST", "/player/volume", {"volume": 33})
        await self.wait(lambda: self.d.status and self.d.status["volume"] == 33)
        await self.d.call("POST", "/player/play", {"uri": "spotify:playlist:abc"})
        await self.wait(lambda: any(k == "track" for k, _ in self.events))
        pl = await self.d.call("GET", "/library/playlists?limit=200")
        self.assertEqual(pl["items"][0]["name"], "Mix")
        # stays up while signed in, and stops cleanly
        await self.d.shutdown()
        self.assertFalse(self.d.running)
        self.assertIsNone(self.d.status)

    async def test_restart_applies_config(self):
        os.makedirs(self.d.config_dir, exist_ok=True)
        json.dump({"credentials": {"username": "roben", "data": "eA=="}}, open(self.d.state_path, "w"))
        await self.d.ensure(True)
        await self.wait(lambda: self.d.running and self.d.status is not None)
        pid = self.d.proc.pid
        await self.d.restart()
        await self.wait(lambda: self.d.running and self.d.proc.pid != pid and self.d.status is not None)

    async def test_refused_keys_stop_the_skip_loop(self):
        os.makedirs(self.d.config_dir, exist_ok=True)
        json.dump({"credentials": {"username": "roben", "data": "eA=="}}, open(self.d.state_path, "w"))
        os.environ["FAKE_REFUSE"] = "1"
        try:
            await self.d.ensure(True)
            await self.wait(lambda: self.d.running and self.d.status is not None)
            await self.d.call("POST", "/player/play", {"uri": "spotify:playlist:abc"})
            await self.wait(lambda: self.d.last_error and "refused" in self.d.last_error)
            await self.wait(lambda: self.d.status and self.d.status["paused"])
            self.assertEqual(sum(1 for k, _ in self.events if k == "error"), 5)
        finally:
            del os.environ["FAKE_REFUSE"]

    async def test_forget_credentials(self):
        os.makedirs(self.d.config_dir, exist_ok=True)
        json.dump({"device_id": "x", "credentials": {"username": "roben", "data": "eA=="}}, open(self.d.state_path, "w"))
        self.assertEqual(self.d.account(), "roben")
        self.d.forget_credentials()
        self.assertIsNone(self.d.account())
        self.assertEqual(json.load(open(self.d.state_path))["device_id"], "x")


FAKE_SOLOIST = os.path.join(HERE, "fake_soloist.py")


def stub_decky(root):
    stub = types.ModuleType("decky")
    stub.DECKY_PLUGIN_SETTINGS_DIR = os.path.join(root, "settings")
    stub.DECKY_PLUGIN_RUNTIME_DIR = os.path.join(root, "runtime")
    stub.DECKY_PLUGIN_LOG_DIR = os.path.join(root, "logs")
    stub.DECKY_USER_HOME = root
    stub.logger = logging.getLogger("decky")
    stub.emitted = []

    async def emit(ev, *a):
        stub.emitted.append((ev, a))
    stub.emit = emit
    sys.modules["decky"] = stub
    os.makedirs(stub.DECKY_PLUGIN_LOG_DIR)
    return stub


def install_fake_soloist(runtime):
    d = os.path.join(runtime, "soloist")
    os.makedirs(d, exist_ok=True)
    import shutil as sh
    sh.copy(FAKE_SOLOIST, os.path.join(d, "soloist"))
    os.chmod(os.path.join(d, "soloist"), 0o755)
    json.dump({"etag": "x", "installed": __import__("time").time(), "checked": __import__("time").time()},
              open(os.path.join(d, "build.json"), "w"))


class SoloistTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from spotpanel import soloist
        self.mod = soloist
        self.tmp = tempfile.TemporaryDirectory()
        self.events = []

        async def on_change(kind, data):
            self.events.append((kind, data))
        self.s = soloist.Soloist(os.path.join(self.tmp.name, "rt"), os.path.join(self.tmp.name, "data"),
                                 os.path.join(self.tmp.name, "s.log"), self.tmp.name, None, logging.getLogger("s"), on_change)
        self.s.api_key = "goodkeygoodkeygoodkey"
        self.s.device_name = "ROG Ally"

    async def asyncTearDown(self):
        await self.s.shutdown()
        self.tmp.cleanup()

    async def wait(self, cond, t=8.0):
        for _ in range(int(t / 0.05)):
            if cond():
                return
            await asyncio.sleep(0.05)
        self.fail("timed out")

    async def test_install_from_archive(self):
        import tarfile, io
        arc = os.path.join(self.tmp.name, "soloist_release_x86_64.tar.gz")
        with tarfile.open(arc, "w:gz") as tf:
            data = b"#!/bin/sh\necho soloist\n"
            ti = tarfile.TarInfo("soloist_release/soloist"); ti.size = len(data); ti.mode = 0o755
            tf.addfile(ti, io.BytesIO(data))
        self.mod.BUILD_URL = "file://" + arc
        self.assertFalse(self.s.installed)
        await self.s.install()
        self.assertTrue(self.s.installed)
        self.assertTrue(os.access(self.s.binary, os.X_OK))
        self.assertIsNone(self.s.download)

    async def test_pair_and_control(self):
        install_fake_soloist(os.path.join(self.tmp.name, "rt"))
        os.environ["FAKE_PAIR_AFTER"] = "0.5"
        await self.s.ensure(True)
        await self.wait(lambda: self.s.running and self.s.ws is not None)
        self.assertFalse(self.s.logged_in)
        with self.assertRaises(RuntimeError):
            await self.s.command("play")
        await self.wait(lambda: self.s.logged_in)
        self.assertTrue(self.s.paired_before())
        await self.s.command("play", uri="spotify:playlist:abc")
        await self.wait(lambda: (self.s.status() or {}).get("track") and not self.s.status()["paused"])
        st = self.s.status()
        self.assertEqual(st["track"]["name"], "Song")
        self.assertEqual(st["track"]["artist_names"], ["Artist"])
        self.assertEqual(st["track"]["album_cover_url"], "https://i/c.jpg")
        self.assertEqual(st["context_name"], "Mix")
        self.assertGreaterEqual(st["track"]["position"], 5000)
        await self.s.command("set_volume", volume=30)
        await self.wait(lambda: self.s.status()["volume"] == 30)
        await self.s.command("set_repeat_context", enabled=False)
        await self.s.command("set_repeat_track", enabled=True)
        await self.wait(lambda: self.s.status()["repeat_track"])
        with self.assertRaises(RuntimeError):
            await self.s.command("play", uri="spotify:bad:1")
        self.assertTrue(any(k == "track" for k, _ in self.events))

    async def test_bad_key_reports_error(self):
        install_fake_soloist(os.path.join(self.tmp.name, "rt"))
        self.s.api_key = "badkeybadkeybadkey"
        await self.s.ensure(True)
        await self.wait(lambda: self.s.last_error and "invalid api key" in self.s.last_error)

    async def test_no_key_does_not_start(self):
        install_fake_soloist(os.path.join(self.tmp.name, "rt"))
        self.s.api_key = None
        await self.s.ensure(True)
        await asyncio.sleep(0.2)
        self.assertFalse(self.s.running)


class PluginTest(unittest.IsolatedAsyncioTestCase):
    """main.py with a stub decky module, fake Soloist and fake go-librespot."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.decky = stub_decky(self.tmp.name)
        sys.path.insert(0, ROOT)
        import importlib
        import main
        self.main = importlib.reload(main)
        self.p = self.main.Plugin()
        self.p.binary = FAKE
        self.p.helper.binary = FAKE

    async def asyncTearDown(self):
        await self.p._unload()
        self.tmp.cleanup()

    async def test_setup_flow(self):
        os.environ["FAKE_PAIR_AFTER"] = "0.3"
        os.environ["FAKE_APPROVE_AFTER"] = "0.3"
        s = await self.p.get_state()
        self.assertTrue(s["ok"])
        self.assertFalse(s["hasKey"]); self.assertFalse(s["installed"]); self.assertIsNone(s["account"])
        self.assertFalse((await self.p.set_key("nope"))["ok"])
        self.assertTrue((await self.p.set_key("  goodkeygoodkey goodkey \n"))["ok"])
        self.assertEqual(oct(os.stat(self.p.key_path).st_mode & 0o777), "0o600")
        self.assertEqual(self.p.sol.api_key, "goodkeygoodkeygoodkey")
        install_fake_soloist(self.decky.DECKY_PLUGIN_RUNTIME_DIR)
        await self.p.reload_key()
        for _ in range(100):
            if self.p.sol.logged_in:
                break
            await asyncio.sleep(0.05)
        self.assertTrue((await self.p.get_state())["paired"])
        self.assertFalse((await self.p.play("javascript:alert(1)"))["ok"])
        self.assertTrue((await self.p.play("spotify:playlist:abc", True))["ok"])
        self.assertTrue((await self.p.player("volume", 250))["ok"])
        for _ in range(100):
            st = self.p.sol.status()
            if st and st["volume"] == 100 and st["shuffle_context"]:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(self.p.sol.status()["volume"], 100)
        self.assertTrue(self.p.sol.status()["shuffle_context"])
        self.assertTrue((await self.p.player("repeat", "track"))["ok"])
        self.assertFalse((await self.p.player("repeat", "sideways"))["ok"])
        self.assertTrue((await self.p.player("playpause"))["ok"])
        # library needs the helper's sign-in
        self.assertFalse((await self.p.library("playlists"))["ok"])
        await self.p.signin_start()
        for _ in range(100):
            r = await self.p.signin_poll()
            if r.get("account"):
                break
            await asyncio.sleep(0.05)
        self.assertEqual(r["account"], "roben")
        lib = await self.p.library("playlists")
        self.assertTrue(lib["ok"], lib)
        self.assertEqual(lib["items"][0]["folder"], "F")
        self.assertTrue((await self.p.liked("spotify:track:t1"))["liked"])
        self.assertTrue(any(e == "sp_update" for e, _ in self.decky.emitted))
        # sign out unpairs Soloist but keeps the key, and forgets the library sign-in
        self.assertTrue((await self.p.sign_out())["ok"])
        s = await self.p.get_state()
        self.assertIsNone(s["account"]); self.assertTrue(s["hasKey"])
        self.assertFalse(os.path.exists(os.path.join(self.p.sol.data_dir, "session")))


if __name__ == "__main__":
    unittest.main()
