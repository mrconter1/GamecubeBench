"""Developer session: keeps Dolphin running with the bridge in dev mode and
takes one command at a time from devctl.py over a local socket.

    python harness/dev_session.py --game games/x.iso [--config games/configs/x.json] [--state path]

Not part of a benchmark run: dev mode unlocks memory reads and save states,
which the model never gets.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import protocol  # noqa: E402
import window  # noqa: E402
from progress import Progress, load_suite  # noqa: E402
from run import DOLPHIN, USER_DIR, Link, apply_controls, frame_to_png, prepare_user_dir, set_ini  # noqa: E402

CTL_PORT = protocol.PORT + 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", required=True)
    ap.add_argument("--config", default=None, help="suite JSON (room tracker + route)")
    ap.add_argument("--out", default=os.path.join(ROOT, "runs", "dev"))
    ap.add_argument("--human", action="store_true", help="a person plays; the bridge never touches the pad")
    ap.add_argument("--controls", choices=["pc", "keep"], default="keep")
    ap.add_argument("--screen", choices=["laptop", "middle"], default="laptop",
                    help="where the Dolphin window goes (Windows only). laptop: the built-in display of a laptop, in the background without taking focus; middle: the primary monitor, maximized and in front. If that display is not found the window stays where it opens")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    prepare_user_dir(args.screen)
    if args.controls == "pc":
        apply_controls(os.path.join(HERE, "controls", "pc_gcpad.ini"))
        set_ini(os.path.join(USER_DIR, "Config", "Dolphin.ini"), "Interface", "CursorVisibility", "0")
    env = dict(os.environ, RTGB_HARNESS_DIR=HERE, RTGB_RUN_DIR=args.out, RTGB_DEV="1")
    if args.human:
        env["RTGB_HUMAN"] = "1"
    if args.config:
        env["RTGB_GAME_CONFIG"] = os.path.abspath(args.config)
        fm = load_suite(args.config).get("frame_ms")
        if fm:
            env["RTGB_FRAME_MS"] = str(fm)
    env.pop("OPENROUTER_API_KEY", None)
    proc = subprocess.Popen([DOLPHIN, "-u", USER_DIR, "-b", "-e", os.path.abspath(args.game),
                             "--script", os.path.join(HERE, "dolphin_bridge.py")], env=env)
    window.start_placing(proc.pid, args.screen, maximize=args.screen == "middle",
                         front=args.screen == "middle")
    if args.controls == "pc":
        import pad_overlay
        area = window.work_area(args.screen)
        if area:
            pad_overlay.Overlay(area)
    link = Link(protocol.PORT)
    link.wait_for("hello", timeout_s=30)
    events_log = open(os.path.join(args.out, "events.jsonl"), "a", encoding="utf-8")
    progress = Progress(load_suite(args.config)) if args.config else None

    def rooms():
        out = []
        for h in sorted([m for m, _ in link.drain("room")] + [m for m, _ in link.drain("entities")],
                        key=lambda m: m["frame"]):
            events_log.write(json.dumps(h) + "\n")
            events_log.flush()
            lines = progress.on_message(h) if progress else [str(h)]
            for line in lines:
                print(line, flush=True)
            out += lines
        return out

    ctl = socket.socket()
    ctl.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ctl.bind(("127.0.0.1", CTL_PORT))
    ctl.listen(4)
    print(f"dev session ready on {CTL_PORT}", flush=True)

    shot = 0
    try:
        while proc.poll() is None:
            ctl.settimeout(1.0)
            try:
                c, _ = ctl.accept()
            except socket.timeout:
                rooms()
                continue
            with c:
                c.settimeout(None)
                cmd = json.loads(c.makefile().readline())
                kind = cmd.get("cmd")
                try:
                    if kind == "frame":
                        link.send({"type": "want_frame"})
                        h, p = link.wait_for("frame")
                        png, img = frame_to_png(h, p, 1.0)
                        shot += 1
                        name = cmd.get("name") or f"{shot:04d}_{h['frame_time_ms']}"
                        path = os.path.join(args.out, name + ".png")
                        img.save(path)
                        res = {"path": path, "frame_time_ms": h["frame_time_ms"], "held": h["held"]}
                    elif kind == "actions":
                        link.send({"type": "actions", "relative": True, "answer_id": 0,
                                   "actions": cmd["actions"]})
                        res, _ = link.wait_for("ack")
                    elif kind == "wait":
                        time.sleep(cmd["ms"] / 1000)
                        res = {"slept_ms": cmd["ms"]}
                    elif kind == "rooms":
                        res = rooms()
                    elif kind == "quit":
                        c.sendall(b'{"ok": true}\n')
                        break
                    else:  # dump, read, save_state, load_state
                        link.send(dict(cmd, type=kind))
                        res, _ = link.wait_for("dev_result", timeout_s=600)
                    c.sendall((json.dumps({"ok": True, "result": res}) + "\n").encode())
                except Exception as e:
                    c.sendall((json.dumps({"ok": False, "error": repr(e)}) + "\n").encode())
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
