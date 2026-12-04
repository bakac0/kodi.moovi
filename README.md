# Moovi IPTV Bridge for Kodi

Moovi IPTV Bridge is a Kodi 21 Omega companion service for stock **IPTV Simple Client**. It provides the playlist and guide on loopback, and Kodi plays the real provider streams directly. A Moovi subscription is required.

## Install v1.1.0

1. Build the ZIP below, or use `service.mooviiptv-1.1.0.zip` if it has been published separately as a release asset. No ZIP is tracked in the source tree.
2. In Kodi, choose **Add-ons → Add-on browser → Install from zip file** and open the ZIP. Stop any previous standalone bridge before using the add-on; only one bridge may use port `8787`.
3. Open **My add-ons → Services → Moovi IPTV Bridge → Configure → Setup → Sign in**. Enter the Moovi client ID and masked password. No credential file is needed for native sign-in.
4. In stock IPTV Simple Client, set the remote M3U URL to `http://127.0.0.1:8787/playlist.m3u` and the remote XMLTV URL to `http://127.0.0.1:8787/guide.xml`. If those URLs are already set, keep them. Reload IPTV Simple after signing in.

See the [Kodi setup guide](docs/kodi-addon.md) for sign-out, upgrading from a protected file, rollback, and storage details. Archive is disabled in the add-on. If the saved session stops working, sign in again; there is no automatic re-login.

## Build and test from source

Use Python 3.10+ and GNU Make. No Python packages are needed.

```sh
make test
make build
```

On Windows, use `make test build PYTHON=py`. Without Make, run `py -B -m unittest discover -s tests -v` and `py -B build_kodi_addon.py` on Windows, or replace `py` with `python3` on Linux.

The local artifact is `dist/service.mooviiptv-1.1.0.zip`. Its SHA-256 is `2AEFC3D5D80B744E32E30A00C230E314332558CDE79504ADE3410C1744E3CCC3`. The builder includes only the add-on runtime and metadata. CI runs offline unit checks and builds the ZIP; it does not upload or publish it.

## Standalone alternative

The standalone `moovi_bridge.py` CLI and [`deploy/moovi-bridge.service`](deploy/moovi-bridge.service) remain available. Do not run them alongside the Kodi service. The standalone command takes `--credentials PATH` pointing to an existing protected local UTF-8 JSON with string fields `api_origin`, `client_id`, and `password`. Use the exact pinned origin defined in `kodi_addon/provider_origin.py`, and keep the JSON outside this source tree. On POSIX, the protected file must not grant access to group or others; on Windows, restrict its NTFS ACL and don't use a share.

For systemd, install `moovi_api.py` and `moovi_bridge.py` under `/opt/moovi-bridge/` and use the provided unit. Its `LoadCredential` source is `/etc/moovi-bridge/moovi.json`; protect that file and its parent directory before supplying values. `/health` confirms that the bridge is listening without making a provider request.

## Release limits

Offline checks do not prove this ZIP's in-Kodi settings UI, live sign-in, or playback. Linux ARM64 deployment has not been verified. The published source should not contain credential files, session state, HAR captures, or raw logs. Keep the loopback service off the LAN and do not share signed media URLs or raw Kodi logs.
