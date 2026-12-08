"""Message framing shared by the harness and the Dolphin bridge.

Every message is a 4-byte big-endian length, then a JSON header of that
length. If the header has "payload_len", that many raw bytes follow
(used for frame pixels). Standard library only: this module is also
imported by the Python embedded in Dolphin.
"""

import json
import struct

PORT = 47615


def encode(header, payload=b""):
    if payload:
        header = dict(header, payload_len=len(payload))
    body = json.dumps(header).encode("utf-8")
    return struct.pack(">I", len(body)) + body + payload


class Reader:
    """Accumulates bytes and yields complete (header, payload) messages."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data

    def messages(self):
        out = []
        while True:
            if len(self.buf) < 4:
                return out
            n = struct.unpack(">I", self.buf[:4])[0]
            if len(self.buf) < 4 + n:
                return out
            header = json.loads(self.buf[4:4 + n].decode("utf-8"))
            p = header.get("payload_len", 0)
            if len(self.buf) < 4 + n + p:
                return out
            payload = bytes(self.buf[4 + n:4 + n + p])
            del self.buf[:4 + n + p]
            out.append((header, payload))
