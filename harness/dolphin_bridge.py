"""Runs inside Dolphin (Felk's scripting build), started with --script.

It owns the game clock and the controller:
- counts emulated frames; game time = frames * 1001/60 ms (NTSC),
- applies the model's timed holds on the exact frame they are due,
- re-sends the full controller state every frame (the scripting API's
  override only lasts one frame),
- captures a frame when the harness says the model is free (rule 3).

The emulator is never paused or slowed down by this script: the socket is
polled without blocking once per frame (rule 1).
"""

import os
import socket
import sys
import time
import traceback

sys.path.insert(0, os.environ.get("RTGB_HARNESS_DIR", "."))

from dolphin import controller, event  # noqa: E402

import protocol  # noqa: E402

FRAME_MS = 1001 / 60  # 16.683 ms, NTSC GameCube
BUTTONS = ["A", "B", "X", "Y", "Z", "Start", "Up", "Down", "Left", "Right", "L", "R"]
STICKS = {"MAIN": ("StickX", "StickY"), "C": ("CStickX", "CStickY")}

LOG_PATH = os.path.join(os.environ.get("RTGB_RUN_DIR", "."), "bridge.log")


def log(msg):
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


class Bridge:
    def __init__(self):
        self.frame = 0
        self.held = {}  # button -> since_ms
        self.sticks = {name: (0.0, 0.0, 0.0) for name in STICKS}  # x, y, since_ms
        self.schedule = []  # [t_ms, kind, name, value], sorted by t_ms
        self.want_frame = False
        self.frame_hooked = False

        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", int(os.environ.get("RTGB_PORT", protocol.PORT))))
        self.server.listen(1)
        self.server.setblocking(False)
        self.conn = None
        self.reader = protocol.Reader()
        log("bridge started")

    # ---- clock -------------------------------------------------------
    def now_ms(self):
        return self.frame * FRAME_MS

    # ---- socket ------------------------------------------------------
    def poll(self):
        if self.conn is None:
            try:
                self.conn, _ = self.server.accept()
                self.conn.setblocking(False)
                log("harness connected")
                self.send({"type": "hello", "frame_time_ms": round(self.now_ms())})
            except BlockingIOError:
                return
        while True:
            try:
                data = self.conn.recv(1 << 16)
            except BlockingIOError:
                break
            except OSError as e:
                log(f"connection lost: {e}")
                self.conn = None
                return
            if not data:
                log("harness disconnected")
                self.conn = None
                return
            self.reader.feed(data)
        for header, _ in self.reader.messages():
            self.handle(header)

    def send(self, header, payload=b""):
        if self.conn is None:
            return
        self.conn.setblocking(True)  # local socket, a frame is ~1 MB: about a millisecond
        try:
            self.conn.sendall(protocol.encode(header, payload))
        finally:
            self.conn.setblocking(False)

    def handle(self, msg):
        kind = msg.get("type")
        if kind == "want_frame":
            self.want_frame = True
        elif kind == "actions":
            self.accept_actions(msg.get("actions", []), msg.get("answer_id"))
        else:
            log(f"unknown message {kind}")

    # ---- rules 4-7 -----------------------------------------------------
    def accept_actions(self, actions, answer_id):
        now = self.now_ms()
        new = []
        dropped = 0
        for a in actions:
            try:
                if "hold" in a:
                    name = a["hold"]
                    start = float(a.get("from", now))
                    end = a.get("to")
                    if end is not None and float(end) <= now:
                        dropped += 1  # rule 5: entirely in the past
                        continue
                    new.append([max(start, now), "press", name, None])
                    if end is not None:
                        new.append([float(end), "release", name, None])
                elif "release" in a:
                    new.append([max(float(a.get("at", now)), now), "release", a["release"], None])
                elif "stick" in a:
                    name = a["stick"].upper()
                    if name not in STICKS:
                        continue
                    start = float(a.get("from", now))
                    end = a.get("to")
                    if end is not None and float(end) <= now:
                        dropped += 1
                        continue
                    x = max(-1.0, min(1.0, float(a.get("x", 0))))
                    y = max(-1.0, min(1.0, float(a.get("y", 0))))
                    new.append([max(start, now), "stick", name, (x, y)])
                    if end is not None:
                        new.append([float(end), "stick", name, (0.0, 0.0)])
            except (KeyError, TypeError, ValueError) as e:
                log(f"bad action {a!r}: {e}")
        # Rule 6: the new answer replaces everything still waiting. A hold
        # that has already started keeps its scheduled end unless the new
        # answer mentions the same button or stick (a jump in progress
        # finishes like a human's would, unless the model overrides it).
        touched = {e[2] for e in new}
        kept = [e for e in self.schedule
                if e[1] in ("release", "stick") and e[2] not in touched
                and (e[2] in self.held or (e[1] == "stick" and e[3] == (0.0, 0.0)))]
        self.schedule = sorted(kept + new, key=lambda e: e[0])
        self.send({"type": "ack", "answer_id": answer_id, "frame_time_ms": round(now),
                   "scheduled": len(new), "dropped_past": dropped})

    def apply_due(self):
        now = self.now_ms()
        while self.schedule and self.schedule[0][0] <= now:
            _, kind, name, value = self.schedule.pop(0)
            if kind == "press":
                if name in BUTTONS and name not in self.held:
                    self.held[name] = now
            elif kind == "release":
                self.held.pop(name, None)
            elif kind == "stick":
                self.sticks[name] = (value[0], value[1], now)

    def controller_state(self):
        state = {b: (b in self.held) for b in BUTTONS}
        for name, (kx, ky) in STICKS.items():
            x, y, _ = self.sticks[name]
            state[kx] = x
            state[ky] = y
        # A fully pressed L/R on a real pad also reads as a full analog trigger.
        state["TriggerLeft"] = 1.0 if "L" in self.held else 0.0
        state["TriggerRight"] = 1.0 if "R" in self.held else 0.0
        return state

    def held_summary(self):
        out = {b: round(t) for b, t in self.held.items()}
        for name, (x, y, t) in self.sticks.items():
            if x or y:
                out[f"stick {name}"] = {"x": x, "y": y, "since": round(t)}
        return out

    # ---- per-frame hooks ---------------------------------------------
    def on_frameadvance(self):
        try:
            self.frame += 1
            self.poll()
            self.apply_due()
            controller.set_gc_buttons(0, self.controller_state())
            # This build refuses on_framedrawn(None), so the hook cannot be
            # removed again: register it once, on first need, and gate it
            # with want_frame.
            if self.want_frame and not self.frame_hooked:
                event.on_framedrawn(self.on_framedrawn)
                self.frame_hooked = True
        except Exception:
            log(traceback.format_exc())

    def on_framedrawn(self, width, height, data):
        try:
            if not self.want_frame:
                return
            self.want_frame = False
            self.send({"type": "frame", "width": width, "height": height,
                       "frame_time_ms": round(self.now_ms()), "frame": self.frame,
                       "held": self.held_summary()}, bytes(data))
        except Exception:
            log(traceback.format_exc())


bridge = Bridge()
event.on_frameadvance(bridge.on_frameadvance)
