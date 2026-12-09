"""Dump the SNES work RAM (128 KB) for save states of a run, for finding
progress counters. Dev tool only.

    python harness/bizhawk_dump.py runs/<run> runs/dev-snes/<out> [--every N]
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bizhawk  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--port", type=int, default=47690)
    args = ap.parse_args()
    run = os.path.abspath(args.run)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    cfg = json.load(open(os.path.join(run, "config.json"), encoding="utf-8"))
    states = sorted(f for f in os.listdir(os.path.join(run, "states")))[::args.every]
    server = bizhawk.BizHawkLink.listen(args.port)
    proc = subprocess.Popen(bizhawk.command(cfg["game"], args.port))
    try:
        link = bizhawk.BizHawkLink(server)
        link.wait_for("hello", timeout_s=60)
        link.send({"type": "config", "human": True, "run_dir": out.replace("\\", "/")})
        for i, s in enumerate(states):
            link.send({"type": "load_state", "path": os.path.join(run, "states", s).replace("\\", "/")})
            link.wait_for("dev_result", timeout_s=30)
            path = os.path.join(out, s[:-4] + ".bin").replace("\\", "/")
            link.send({"type": "dump", "path": path})
            link.wait_for("dev_result", timeout_s=60)
            if i % 50 == 0:
                print(f"{i}/{len(states)}", flush=True)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
