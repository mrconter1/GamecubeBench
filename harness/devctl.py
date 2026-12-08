"""Send one command to a running dev_session.py and print the reply.

    python harness/devctl.py frame
    python harness/devctl.py actions '[{"hold": "A", "from": 0, "to": 150}]'
    python harness/devctl.py wait 2000
    python harness/devctl.py save_state path.sav | load_state path.sav
    python harness/devctl.py dump path.bin
    python harness/devctl.py read '[["0x80000000", "u32"]]'
    python harness/devctl.py rooms | quit
    python harness/devctl.py write_u32 0x8045BA58 0x1   (dev only: emulator RAM)
"""

import json
import socket
import sys

PORT = 47616


def h(v):
    if isinstance(v, list):
        return [h(x) for x in v]
    return int(v, 16) if isinstance(v, str) and v.lower().startswith("0x") else v


def main():
    kind = sys.argv[1]
    cmd = {"cmd": kind}
    arg = sys.argv[2] if len(sys.argv) > 2 else None
    if kind == "actions":
        cmd["actions"] = json.loads(arg)
    elif kind == "wait":
        cmd["ms"] = int(arg)
    elif kind in ("save_state", "load_state", "dump"):
        cmd["path"] = arg
    elif kind == "read":
        cmd["reads"] = [[h(a), t] for a, t in json.loads(arg)]
    elif kind == "write_u32":
        cmd["addr"], cmd["value"] = h(arg), h(sys.argv[3])
    elif kind == "frame" and arg:
        cmd["name"] = arg
    s = socket.create_connection(("127.0.0.1", PORT))
    s.sendall((json.dumps(cmd) + "\n").encode())
    print(s.makefile().readline().strip())


if __name__ == "__main__":
    main()
