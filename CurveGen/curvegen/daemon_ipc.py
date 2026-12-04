"""A JSON-line connection to eq-daemon (docs/en/ipc_protocol.md).

Linux / macOS: the Unix socket /tmp/eq-daemon.sock. Windows: the named pipe
\\\\.\\pipe\\eq-daemon, opened as a file (the daemon accepts only local
clients of its own user). Strictly request / response: one line out, one
line back.
"""
from __future__ import annotations

import errno
import json
import os
import socket
import sys
import time

DEFAULT_ENDPOINT = r"\\.\pipe\eq-daemon" if sys.platform == "win32" else "/tmp/eq-daemon.sock"


class DaemonUnavailable(OSError):
    """No daemon at the endpoint (not running, or not accepting)."""


class Connection:
    def __init__(self, endpoint: str = DEFAULT_ENDPOINT, timeout: float = 10.0):
        self.endpoint = endpoint
        self._buf = b""
        self._sock = None
        self._pipe = None
        try:
            if endpoint.startswith("\\\\.\\pipe\\") or endpoint.startswith("//./pipe/"):
                self._pipe = self._open_pipe(endpoint, timeout)
            else:
                if not hasattr(socket, "AF_UNIX"):
                    raise DaemonUnavailable(f"{endpoint}: Unix sockets are not available here")
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._sock.settimeout(timeout)
                self._sock.connect(endpoint)
        except (FileNotFoundError, ConnectionRefusedError) as e:
            self.close()
            raise DaemonUnavailable(f"no eq-daemon at {endpoint} ({e.strerror or e})") from None
        except OSError as e:
            self.close()
            raise DaemonUnavailable(f"cannot connect to eq-daemon at {endpoint}: {e}") from None

    @staticmethod
    def _open_pipe(endpoint: str, timeout: float):
        """Open the daemon's pipe, waiting while every instance is busy.

        The daemon serves one client per pipe instance and opens the next one
        after a client connects; a client that arrives in between gets
        ERROR_PIPE_BUSY, which open() reports as EINVAL. That is not "no
        daemon" -- the GUI's NamedPipeClientStream waits through it -- so wait
        too, up to `timeout`. A missing pipe (FileNotFoundError) fails at once.
        """
        deadline = time.monotonic() + timeout
        while True:
            try:
                return open(endpoint, "r+b", buffering=0)
            except OSError as e:
                busy = getattr(e, "winerror", None) == 231 or e.errno == errno.EINVAL
                if isinstance(e, FileNotFoundError) or not busy or time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)

    def _write(self, data: bytes) -> None:
        if self._sock is not None:
            self._sock.sendall(data)
        else:
            view = memoryview(data)
            while view:
                n = self._pipe.write(view)
                view = view[n:]

    def _read(self) -> bytes:
        if self._sock is not None:
            return self._sock.recv(65536)
        return self._pipe.read(65536) or b""

    def readline(self) -> str:
        while b"\n" not in self._buf:
            chunk = self._read()
            if not chunk:
                break
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        return line.decode("utf-8", errors="replace").strip()

    def ask_raw(self, cmd: dict) -> str:
        """Send one command; its reply line, as text."""
        self._write((json.dumps(cmd) + "\n").encode("utf-8"))
        return self.readline()

    def ask(self, cmd: dict) -> dict:
        """Send one command; its reply, parsed ({} if it is not JSON)."""
        try:
            return json.loads(self.ask_raw(cmd))
        except ValueError:
            return {}

    def close(self) -> None:
        for h in (self._sock, self._pipe):
            if h is not None:
                try:
                    h.close()
                except OSError:
                    pass
        self._sock = self._pipe = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def connect(endpoint: str | None = None, timeout: float = 10.0) -> Connection:
    return Connection(endpoint or os.environ.get("EQ_DAEMON_ENDPOINT") or DEFAULT_ENDPOINT,
                      timeout)
