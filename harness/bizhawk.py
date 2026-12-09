"""BizHawk backend (SNES and other non-GameCube systems).

BizHawk's Lua `comm` socket is a client: the harness listens and BizHawk
connects to it (--socket_ip/--socket_port). Every message both ways is
"<byte length> <json>". Frames come as a file path (client.screenshot), which
this module turns into the same (header, payload) shape the Dolphin link gives.
"""

import io
import json
import os
import socket
import time

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EMUHAWK = os.path.join(ROOT, "emulator", "bizhawk", "EmuHawk.exe")

# Keyboard for a human player: D-pad W/A/S/D, face buttons in the SNES diamond
# on I (X, top), J (Y, left), K (B, bottom), L (A, right), shoulders U/O.
SNES_KEYS = {"P1 Up": "W", "P1 Down": "S", "P1 Left": "A", "P1 Right": "D", "P1 Select": "Q",
             "P1 Start": "Enter", "P1 X": "I", "P1 Y": "J", "P1 B": "K", "P1 A": "L",
             "P1 L": "U", "P1 R": "O"}  # face buttons as a diamond on I/J/K/L, shoulders U/O


def prepare_config():
    """Key bindings, no clashing hotkeys, sound off. Edits BizHawk's config.ini."""
    path = os.path.join(ROOT, "emulator", "bizhawk", "config.ini")
    if not os.path.exists(path):
        return  # first run writes it; defctrl.json already carries the SNES keys
    with open(path, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    cfg.setdefault("AllTrollers", {}).setdefault("SNES Controller", {}).update(SNES_KEYS)
    used = {v for v in SNES_KEYS.values()}
    for name, binding in list(cfg.get("HotkeyBindings", {}).items()):
        keys = [k.strip() for k in binding.split(",") if k.strip()]
        if any(k in used for k in keys):
            cfg["HotkeyBindings"][name] = ", ".join(k for k in keys if k not in used)
    cfg["SoundEnabled"] = False
    cfg["DisplayMessages"] = False  # no "screenshot saved" notes over the game
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def command(game, port):
    return [EMUHAWK, f"--lua={os.path.join(HERE, 'bizhawk_bridge.lua')}",
            "--socket_ip=127.0.0.1", f"--socket_port={port}", game]


class BizHawkLink:
    """Same interface as run.Link: send(header), wait_for(kind), drain(kind)."""

    def __init__(self, server, timeout_s=90):
        server.settimeout(timeout_s)
        self.sock, _ = server.accept()
        self.sock.settimeout(None)
        self.buf = bytearray()
        self.pending = []

    @staticmethod
    def listen(port):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(1)
        return s

    def send(self, header):
        body = json.dumps(header).encode("utf-8")
        self.sock.sendall(str(len(body)).encode() + b" " + body)

    def _parse(self):
        while True:
            sp = self.buf.find(b" ")
            if sp <= 0:
                return
            n = int(self.buf[:sp])
            if len(self.buf) < sp + 1 + n:
                return
            body = bytes(self.buf[sp + 1:sp + 1 + n])
            del self.buf[:sp + 1 + n]
            h = json.loads(body.decode("utf-8"))
            payload = b""
            if h.get("type") == "frame" and h.get("path"):
                for _ in range(20):  # the screenshot file can lag a moment
                    try:
                        img = Image.open(h["path"]).convert("RGB")
                        img.load()
                        break
                    except OSError:
                        time.sleep(0.02)
                h["width"], h["height"] = img.size
                payload = img.tobytes()
            self.pending.append((h, payload))

    def _recv(self, block):
        self.sock.setblocking(block)
        try:
            data = self.sock.recv(1 << 20)
        except BlockingIOError:
            return False
        finally:
            self.sock.setblocking(True)
        if not data:
            raise ConnectionError("BizHawk closed the connection")
        self.buf += data
        self._parse()
        return True

    def wait_for(self, kind, timeout_s=10):
        end = time.time() + timeout_s
        while True:
            for i, (h, p) in enumerate(self.pending):
                if h.get("type") == kind:
                    return self.pending.pop(i)
            if time.time() > end:
                raise TimeoutError(f"no {kind} from BizHawk")
            self.sock.settimeout(max(0.05, end - time.time()))
            try:
                data = self.sock.recv(1 << 20)
            except socket.timeout:
                continue
            finally:
                self.sock.settimeout(None)
            if not data:
                raise ConnectionError("BizHawk closed the connection")
            self.buf += data
            self._parse()

    def drain(self, kind):
        while self._recv(False):
            pass
        got = [m for m in self.pending if m[0].get("type") == kind]
        self.pending = [m for m in self.pending if m[0].get("type") != kind]
        return got
