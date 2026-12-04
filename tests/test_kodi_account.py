import os
import http.client
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from moovi_api import ProviderError, validate_origin


class KodiAccountTests(unittest.TestCase):
    def test_package_origin_and_credentials_preflight(self):
        from kodi_addon.provider_origin import API_ORIGIN
        from kodi_addon.account import valid_input

        self.assertTrue(validate_origin(API_ORIGIN))
        for cid, password in (("", ""), (" ", "p"), ("id", "\t"), ("id", "x" * 4097)):
            self.assertFalse(valid_input(cid, password))
        self.assertTrue(valid_input("id", " p "))

    def test_store_reopens_replaces_and_forgets_session(self):
        from kodi_addon.account_store import AccountStore

        with TemporaryDirectory() as temp:
            root = Path(temp) / "account"
            store = AccountStore(root)
            store.check_protection()
            self.assertIsNone(store.read())
            session = ("offline-check-session", "12")
            store.save(session)
            saved = store.read()
            self.assertEqual(AccountStore(root).decode(saved), session)
            if os.name == "nt":
                self.assertNotIn(session[0].encode(), saved)
            else:
                self.assertEqual(root.stat().st_mode & 0o777, 0o700)
                self.assertEqual((root / "session").stat().st_mode & 0o777, 0o600)
            store.save(("another-local-session", "10"))
            self.assertNotEqual(store.read(), saved)
            store.save(None)
            self.assertEqual(AccountStore(root).read(), b"")
            self.assertIsNone(store.decode(b""))

    def test_action_lock_rejects_concurrent_action(self):
        from kodi_addon.account_store import AccountStore

        with TemporaryDirectory() as temp:
            root = Path(temp) / "account"
            with AccountStore(root).action():
                with self.assertRaises(ProviderError):
                    with AccountStore(root).action():
                        self.fail("overlapping account action")
            with AccountStore(root).action():
                pass

    def test_replacement_and_logout_invalidate_cached_state(self):
        from kodi_addon.account_store import AccountStore
        from kodi_addon.service import KodiBridge
        from moovi_api import MooviAPI

        with TemporaryDirectory() as temp:
            root = Path(temp) / "account"
            store = AccountStore(root)
            legacy = MooviAPI(root / "legacy.json")
            with KodiBridge(0, legacy, store=store) as bridge:
                initial = bridge.request_state()
                self.assertIs(initial.api, legacy)
                store.save(("offline-session-one", "12"))
                first = bridge.request_state()
                self.assertIsNot(first, initial)
                self.assertTrue(initial.stopping.is_set())
                store.save(("offline-session-two", "12"))
                second = bridge.request_state()
                self.assertTrue(first.stopping.is_set())
                self.assertIsNot(first, second)
                store.save(None)
                self.assertIsNone(bridge.request_state().api)
                self.assertTrue(second.stopping.is_set())
                self.assertIsNone(bridge.request_state().api)  # No fallback to legacy.

    def test_signed_out_bridge_keeps_health_without_serving_metadata(self):
        from kodi_addon.account_store import AccountStore
        from kodi_addon.service import KodiBridge

        with TemporaryDirectory() as temp:
            store = AccountStore(Path(temp) / "account")
            store.save(None)
            with KodiBridge(0, None, store=store) as bridge:
                worker = Thread(target=bridge.serve_forever)
                worker.start()
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", bridge.server_port, timeout=2)
                    try:
                        for path, code in (("/health", 200), ("/playlist.m3u", 503),
                                           ("/guide.xml", 503), ("/live/1.m3u8", 503),
                                           ("/archive/1/1704067200.m3u8", 404)):
                            conn.request("GET", path)
                            with conn.getresponse() as reply:
                                self.assertEqual(reply.status, code)
                                self.assertIsNone(reply.getheader("Location"))
                                reply.read()
                    finally:
                        conn.close()
                finally:
                    bridge.shutdown()
                    worker.join()
