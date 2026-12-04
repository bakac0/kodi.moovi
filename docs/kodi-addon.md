# Moovi IPTV Bridge add-on for Kodi 21 Omega

Install `service.mooviiptv-1.1.0.zip` as a companion to **IPTV Simple Client**. Build it locally in `dist/` using the [build instructions](../README.md#build-and-test-from-source), or obtain the ZIP from a separately published release if available. The file is not tracked in the repository. The service runs inside Kodi and does not replace IPTV Simple or change its settings.

## Install and cut over

1. In Kodi, open **Add-ons → Add-on browser → Install from zip file** and select the verified ZIP. If Kodi requires **Unknown sources**, enable it only long enough to install this trusted local ZIP, then restore your previous setting. Only one bridge can listen on `127.0.0.1:8787`. If the standalone bridge is still running, stop it using its original launcher or service controls, then restart Kodi. Otherwise leave it stopped.
2. Go to **My add-ons → Services → Moovi IPTV Bridge → Configure → Setup → Sign in**. Enter your Moovi client ID, then type your password in the masked prompt. Don't use the clipboard. No provider host, credential file, or separate command is needed. Cancelling either prompt or submitting a blank field sends no login request. A rejected sign-in does not replace a previously saved session.
3. Keep the stock IPTV Simple remote playlist at `http://127.0.0.1:8787/playlist.m3u` and guide at `http://127.0.0.1:8787/guide.xml`. Reload IPTV Simple after sign-in or account replacement to clear its own cached view. Check the channel list, guide, and a live tune. The first guide load can take longer than the playlist.

**Sign out:** Select **Configure → Setup → Sign out**, then confirm. The add-on forgets its local session and stops serving the previous account; no provider logout is sent. Stop any already-playing stream and reload IPTV Simple: the bridge cannot revoke a signed URL already handed to Kodi or clear IPTV Simple's own cache. If Moovi stops accepting a saved session, use **Sign in** again. The add-on doesn't automatically re-login.

**Upgrade from the protected-file version:** An existing, valid legacy path continues to work until the first successful native sign-in or confirmed sign-out. Neither opening the dialog nor a failed replacement changes it. Native state takes precedence; sign-out does not fall back to the old file. The add-on never deletes the user-managed legacy file.

**Rollback:** Sign out if you want to forget the saved session, disable **Moovi IPTV Bridge**, exit Kodi if necessary to release port 8787, then start the original standalone bridge. Keep the same IPTV Simple URLs. Don't downgrade a signed-out profile to an older add-on that still has the legacy path configured: that version does not understand the sign-out state.

## What this release does not change

- Live playlist, XMLTV and lazy playback URL resolution use the same bridge and pinned HTTPS API logic. The first metadata or tune request can contact Moovi; checking `/health` does not. The add-on never advertises or serves archive routes. Archive retention, automatic re-login, and seeking are not enabled or verified by this package.
- Native sign-in saves the provider session and active rating, **not** the password or client ID. Windows uses user-scope DPAPI encryption at rest. Linux uses **plaintext** protected by an owner-only `0700` directory and atomically written `0600` file in the Kodi add-on profile. Storage that fails the checks is not used. Keep the profile under the local OS user's control and out of shared or synchronized folders. Neither mode protects a session from administrators or malicious software running under the same OS user. Sign-out replaces the saved session; it does not securely erase backups or prior disk blocks.
- The legacy path, if used, still points to a plaintext JSON protected by the user. Kodi's loopback service is visible to other local processes; do not expose it to the LAN. Keep HTTP/TLS tracing and Kodi debug logging off. Kodi's media stack can record signed playback URLs, and the provider or its TLS terminator may log the HTTPS login query.
- Shutdown stops accepting requests and cancels established sockets before joining workers. An in-progress system DNS lookup or TCP/TLS setup is not forcibly interruptible and may delay shutdown; this release does not promise a hard shutdown bound for those cases.

## Verification and rebuild

Run `make test build` from the project root (or `make test build PYTHON=py` on Windows). The settings buttons use Omega's [add-on action substitution](https://github.com/xbmc/xbmc/blob/Omega/xbmc/addons/settings/AddonSettings.cpp), [RunScript registration](https://github.com/xbmc/xbmc/blob/Omega/xbmc/interfaces/builtins/AddonBuiltins.cpp), and [masked alphanumeric input](https://github.com/xbmc/xbmc/blob/Omega/xbmc/interfaces/legacy/Dialog.h). Loading this ZIP in Kodi, its settings UI, live sign-in, and service-based playback were not verified in these offline checks.
