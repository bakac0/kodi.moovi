"""Capture-backed Moovi API transport. No provider data is logged or persisted."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import ipaddress
import json
import os
from pathlib import Path
import re
from socket import SHUT_RDWR
import ssl
import stat
from threading import Lock
from urllib.parse import urlencode, urlsplit


ORIGIN_SHA256 = "5e554dd24af39b0154edc7dc8c9e5d1c5636327057633a09721eb7326a413741"
CHANNEL_ID = re.compile(r"[1-9][0-9]{0,15}")
RATING = re.compile(r"[0-9]{1,2}")
SESSION_ID = re.compile(r"[A-Za-z0-9._~+/-]{1,1024}={0,2}")
DNS_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}", re.I | re.ASCII)
MAX_RESPONSE = 8 * 1024 * 1024


class ProviderError(Exception):
    """Only raise with a static, safe-to-report code."""


@dataclass(frozen=True)
class Channel:
    cid: str
    title: str
    groups: tuple[str, ...]
    logo: str
    archive_days: int

    @property
    def tvg_id(self):
        return f"moovi.{self.cid}"


def https_url(value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,8192}", value) \
            or any(c in value for c in '\\|"<>#'):
        raise ProviderError("unsafe-https-url")
    try:
        parts = urlsplit(value)
        hostname = parts.hostname or ""
        if (parts.scheme != "https" or not DNS_NAME.fullmatch(hostname)
                or parts.username is not None or parts.port not in (443, None)
                or hostname.endswith((".localhost", ".local", ".internal"))):
            raise ValueError
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            return parts
    except ValueError:
        pass
    raise ProviderError("unsafe-https-url")


def validate_origin(value):
    parts = https_url(value)
    if (parts.path or parts.query or parts.port is not None
            or sha256(value.encode("ascii")).hexdigest() != ORIGIN_SHA256):
        raise ProviderError("unexpected-api-origin")
    return parts.hostname


def channel_allowed(hidden, locked, channel_rating, max_age):
    return (type(hidden) is int and hidden == 0 and type(locked) is int and locked == 0
            and isinstance(channel_rating, str) and RATING.fullmatch(channel_rating) is not None
            and int(channel_rating) <= max_age)


def parse_program(row):
    # Capture clock and now-playing metadata independently corroborate positions 2 and 3.
    if (not isinstance(row, list) or len(row) != 5 or type(row[0]) is not int
            or not isinstance(row[1], str) or not row[1].strip()
            or any(type(v) is not int for v in row[2:]) or not 0 < row[2] < row[3] < 4102444800):
        raise ProviderError("program-shape")
    return row[2], row[3], row[1]


def parse_lineup(data, max_age):
    categories, channels = data.get("categories"), data.get("channels")
    if not isinstance(categories, list) or not isinstance(channels, list):
        raise ProviderError("lineup-shape")
    labels = {c["id"]: c["name"] for c in categories if isinstance(c, dict)
              and isinstance(c.get("id"), str) and isinstance(c.get("name"), str)}
    lineup = {}
    seen = set()
    for row in channels:
        if not isinstance(row, dict):
            raise ProviderError("lineup-shape")
        cid, title, groups = row.get("id"), row.get("name"), row.get("category_list")
        if not isinstance(cid, str) or not CHANNEL_ID.fullmatch(cid) or cid in seen:
            raise ProviderError("lineup-channel-id")
        seen.add(cid)
        if (not channel_allowed(row.get("is_hidden"), row.get("is_parent_control"),
                                row.get("parent_control"), max_age)
                or not isinstance(title, str) or not title.strip()
                or not isinstance(row.get("url"), str) or not row["url"]):
            continue
        group_names = tuple(dict.fromkeys(labels[g] for g in groups
                                         if isinstance(g, str) and g in labels)) \
            if isinstance(groups, list) else ()
        logo = row.get("icon")
        try:
            if "?" in logo or not https_url(logo).path:
                logo = ""
        except (TypeError, ProviderError):
            logo = ""
        depth = row.get("record_depth")
        # Only used by the bridge after explicit confirmation of the provider's units.
        days = depth // 24 if (row.get("has_archive_for_user") == "1"
                               and row.get("has_archive") == "1"
                               and type(depth) is int and 24 <= depth <= 366 * 24) else 0
        lineup[cid] = Channel(cid, title, group_names, logo, days)
    return lineup


def load_credentials(path: Path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o077):
                raise ProviderError("credentials-not-private")
            data = json.loads(stream.read(16385))
            if info.st_size > 16384:
                raise ValueError
        if not isinstance(data, dict):
            raise ValueError
        origin, cid, password = (data.get(key) for key in ("api_origin", "client_id", "password"))
        if not all(isinstance(s, str) and 0 < len(s) <= 1024 for s in (cid, password)):
            raise ValueError
        cid.encode("utf-8")
        password.encode("utf-8")
        return validate_origin(origin), cid, password
    except (OSError, ValueError, RecursionError):
        raise ProviderError("credentials-unreadable-or-invalid") from None


class MooviAPI:
    def __init__(self, credentials: Path):
        self._credentials = credentials
        self._session = None
        self._login_lock = Lock()
        self._login_failed = False
        self._socket_lock = Lock()
        self._sockets = set()
        self._stopping = False

    def _configure(self, host):
        self._host = host
        try:
            self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            self._tls.load_default_certs()
        except (OSError, ValueError):
            raise ProviderError("tls-configuration") from None

    @classmethod
    def from_session(cls, origin, session):
        api = cls(None)
        api._configure(validate_origin(origin))
        api._session = session
        return api

    @classmethod
    def sign_in(cls, origin, cid, password):
        api = cls(None)
        api._configure(validate_origin(origin))
        return api._authenticate(cid, password)

    def _authenticate(self, cid, password):
        data = self._get("/api/login", {"client_id": cid, "password": password})
        session, profile = data.get("sessionId"), data.get("current_profile")
        if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
            raise ProviderError("login-session-shape")
        age = profile.get("age_rating") if isinstance(profile, dict) else None
        if not isinstance(age, str) or not RATING.fullmatch(age) or profile.get("time_limit") != "0":
            raise ProviderError("unsupported-profile-policy")
        return session, age

    def cancel_pending(self):
        with self._socket_lock:
            self._stopping = True
            sockets = tuple(self._sockets)
        for sock in sockets:
            try:
                sock.shutdown(SHUT_RDWR)
            except OSError:
                pass

    def _get(self, path, params, session=None):
        # HTTPSConnection uses the exact pinned origin, no ambient proxy/cookies/redirects.
        with self._socket_lock:
            if self._stopping:
                raise ProviderError("bridge-stopping")
        connection = HTTPSConnection(self._host, timeout=8, context=self._tls)
        connection.auto_open = False
        sock = None
        headers = {"Accept": "application/json", "Referer": f"https://{self._host}/"}
        if session is not None:
            headers.update({"session-id": session, "Cookie": f"sessionId={session}"})
        try:
            connection.connect()
            sock = connection.sock
            with self._socket_lock:
                if self._stopping:
                    raise ProviderError("bridge-stopping")
                self._sockets.add(sock)
            connection.request("GET", f"{path}?{urlencode(params)}", headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ProviderError(f"upstream-http-{response.status}")
                body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise ProviderError("response-too-large")
            data = json.loads(body)
        except (OSError, HTTPException, ValueError, RecursionError):
            raise ProviderError("upstream-transport-or-json") from None
        finally:
            connection.close()
            with self._socket_lock:
                self._sockets.discard(sock)
        if not isinstance(data, dict) or type(data.get("error")) is not int or data["error"] != 0:
            raise ProviderError("upstream-api-rejected")
        return data

    def _login(self):
        with self._login_lock:
            if self._session is not None:
                return self._session
            if self._login_failed:
                raise ProviderError("login-latched-until-restart")
            self._login_failed = True
            host, cid, password = load_credentials(self._credentials)
            self._configure(host)
            self._session = self._authenticate(cid, password)
            return self._session

    def channels(self):
        session, age = self._login()
        data = self._get("/api/channel/list", {"full": "1", "age_rating": age}, session)
        return parse_lineup(data, int(age))

    def programs(self, cid):
        session, _ = self._login()
        data = self._get("/api/program/listall", {"cid": cid}, session)
        if not isinstance(data.get("programs"), list):
            raise ProviderError("programs-shape")
        return tuple(parse_program(row) for row in data["programs"])

    def playback(self, cid, start=None):
        session, _ = self._login()
        path, params = "/api/channel/url", {"cid": cid}
        if start is not None:
            path = "/api/channel/record_url"
            params["time_start"] = start
        data = self._get(path, params, session)
        if type(data.get("status")) is not int or data["status"] != 0:
            raise ProviderError("playback-rejected")
        value = data.get("url")
        https_url(value)
        return value
