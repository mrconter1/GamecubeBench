"""Dev autopilot for Metroid Prime: steer Samus through waypoints using her
position and facing read from memory. Developer tool only (needs a running
dev_session.py); the benchmark model never gets memory.

    python harness/nav.py "x,y" "x,y" ...      # world coordinates of the room

Records every stick command it sends to runs/dev/nav_log.jsonl, so a route
can be replayed later as a fixed, timed input script.
"""

import json
import math
import os
import socket
import sys
import time

PORT = 47616
PLAYER = 0x8045BA54  # g_StateManager + 0x84C -> CPlayer*
WORLD = 0x8045BA58   # g_StateManager + 0x850 -> CWorld*
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def call(cmd):
    s = socket.create_connection(("127.0.0.1", PORT))
    s.sendall((json.dumps(cmd) + "\n").encode())
    r = json.loads(s.makefile().readline())
    s.close()
    if not r.get("ok"):
        raise RuntimeError(r)
    return r["result"]


def state():
    res = call({"cmd": "read", "reads": [
        [[PLAYER, 0x40], "f32"], [[PLAYER, 0x50], "f32"],
        [[PLAYER, 0x38], "f32"], [[PLAYER, 0x48], "f32"], [[WORLD, 0x68], "u32"]]})
    r = res["result"]
    return {"x": r[0], "y": r[1], "fx": r[2], "fy": r[3], "area": r[4], "t": res["frame_time_ms"]}


def stick(x, y, ms, log):
    call({"cmd": "actions", "actions": [{"stick": "MAIN", "x": x, "y": y, "from": 0, "to": ms}]})
    log.write(json.dumps({"t": time.time(), "stick": [round(x, 3), round(y, 3)], "ms": ms}) + "\n")


def angle_to(s, tx, ty):
    dx, dy = tx - s["x"], ty - s["y"]
    cross = s["fx"] * dy - s["fy"] * dx
    dot = s["fx"] * dx + s["fy"] * dy
    return math.atan2(cross, dot), math.hypot(dx, dy)


def main():
    points = [tuple(float(v) for v in p.split(",")) for p in sys.argv[1:]]
    log = open(os.path.join(ROOT, "runs", "dev", "nav_log.jsonl"), "a", encoding="utf-8")
    s = state()
    start_area = s["area"]
    # Calibrate which stick direction turns which way.
    a0, _ = angle_to(s, *points[0])
    stick(1.0, 0.0, 150, log)
    time.sleep(0.3)
    a1, _ = angle_to(state(), *points[0])
    turn_sign = 1 if a1 < a0 else -1  # 1: pushing +x reduces the angle to the target
    print(f"start {s['x']:.1f},{s['y']:.1f} area {start_area} turn_sign {turn_sign}")
    for tx, ty in points:
        for _ in range(400):
            s = state()
            if s["area"] != start_area:
                print(f"area changed to {s['area']} at {s['t']} ms")
                return
            ang, dist = angle_to(s, tx, ty)
            if dist < 3.0:
                print(f"reached {tx},{ty}")
                break
            turn = max(-1.0, min(1.0, turn_sign * ang * 1.5))
            fwd = 1.0 if abs(ang) < 0.35 else 0.0
            stick(turn, fwd, 200, log)
            time.sleep(0.18)
        else:
            print(f"gave up on {tx},{ty} at {s['x']:.1f},{s['y']:.1f}")
            return
    print("all waypoints reached", state())


if __name__ == "__main__":
    main()
