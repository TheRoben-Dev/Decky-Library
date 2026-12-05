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
        p = config.clean_prefs({"bitrate": 123, "deviceName": "  My   Ally  ", "toasts": 0, "junk": 1})
        self.assertEqual(p["bitrate"], 320)
        self.assertEqual(p["deviceName"], "My Ally")
        self.assertFalse(p["toasts"])
        self.assertNotIn("junk", p)

    def test_render_quotes_name(self):
        p = config.clean_prefs({"deviceName": 'Ally: "x" # y', "bitrate": 160, "normalise": False})
        y = config.render(p, 4242, "unix:/run/user/1000/pulse/native")
        self.assertIn('device_name: "Ally: \\"x\\" # y"', y)
        self.assertIn("  port: 4242", y)
        self.assertIn("  type: device_auth", y)
        self.assertIn("bitrate: 160", y)
        self.assertIn("normalisation_disabled: true", y)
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
        self.d.prefs = config.clean_prefs({"deviceName": "Renamed"})
        await self.d.restart()
        await self.wait(lambda: self.d.running and self.d.proc.pid != pid and self.d.status and self.d.status["device_name"] == "Renamed")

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


class PluginTest(unittest.IsolatedAsyncioTestCase):
    """main.py with a stub decky module."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        stub = types.ModuleType("decky")
        stub.DECKY_PLUGIN_SETTINGS_DIR = os.path.join(self.tmp.name, "settings")
        stub.DECKY_PLUGIN_RUNTIME_DIR = os.path.join(self.tmp.name, "runtime")
        stub.DECKY_PLUGIN_LOG_DIR = os.path.join(self.tmp.name, "logs")
        stub.DECKY_USER_HOME = self.tmp.name
        stub.logger = logging.getLogger("decky")
        self.emitted = []

        async def emit(ev, *a):
            self.emitted.append((ev, a))
        stub.emit = emit
        sys.modules["decky"] = stub
        os.makedirs(stub.DECKY_PLUGIN_LOG_DIR)
        sys.path.insert(0, ROOT)
        import importlib
        import main
        self.main = importlib.reload(main)
        self.p = self.main.Plugin()
        self.p.binary = FAKE
        self.p.d.binary = FAKE

    async def asyncTearDown(self):
        await self.p._unload()
        self.tmp.cleanup()

    async def test_flow(self):
        os.environ["FAKE_APPROVE_AFTER"] = "0.3"
        s = await self.p.get_state()
        self.assertTrue(s["ok"]); self.assertIsNone(s["account"])
        self.assertFalse((await self.p.play("javascript:alert(1)"))["ok"])
        self.assertFalse((await self.p.player("rm -rf"))["ok"])
        await self.p.signin_start()
        for _ in range(100):
            r = await self.p.signin_poll()
            if r.get("account"):
                break
            await asyncio.sleep(0.05)
        self.assertEqual(r["account"], "roben")
        for _ in range(100):
            if self.p.d.status:
                break
            await asyncio.sleep(0.05)
        self.assertTrue((await self.p.player("volume", 250))["ok"])
        for _ in range(100):
            if self.p.d.status and self.p.d.status["volume"] == 100:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(self.p.d.status["volume"], 100)  # clamped
        lib = await self.p.library("playlists")
        self.assertEqual(lib["items"][0]["folder"], "F")
        self.assertTrue((await self.p.liked("spotify:track:t1"))["liked"])
        self.assertTrue(any(e == "sp_update" for e, _ in self.emitted))
        r = await self.p.set_prefs({"bitrate": 96})
        self.assertEqual(r["prefs"]["bitrate"], 96)
        self.assertEqual(json.load(open(self.p.prefs_path))["bitrate"], 96)
        self.assertTrue((await self.p.sign_out())["ok"])
        self.assertIsNone((await self.p.get_state())["account"])
        self.assertFalse(self.p.d.running)


if __name__ == "__main__":
    unittest.main()
