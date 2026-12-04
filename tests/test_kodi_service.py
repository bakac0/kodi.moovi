import http.client
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from moovi_api import MooviAPI, ProviderError


class KodiServiceTests(unittest.TestCase):
    def test_credential_path_rejects_remote_and_non_json_inputs(self):
        from kodi_addon.service import credential_path

        for value in ("", "relative.json", "smb://server/private.json",
                      r"\\server\share\private.json", str(Path.cwd() / ".env")):
            with self.subTest(value=value), self.assertRaises(ProviderError):
                credential_path(value)
        self.assertEqual(credential_path(str(Path.cwd() / "private.json")).suffix, ".json")

    def test_service_health_archive_disabled_and_abort_releases_port(self):
        from kodi_addon.service import KodiBridge, serve_until_abort

        abort = Event()
        with KodiBridge(0, MooviAPI(Path(__file__).parent)) as server:
            port = server.server_port
            worker = Thread(target=serve_until_abort, args=(server, abort.wait))
            worker.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                try:
                    for method, path, expected in (("GET", "/health", 200),
                                                   ("HEAD", "/playlist.m3u", 200),
                                                   ("HEAD", "/guide.xml", 200),
                                                   ("GET", "/archive/1/1704067200.m3u8", 404)):
                        conn.request(method, path)
                        with conn.getresponse() as reply:
                            self.assertEqual(reply.status, expected)
                            self.assertEqual(reply.getheader("Cache-Control"), "no-store")
                            reply.read()
                finally:
                    conn.close()
                with socket.create_connection(("127.0.0.1", port), timeout=2) as idle:
                    idle.sendall(b"GET /health HTTP/1.1\r\n")
                    deadline = monotonic() + 2
                    while monotonic() < deadline:
                        with server._clients_lock:
                            if server._clients:
                                break
                        abort.wait(0.01)
                    else:
                        self.fail("incomplete request was not accepted")
                    began = monotonic()
                    abort.set()
                    worker.join(2)
                    self.assertFalse(worker.is_alive())
                    self.assertLess(monotonic() - began, 2)
                    try:
                        self.assertEqual(idle.recv(1), b"")
                    except ConnectionResetError:
                        pass  # Windows can reset on shutdown with unread request bytes.
            finally:
                abort.set()
                worker.join()
        with KodiBridge(port, MooviAPI(Path(__file__).parent)) as rebound:
            self.assertEqual(rebound.server_port, port)

    def test_port_conflict_does_not_share_standalone_port(self):
        from kodi_addon.service import KodiBridge
        from moovi_bridge import BridgeServer

        with BridgeServer(0, MooviAPI(Path(__file__).parent)) as running:
            with self.assertRaises(OSError):
                with KodiBridge(running.server_port, MooviAPI(Path(__file__).parent)):
                    pass

    def test_micro_package_is_repeatable_and_contains_only_runtime(self):
        from build_kodi_addon import build

        with TemporaryDirectory() as tmp:
            one = build(Path(tmp) / "one")
            two = build(Path(tmp) / "two")
            self.assertEqual(one.read_bytes(), two.read_bytes())
            root = "service.mooviiptv/"
            with ZipFile(one) as package:
                self.assertIsNone(package.testzip())
                self.assertEqual(set(package.namelist()), {root, *(root + name for name in (
                    "addon.xml", "service.py", "moovi_api.py", "moovi_bridge.py",
                    "account.py", "account_store.py", "provider_origin.py",
                    "resources/settings.xml", "resources/language/resource.language.en_gb/strings.po"))})
                manifest = ET.fromstring(package.read(root + "addon.xml"))
                self.assertEqual(manifest.get("id"), root[:-1])
                self.assertEqual(manifest.find("./extension[@point='xbmc.service']").get("library"), "service.py")
                self.assertEqual(manifest.find("./extension[@point='xbmc.python.script']").get("library"), "account.py")
                self.assertIsNotNone(manifest.find("./requires/import[@addon='xbmc.python']"))
                settings = ET.fromstring(package.read(root + "resources/settings.xml"))
                self.assertEqual([node.get("id") for node in settings.findall(".//setting")],
                                 ["signin", "signout", "credential_file"])
                self.assertEqual([node.findtext("data") for node in settings.findall(".//setting[@type='action']")],
                                 ["RunScript($ID,signin)", "RunScript($ID,signout)"])
                control = settings.find(".//setting[@id='credential_file']/control")
                self.assertEqual(control.get("format"), "file")
