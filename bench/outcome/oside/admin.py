"""Minimal client for OpenTTD's admin port (TCP, bound to 127.0.0.1 only).

Packet: uint16 total size (little endian, header included), uint8 type, payload.
Strings are NUL-terminated UTF-8. Packet numbers are those of the public admin
protocol documentation (docs/admin_network.md of OpenTTD); every one used here
was checked against the running lab build (see the probe log in the report).
"""
from __future__ import annotations

import json
import queue
import socket
import struct
import threading
import time

ADMIN_JOIN, ADMIN_QUIT, ADMIN_UPDATE_FREQUENCY, ADMIN_POLL = 0, 1, 2, 3
ADMIN_RCON, ADMIN_GAMESCRIPT, ADMIN_PING = 5, 6, 7

SERVER_NAMES = {
    100: "FULL", 101: "BANNED", 102: "ERROR", 103: "PROTOCOL", 104: "WELCOME",
    105: "NEWGAME", 106: "SHUTDOWN", 107: "DATE", 108: "CLIENT_JOIN",
    109: "CLIENT_INFO", 110: "CLIENT_UPDATE", 111: "CLIENT_QUIT",
    112: "CLIENT_ERROR", 113: "COMPANY_NEW", 114: "COMPANY_INFO",
    115: "COMPANY_UPDATE", 116: "COMPANY_REMOVE", 117: "COMPANY_ECONOMY",
    118: "COMPANY_STATS", 119: "CHAT", 120: "RCON", 121: "CONSOLE",
    122: "CMD_NAMES", 123: "CMD_LOGGING_OLD", 124: "GAMESCRIPT",
    125: "RCON_END", 126: "PONG", 127: "CMD_LOGGING", 128: "AUTH_REQUEST",
    129: "ENABLE_ENCRYPTION",
}
UPD_DATE, UPD_CONSOLE, UPD_CMD_NAMES, UPD_CMD_LOGGING, UPD_GAMESCRIPT = 0, 6, 7, 8, 9
FREQ_POLL, FREQ_DAILY, FREQ_AUTOMATIC = 0x01, 0x02, 0x40


def _s(text: str) -> bytes:
    return text.encode("utf-8") + b"\0"


class Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def u8(self):
        v = self.d[self.i]; self.i += 1; return v

    def u16(self):
        v = struct.unpack_from("<H", self.d, self.i)[0]; self.i += 2; return v

    def u32(self):
        v = struct.unpack_from("<I", self.d, self.i)[0]; self.i += 4; return v

    def u64(self):
        v = struct.unpack_from("<Q", self.d, self.i)[0]; self.i += 8; return v

    def s(self):
        j = self.d.index(b"\0", self.i)
        v = self.d[self.i:j].decode("utf-8", "replace"); self.i = j + 1; return v

    def rest(self):
        v = self.d[self.i:]; self.i = len(self.d); return v


class AdminClient:
    """Receives on a background thread; every packet gets a perf_counter_ns stamp."""

    def __init__(self, port: int, password: str, name: str = "outcome-runner", host: str = "127.0.0.1"):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.q: "queue.Queue[tuple[int,str,dict]]" = queue.Queue()
        self.listeners = []          # callables(t_ns, kind, fields) run on the receive thread
        self.closed = False
        self._send(ADMIN_JOIN, _s(password) + _s(name) + _s("1.0"))
        self.thread = threading.Thread(target=self._recv_loop, daemon=True)
        self.thread.start()

    # ---- sending
    def _send(self, ptype: int, payload: bytes = b""):
        self.sock.sendall(struct.pack("<HB", len(payload) + 3, ptype) + payload)

    def update(self, kind: int, freq: int):
        self._send(ADMIN_UPDATE_FREQUENCY, struct.pack("<HH", kind, freq))

    def poll(self, kind: int, d1: int = 0xFFFFFFFF):
        self._send(ADMIN_POLL, struct.pack("<BI", kind, d1))

    def rcon(self, command: str):
        self._send(ADMIN_RCON, _s(command))

    def gamescript(self, obj: dict):
        self._send(ADMIN_GAMESCRIPT, _s(json.dumps(obj, separators=(",", ":"))))

    def ping(self, token: int):
        self._send(ADMIN_PING, struct.pack("<I", token))

    def quit(self):
        try:
            self._send(ADMIN_QUIT)
        except OSError:
            pass

    # ---- receiving
    def _recv_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("admin port closed")
            buf += chunk
        return buf

    def _recv_loop(self):
        self.sock.settimeout(None)
        try:
            while True:
                size, ptype = struct.unpack("<HB", self._recv_exact(3))
                body = self._recv_exact(size - 3)
                t = time.perf_counter_ns()
                kind = SERVER_NAMES.get(ptype, f"T{ptype}")
                fields = self._decode(kind, Reader(body))
                for fn in self.listeners:
                    fn(t, kind, fields)
                self.q.put((t, kind, fields))
        except (ConnectionError, OSError) as e:
            self.closed = True
            self.q.put((time.perf_counter_ns(), "CLOSED", {"error": str(e)}))

    @staticmethod
    def _decode(kind: str, r: Reader) -> dict:
        try:
            if kind == "PROTOCOL":
                return {"version": r.u8(), "raw": r.rest().hex()}
            if kind == "WELCOME":
                return {"server_name": r.s(), "revision": r.s(), "dedicated": r.u8(),
                        "map_name": r.s(), "seed": r.u32(), "landscape": r.u8(),
                        "start_date": r.u32(), "map_x": r.u16(), "map_y": r.u16()}
            if kind == "DATE":
                return {"date": r.u32()}
            if kind == "RCON":
                return {"colour": r.u16(), "text": r.s()}
            if kind == "RCON_END":
                return {"command": r.s()}
            if kind == "CONSOLE":
                return {"origin": r.s(), "text": r.s()}
            if kind == "GAMESCRIPT":
                txt = r.s()
                try:
                    return {"json": json.loads(txt)}
                except ValueError:
                    return {"text": txt}
            if kind == "PONG":
                return {"token": r.u32()}
            if kind == "CMD_LOGGING":
                return {"client": r.u32(), "company": r.u8(), "cmd": r.u16(),
                        "data_hex": r.rest().hex()}
            if kind == "CMD_NAMES":
                names = []
                while r.i < len(r.d) and r.u8():
                    names.append((r.u16(), r.s()))
                return {"names": names}
            if kind == "ERROR":
                return {"code": r.u8()}
        except Exception as e:  # undecodable: keep the bytes, say so
            return {"decode_error": str(e), "raw": r.d.hex()}
        return {"raw": r.d.hex()}

    def wait_for(self, pred, timeout: float):
        """Return the first queued packet with pred(kind, fields) true; others are dropped."""
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("admin wait timed out")
            try:
                t, kind, f = self.q.get(timeout=left)
            except queue.Empty:
                raise TimeoutError("admin wait timed out")
            if kind == "CLOSED":
                raise ConnectionError(f.get("error"))
            if pred(kind, f):
                return t, kind, f

    def rcon_collect(self, command: str, timeout: float = 15.0):
        """Send one console command; return (t_sent, t_end, lines)."""
        lines = []
        t0 = time.perf_counter_ns()
        self.rcon(command)
        while True:
            t, kind, f = self.wait_for(lambda k, f: k in ("RCON", "RCON_END"), timeout)
            if kind == "RCON":
                lines.append(f["text"])
            else:
                return t0, t, lines

    def close(self):
        self.quit()
        try:
            self.sock.close()
        except OSError:
            pass
