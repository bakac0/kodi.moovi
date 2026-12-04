import http.client
from pathlib import Path
import threading
import unittest
import xml.etree.ElementTree as ET


class BridgeTests(unittest.TestCase):
    def test_api_origin_is_pinned_before_transmission(self):
        from moovi_api import ProviderError, validate_origin

        for origin in ("https://example.invalid", "http://example.invalid",
                       "https://example.invalid/api/login", "https://127.0.0.1",
                       "https://user@example.invalid", "https://example.invalid:444"):
            with self.subTest(origin=origin), self.assertRaises(ProviderError):
                validate_origin(origin)

    def test_playback_rejects_non_https_userinfo_and_header_injection(self):
        from moovi_api import ProviderError, https_url

        for url in ("http://example.invalid/live", "https://u@example.invalid/live",
                    "https://localhost/live", "https://127.0.0.1/a",
                    "https://example.invalid/a\r\nX-Injected: y",
                    "https://example.invalid\\@elsewhere.invalid/a"):
            with self.subTest(url=url), self.assertRaises(ProviderError):
                https_url(url)

    def test_lineup_access_fails_closed(self):
        from moovi_api import channel_allowed

        self.assertTrue(channel_allowed(0, 0, "12", 12))
        for hidden, locked, rating in ((1, 0, "0"), (0, 1, "0"), (False, 0, "0"),
                                       (0, 0, "13"), (0, 0, None), (0, 0, "-1"),
                                       (0, 0, 0)):
            self.assertFalse(channel_allowed(hidden, locked, rating, 12))

    def test_xmltv_uses_wire_start_stop_and_playlist_identity(self):
        from moovi_api import Channel, parse_program
        from moovi_bridge import playlist, xmltv

        channel = Channel("7", "News & Café", ("A", "B"), "", 0)
        program = parse_program([2, "Music & news", 1704067200, 1704070800, 3600])
        m3u = playlist((channel,), "http://127.0.0.1:8787").decode()
        tree = ET.fromstring(xmltv((channel,), {"7": (program,)}))
        self.assertIn('tvg-id="moovi.7"', m3u)
        self.assertIn('group-title="A;B"', m3u)
        self.assertIn("http://127.0.0.1:8787/live/7.m3u8", m3u)
        self.assertEqual(tree.find("channel").get("id"), "moovi.7")
        node = tree.find("programme")
        self.assertEqual(node.attrib, {"start": "20240101000000 +0000",
                                       "stop": "20240101010000 +0000", "channel": "moovi.7"})
        self.assertEqual(node.findtext("title"), "Music & news")

    def test_playlist_cannot_inject_lines_or_advertise_unverified_archive(self):
        from moovi_api import Channel
        from moovi_bridge import playlist

        channel = Channel("7", 'a"\r\n#EXTINF:malicious', ("News",), "", 7)
        without = playlist((channel,), "http://127.0.0.1:8787").decode()
        with_archive = playlist((channel,), "http://127.0.0.1:8787", True).decode()
        self.assertEqual(sum(line.startswith("#EXTINF:") for line in without.splitlines()), 1)
        self.assertNotIn("catchup=", without)
        self.assertIn('catchup-days="7"', with_archive)
        self.assertIn('/archive/7/{utc}.m3u8"', with_archive)

    def test_program_rejects_non_epoch_or_reversed_intervals(self):
        from moovi_api import ProviderError, parse_program

        for start, stop in ((1704067200000, 1704070800000), (1704070800, 1704067200),
                            ("1704067200", 1704070800), (0, 1704070800)):
            with self.subTest(start=start, stop=stop), self.assertRaises(ProviderError):
                parse_program([2, "Music", start, stop, 3600])

    def test_archive_start_must_be_in_advertised_past_window(self):
        from moovi_bridge import in_archive_window

        self.assertTrue(in_archive_window(113600, 1, 200000))
        self.assertFalse(in_archive_window(113599, 1, 200000))
        self.assertFalse(in_archive_window(200000, 1, 200000))
        self.assertFalse(in_archive_window(199999, 0, 200000))

    def test_real_loopback_server_rejects_unsafe_requests_before_api(self):
        from moovi_api import MooviAPI
        from moovi_bridge import BridgeServer

        # A directory cannot be opened as a credential file if routing regresses.
        with BridgeServer(0, MooviAPI(Path(__file__).parent)) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            port = server.server_port
            try:
                for method, path, host, status in (
                    ("GET", "/health", f"127.0.0.1:{port}", 200),
                    ("HEAD", "/health", f"127.0.0.1:{port}", 200),
                    ("HEAD", "/playlist.m3u", f"127.0.0.1:{port}", 200),
                    ("HEAD", "/guide.xml", f"127.0.0.1:{port}", 200),
                    ("GET", "/health", "localhost.invalid", 400),
                    ("GET", "http://elsewhere.invalid/health", f"127.0.0.1:{port}", 404),
                    ("GET", "/live/7.m3u8?auth=x", f"127.0.0.1:{port}", 404),
                    ("GET", "/archive/7/1704067200.m3u8", f"127.0.0.1:{port}", 404),
                    ("HEAD", "/live/7.m3u8", f"127.0.0.1:{port}", 405),
                ):
                    with self.subTest(method=method, path=path, status=status):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                        try:
                            conn.request(method, path, headers={"Host": host})
                            response = conn.getresponse()
                            self.assertEqual(response.status, status)
                            self.assertEqual(response.getheader("Cache-Control"), "no-store")
                            body = response.read()
                            if method == "HEAD":
                                self.assertEqual(body, b"")
                            elif path == "/health" and status == 200:
                                self.assertEqual(body, b"ok\n")
                        finally:
                            conn.close()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    conn.putrequest("GET", "/health", skip_host=True)
                    conn.putheader("Host", f"127.0.0.1:{port}")
                    conn.putheader("Host", "elsewhere.invalid")
                    conn.endheaders()
                    self.assertEqual(conn.getresponse().status, 400)
                finally:
                    conn.close()
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
