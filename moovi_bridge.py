"""Loopback-only M3U, XMLTV and on-demand Kodi playback redirects."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import signal
import sys
from threading import Event, Lock
from time import monotonic, time
import xml.etree.ElementTree as ET

from moovi_api import CHANNEL_ID, MooviAPI, ProviderError


LIVE = re.compile(rf"/live/({CHANNEL_ID.pattern})\.m3u8")
ARCHIVE = re.compile(rf"/archive/({CHANNEL_ID.pattern})/([1-9][0-9]{{0,9}})\.m3u8")
XML_ILLEGAL = re.compile(r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
EPG_WORKERS = 6


def display_text(text):
    return " ".join(XML_ILLEGAL.sub(" ", text).split())


def m3u_text(text):
    return display_text(text).replace('"', "'")


def in_archive_window(start, days, now):
    return days > 0 and now - days * 86400 <= start < now


def playlist(channels, base, archive=False, *, inputstream=None):
    lines = ["#EXTM3U"]
    for channel in channels:
        title = m3u_text(channel.title)
        fields = [f'tvg-id="{channel.tvg_id}"']
        if channel.logo:
            fields.append(f'tvg-logo="{channel.logo}"')
        if channel.groups:
            group = ";".join(m3u_text(name).replace(";", " ") for name in channel.groups)
            fields.append(f'group-title="{group}"')
        if archive and channel.archive_days:
            source = f"{base}/archive/{channel.cid}/{{utc}}.m3u8"
            fields += ['catchup="default"', f'catchup-days="{channel.archive_days}"',
                       f'catchup-source="{source}"']
        lines.append(f'#EXTINF:-1 {" ".join(fields)},{title}')
        if inputstream is not None:
            lines.append(f"#KODIPROP:inputstream={inputstream}")
        lines.append(f"{base}/live/{channel.cid}.m3u8")
    return ("\n".join(lines) + "\n").encode()


def xmltv(channels, programs):
    def stamp(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y%m%d%H%M%S +0000")

    root = ET.Element("tv")
    for channel in channels:
        node = ET.SubElement(root, "channel", id=channel.tvg_id)
        ET.SubElement(node, "display-name").text = display_text(channel.title)
        if channel.logo:
            ET.SubElement(node, "icon", src=channel.logo)
    for channel in channels:
        for start, stop, title in programs.get(channel.cid, ()):
            node = ET.SubElement(root, "programme", channel=channel.tvg_id,
                                 start=stamp(start), stop=stamp(stop))
            ET.SubElement(node, "title").text = display_text(title)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


class BridgeState:
    def __init__(self, api, channel_filter=()):
        self.api = api
        self.channel_filter = frozenset(channel_filter)
        self.stopping = Event()
        self._catalog = (0, {})
        self._catalog_lock = Lock()
        self._guide = (0, (), b"")
        self._guide_lock = Lock()

    def lineup(self):
        with self._catalog_lock:
            deadline, catalog = self._catalog
            if monotonic() >= deadline:
                if self.api is None or self.stopping.is_set():
                    raise ProviderError("bridge-stopping")
                catalog = self.api.channels()
                if self.channel_filter:
                    catalog = {cid: channel for cid, channel in catalog.items()
                               if cid in self.channel_filter}
                self._catalog = (monotonic() + 60, catalog)
            return catalog

    def guide(self):
        channels = tuple(self.lineup().values())
        with self._guide_lock:
            deadline, previous, body = self._guide
            if channels == previous and monotonic() < deadline:
                return body
            programs = {}
            cids = tuple(channel.cid for channel in channels)
            with ThreadPoolExecutor(max_workers=EPG_WORKERS) as pool:
                for offset in range(0, len(cids), EPG_WORKERS):
                    if self.stopping.is_set():
                        raise ProviderError("bridge-stopping")
                    batch = cids[offset:offset + EPG_WORKERS]
                    programs.update(zip(batch, pool.map(self.api.programs, batch)))
            body = xmltv(channels, programs)
            self._guide = (monotonic() + 900, channels, body)
            return body

class BridgeServer(BridgeState, ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, port, api, archive=False, channel_filter=()):
        BridgeState.__init__(self, api, channel_filter)
        self.archive = archive
        ThreadingHTTPServer.__init__(self, ("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.base = f"http://{self.host}"

    def request_state(self):
        return self

    def handle_error(self, request, client_address):
        print("bridge: local connection failed", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    server_version = "MooviBridge"
    sys_version = ""
    timeout = 8

    def log_message(self, format, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.respond(code, b"request rejected\n")

    def respond(self, code, body=b"", content_type="text/plain; charset=utf-8", location=None):
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        if location is not None:
            self.send_header("Location", location)
        self.end_headers()
        if getattr(self, "command", None) != "HEAD" and body:
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        bridge = self.server
        if (self.headers.get_all("Host") != [bridge.host]
                or self.headers.get("Origin") not in (None, bridge.base)
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.respond(400, b"invalid local request\n")
            return
        try:
            self.state = bridge.request_state()
            if self.path == "/health":
                self.respond(200, b"ok\n")
            elif self.path == "/playlist.m3u":
                body = b"" if self.command == "HEAD" else playlist(self.state.lineup().values(), bridge.base, bridge.archive)
                self.respond(200, body, "application/vnd.apple.mpegurl; charset=utf-8")
            elif self.path == "/guide.xml":
                body = b"" if self.command == "HEAD" else self.state.guide()
                self.respond(200, body, "application/xml; charset=utf-8")
            elif match := LIVE.fullmatch(self.path):
                self.play(match[1])
            elif bridge.archive and (match := ARCHIVE.fullmatch(self.path)):
                self.play(match[1], int(match[2]))
            else:
                self.respond(404, b"not found\n")
        except ProviderError as error:
            print(f"bridge: {error}", file=sys.stderr)
            self.respond(502, b"provider operation unavailable\n")

    def play(self, cid, start=None):
        if self.command == "HEAD":
            self.respond(405, b"media resolution requires GET\n")
            return
        channel = self.state.lineup().get(cid)
        if channel is None or (start is not None and
                               not in_archive_window(start, channel.archive_days, int(time()))):
            self.respond(404, b"not found\n")
            return
        self.respond(302, location=self.state.api.playback(cid, start))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--credentials", type=Path, help="private credentials JSON file")
    parser.add_argument("--channel", action="append", default=[], metavar="CID",
                        help="restrict playlist, guide and playback to this ID; repeatable")
    parser.add_argument("--record-depth-hours", action="store_true",
                        help="enable catch-up only after independently confirming record_depth is in hours")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1..65535")
    if not all(CHANNEL_ID.fullmatch(cid) for cid in args.channel):
        parser.error("each channel ID must be a positive decimal ID")
    credentials = args.credentials
    if credentials is None and (directory := os.environ.get("CREDENTIALS_DIRECTORY")):
        credentials = Path(directory) / "moovi.json"
    if credentials is None:
        parser.error("provide a private credential file or systemd LoadCredential")

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        with BridgeServer(args.port, MooviAPI(credentials), args.record_depth_hours, args.channel) as bridge:
            print(f"bridge: listening on {bridge.base}", flush=True)
            try:
                bridge.serve_forever()
            except KeyboardInterrupt:
                bridge.stopping.set()
    except OSError:
        print("bridge: could not bind loopback server", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
