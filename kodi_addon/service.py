"""Kodi Omega entry point for the Moovi loopback bridge."""

from pathlib import Path
import socket
from threading import Lock

from moovi_api import MooviAPI, ProviderError, load_credentials
from moovi_bridge import BridgeServer, BridgeState, Handler

if __package__:
    from .account_store import AccountStore
    from .provider_origin import API_ORIGIN
else:
    from account_store import AccountStore
    from provider_origin import API_ORIGIN


def credential_path(value):
    path = Path(value)
    # The setting is a local OS file, not an arbitrary Kodi virtual URL or UNC share.
    if (value.startswith(("//", "\\\\")) or "://" in value or not path.is_absolute()
            or path.suffix.lower() != ".json"):
        raise ProviderError("credentials-not-local-json")
    return path


class KodiHandler(Handler):
    timeout = 1  # A partially sent loopback request must not delay Kodi's abort.

    def respond(self, code, body=b"", content_type="text/plain; charset=utf-8", location=None):
        state = getattr(self, "state", None)
        if code == 502 and state is not None and state.api is None:
            return super().respond(503, b"sign in from Moovi IPTV Bridge settings\n")
        if (state is not None and code in (200, 302)
                and self.path != "/health" and state is not self.server.request_state()):
            return super().respond(503, b"account changed; reload IPTV Simple\n")
        return super().respond(code, body, content_type, location)


class KodiBridge(BridgeServer):
    timeout = 0.2
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, port, api, *, store=None):
        self._clients = set()
        self._clients_lock = Lock()
        self._account_lock = Lock()
        self._store = store
        self._legacy = api
        self._account = BridgeState(None)
        self._revision = object()
        super().__init__(port, api, archive=False)

    def request_state(self):
        if self._store is None:
            return self
        with self._account_lock:
            if self.stopping.is_set():
                return self._account
            try:
                revision = self._store.read()
                if revision == self._revision:
                    return self._account
                if revision is None:
                    api = self._legacy
                else:
                    self._legacy = None  # Native storage, including a sign-out, wins forever in this run.
                    session = self._store.decode(revision)
                    api = MooviAPI.from_session(API_ORIGIN, session) if session else None
            except (ImportError, OSError, ProviderError, ValueError):
                revision, api = False, None  # Fail closed, even if a legacy path was configured.
                self._legacy = None
            if revision != self._revision:
                self._retire(self._account)
                self._account, self._revision = BridgeState(api), revision
            return self._account

    @staticmethod
    def _retire(state):
        state.stopping.set()
        if state.api is not None:
            state.api.cancel_pending()

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def finish_request(self, request, client_address):
        KodiHandler(request, client_address, self)

    def get_request(self):
        connection, address = super().get_request()
        with self._clients_lock:
            self._clients.add(connection)
        return connection, address

    def close_request(self, request):
        with self._clients_lock:
            self._clients.discard(request)
        super().close_request(request)

    def stop(self):
        self.stopping.set()
        with self._account_lock:
            self._retire(self if self._store is None else self._account)
        with self._clients_lock:
            clients = tuple(self._clients)
        for connection in clients:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle_error(self, request, client_address):
        if not self.stopping.is_set():
            super().handle_error(request, client_address)


def serve_until_abort(server, wait_for_abort):
    with server:
        try:
            # Poll on Kodi's service thread; request workers stay in the same process.
            while not wait_for_abort(0.05):
                server.request_state()
                server.handle_request()
        finally:
            server.stop()


def main():
    import xbmc
    import xbmcaddon
    import xbmcgui
    import xbmcvfs

    addon = xbmcaddon.Addon()
    monitor = xbmc.Monitor()

    def notify(message_id):
        if not monitor.abortRequested():
            xbmcgui.Dialog().notification("Moovi IPTV Bridge", addon.getLocalizedString(message_id),
                                          xbmcgui.NOTIFICATION_WARNING, 10000, False)

    if monitor.abortRequested():
        return
    profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    if not Path(profile).is_absolute() or profile.startswith(("//", "\\\\")):
        notify(32013)
        return
    store = AccountStore(Path(profile) / "account")
    legacy = None
    try:
        if store.read() is None:
            value = addon.getSettingString("credential_file")
            if value.startswith("special://"):
                value = xbmcvfs.translatePath(value)
            path = credential_path(value)
            load_credentials(path)
            legacy = MooviAPI(path)
    except (ProviderError, OSError, ValueError):
        pass

    try:
        server = KodiBridge(8787, legacy, store=store)
    except OSError:
        notify(32004)
        return
    if server.request_state().api is None:
        notify(32003)
    serve_until_abort(server, monitor.waitForAbort)


if __name__ == "__main__":
    main()
