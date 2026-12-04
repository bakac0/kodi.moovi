"""Kodi profile session storage. Never stores the login password."""

from contextlib import contextmanager
import json
import os
import stat
import tempfile

from moovi_api import ProviderError, RATING, SESSION_ID


def dpapi(data, *, decrypt=False):
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]

    crypt = c.WinDLL("crypt32", use_last_error=True)
    free = c.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [c.c_void_p], c.c_void_p
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    transform.argtypes = [c.POINTER(Blob), c.c_void_p, c.c_void_p, c.c_void_p,
                          c.c_void_p, w.DWORD, c.POINTER(Blob)]
    transform.restype = w.BOOL
    buffer = c.create_string_buffer(data)
    source, result = Blob(len(data), c.addressof(buffer)), Blob()
    try:
        # UI forbidden, no machine scope: a different Windows user cannot decrypt it.
        if not transform(c.byref(source), None, None, None, None, 1, c.byref(result)):
            raise ProviderError("account-protection")
        return c.string_at(result.data, result.size)
    finally:
        c.memset(buffer, 0, len(buffer))
        if result.data:
            c.memset(result.data, 0, result.size)
            free(result.data)


class AccountStore:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "session"

    def _directory(self, create=False):
        if os.name not in ("nt", "posix"):
            raise ProviderError("account-protection")
        if create:
            self.directory.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        parent = self.directory.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or (
            os.name == "posix" and (parent.st_uid != os.getuid() or parent.st_mode & 0o022)
        ) or getattr(parent, "st_file_attributes", 0) & 0x400:
            raise ProviderError("account-protection")
        if create:
            self.directory.mkdir(mode=0o700, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or (
            os.name == "posix" and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700)
        ) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ProviderError("account-protection")

    def _open(self, path, flags):
        fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0), 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (
                os.name == "posix" and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600)
            ):
                raise ProviderError("account-protection")
            return fd
        except BaseException:
            os.close(fd)
            raise

    def read(self):
        try:
            self._directory()
            if os.name == "nt" and getattr(self.path.lstat(), "st_file_attributes", 0) & 0x400:
                raise ProviderError("account-protection")
            with os.fdopen(self._open(self.path, os.O_RDONLY), "rb") as stream:
                data = stream.read(16385)
        except FileNotFoundError:
            return None
        if len(data) > 16384:
            raise ProviderError("account-protection")
        return data

    def decode(self, data):
        if not data:
            return None
        try:
            values = json.loads(dpapi(data, decrypt=True) if os.name == "nt" else data)
        except (ValueError, RecursionError):
            raise ProviderError("account-protection") from None
        if (not isinstance(values, list) or len(values) != 2 or
                not all(isinstance(value, str) for value in values) or
                not SESSION_ID.fullmatch(values[0]) or not RATING.fullmatch(values[1])):
            raise ProviderError("account-protection")
        return tuple(values)

    def save(self, session):
        self._directory(create=True)
        data = b"" if session is None else json.dumps(session).encode("utf-8")
        if data and os.name == "nt":
            data = dpapi(data)
        fd, name = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass

    def check_protection(self):
        if os.name == "nt" and dpapi(dpapi(b"\0"), decrypt=True) != b"\0":
            raise ProviderError("account-protection")

    @contextmanager
    def action(self):
        self._directory(create=True)
        path = self.directory / "action.lock"
        if os.name == "nt" and path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise ProviderError("account-protection")
        fd = self._open(path, os.O_RDWR | os.O_CREAT)
        try:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ProviderError("account-action-busy") from None
            yield
        finally:
            os.close(fd)
