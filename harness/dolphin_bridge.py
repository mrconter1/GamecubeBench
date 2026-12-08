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

from dolphin import controller, event, gui, memory, savestate  # noqa: E402

import protocol  # noqa: E402

# Game clock per emulated frame: NTSC 1001/60 ms by default; PAL 50 Hz games set
# RTGB_FRAME_MS=20 through their suite ("frame_ms").
FRAME_MS = float(os.environ.get("RTGB_FRAME_MS", 1001 / 60))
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
        self.tracker = load_tracker()
        self.last_room = None
        self.entities = None  # editor id -> active flag, from the game's object list
        log(f"bridge started (dev={DEV}, room tracker={'on' if self.tracker else 'off'})")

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
        elif kind == "timer":  # human mode: countdown shown in the overlay
            global TIMER_END_MS
            TIMER_END_MS = self.now_ms() + msg["seconds"] * 1000
        elif kind == "actions":
            actions = msg.get("actions", [])
            if msg.get("relative"):  # scripted play: times are ms from now
                base = self.now_ms()
                actions = [{k: (v + base if k in ("from", "to", "at") and v is not None else v)
                            for k, v in a.items()} for a in actions]
            self.accept_actions(actions, msg.get("answer_id"))
        elif kind in DEV_COMMANDS and (DEV or kind == "load_state" or (HUMAN and kind == "save_state")):
            try:
                result = DEV_COMMANDS[kind](self, msg)
                self.send({"type": "dev_result", "cmd": kind, "ok": True, "result": result,
                           "frame_time_ms": round(self.now_ms())})
            except Exception as e:
                self.send({"type": "dev_result", "cmd": kind, "ok": False, "error": repr(e)})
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
            if HUMAN:
                self.record_input()
                if OVERLAY:
                    draw_overlay(self.now_ms(), getattr(self, "last_input", {}))
            else:
                controller.set_gc_buttons(0, self.controller_state())
            if self.tracker and "counter_addr" in self.tracker and self.frame % 25 == 0:
                self.track_counter()
            if self.tracker and "text_ptr_addr" in self.tracker and self.frame % 25 == 12:
                self.track_text_ptr()
            if self.tracker and "chapter_text_addr" in self.tracker and self.frame % 25 == 6:
                self.track_chapter()
            if self.tracker and self.frame % 6 == 0 and "counter_addr" not in self.tracker:
                if "script_path_addr" in self.tracker:
                    if self.frame % 30 == 0:
                        self.track_script()
                else:
                    self.track_room()
            if self.tracker and "object_list_ptr" in self.tracker and self.frame % 30 == 15:
                self.track_entities()
            # This build refuses on_framedrawn(None), so the hook cannot be
            # removed again: register it once, on first need, and gate it
            # with want_frame.
            if self.want_frame and not self.frame_hooked:
                event.on_framedrawn(self.on_framedrawn)
                self.frame_hooked = True
        except Exception:
            log(traceback.format_exc())

    def track_text_ptr(self):
        """Scoring only. A pointer to the hint/objective text on screen
        (Spider-Man 2): report a new text once it reads the same twice."""
        p = memory.read_u32(self.tracker["text_ptr_addr"])
        if not (0x80000000 <= p < 0x81800000):
            return
        chars = []
        for k in range(96):
            c = memory.read_u8(p + k)
            if c == 0:
                break
            chars.append(chr(c) if 32 <= c < 127 else " ")
        text = " ".join("".join(chars).split())
        stable = text == getattr(self, "pending_text", None)
        self.pending_text = text
        if (stable and len(text) >= 8 and text != getattr(self, "last_text", None)
                and "ERROR TEXT" not in text):  # "GT ERROR TEXT": placeholder before the first hint
            self.last_text = text
            log(f"objective '{text}' at {round(self.now_ms())} ms")
            self.send({"type": "objective", "level": 0, "mission": 0, "script": "text",
                       "text": text, "frame_time_ms": round(self.now_ms()), "frame": self.frame})

    def track_chapter(self):
        """Scoring only. "CHAPTER n" text in memory (Spider-Man 2): report a new
        chapter as a "room" (world 0, room = chapter number)."""
        a = self.tracker["chapter_text_addr"]
        raw = bytes(memory.read_u8(a + k) for k in range(16))
        if not raw.startswith(b"CHAPTER "):
            return
        digits = raw[8:].split(b"\x00")[0].strip()
        if not digits.isdigit():
            return
        ch = int(digits)
        if ch != self.last_room:
            self.last_room = ch
            log(f"chapter {ch} at {round(self.now_ms())} ms")
            self.send({"type": "room", "world_id": "0x00000000", "room_id": f"{ch:#010x}", "area_index": ch,
                       "frame_time_ms": round(self.now_ms()), "frame": self.frame})

    def track_counter(self):
        """Scoring only. A score counter in memory (Spider-Man 2: Hero Points);
        report it whenever it changes."""
        v = memory.read_u32(self.tracker["counter_addr"])
        if v != getattr(self, "last_counter", None) and v < 10_000_000:
            self.last_counter = v
            log(f"counter {v} at {round(self.now_ms())} ms")
            self.send({"type": "counter", "value": v, "frame_time_ms": round(self.now_ms()), "frame": self.frame})

    def track_script(self):
        """Scoring only. Games that name their current level/mission in a script
        path (Simpsons: "missions/level01/m3l.mfk", backslashes in memory): read that text and
        report a change as a "room" (world = level, room = level * 16 + mission)."""
        import re
        t = self.tracker
        addr = t["script_path_addr"]
        raw = bytes(memory.read_u8(addr + i) for i in range(t.get("script_path_len", 48)))
        m = re.search(rb"level0(\d).m(\d)", raw)
        if not m:
            return
        level, mission = int(m.group(1)), int(m.group(2))
        if "objective_addr" in t:
            # The objective text on screen (UTF-16BE). Count only real objectives:
            # all-caps instructions of two or more words ("ENTER THE SCHOOL").
            oa = t["objective_addr"]
            chars = []
            for k in range(0, 2 * t.get("objective_len", 64), 2):
                c = (memory.read_u8(oa + k) << 8) | memory.read_u8(oa + k + 1)
                if c == 0:
                    break
                chars.append(chr(c) if 32 <= c < 127 else " ")
            text = " ".join("".join(chars).split())
            stable_prev, self.pending_objective = getattr(self, "pending_objective", None), text
            if text != stable_prev:
                self.pending_objective = text
                text = None  # wait one more read (half a second) for the HUD to finish typing
            text = text or ""
            if (len(text) >= 8 and " " in text and text == text.upper()
                    and re.fullmatch(r"[A-Z0-9 '!,.\-]+", text) and text != getattr(self, "last_objective", None)
                    and text == getattr(self, "pending_objective", None)):
                self.last_objective = text
                script = m.group(0).decode("latin1") + raw[m.end():m.end() + 8].split(b".")[0].decode("latin1")
                log(f"objective '{text}' in {script} at {round(self.now_ms())} ms")
                self.send({"type": "objective", "level": level, "mission": mission, "script": script,
                           "text": text, "frame_time_ms": round(self.now_ms()), "frame": self.frame})
        key = (level, mission)
        if key == self.last_room:
            return
        self.last_room = key
        log(f"script level {level} mission {mission} at {round(self.now_ms())} ms")
        self.send({"type": "room", "world_id": f"{level:#010x}", "room_id": f"{level * 16 + mission:#010x}",
                   "area_index": mission, "frame_time_ms": round(self.now_ms()), "frame": self.frame})

    def track_room(self):
        """Scoring only: memory is read here, never shown to the model (rule 2).
        Sends a "room" message whenever the current world/room changes."""
        t = self.tracker
        w = memory.read_u32(t["world_ptr"])
        if not (0x80000000 <= w < 0x81800000):
            return
        world_id = memory.read_u32(w + t["world_id_offset"])
        idx = memory.read_u32(w + t["current_area_offset"])
        count = memory.read_u32(w + t["area_count_offset"])
        if idx >= count or count > 1000:
            return
        vec = memory.read_u32(w + t["area_vector_offset"])
        area = memory.read_u32(vec + idx * t["area_entry_stride"] + t["area_ptr_in_entry"])
        if not (0x80000000 <= area < 0x81800000):
            return
        room_id = memory.read_u32(area + t["room_id_offset"])
        key = (world_id, room_id)
        if key == self.last_room:
            return
        self.last_room = key
        log(f"room {room_id:#010x} (world {world_id:#010x}, area {idx}) at {round(self.now_ms())} ms")
        self.send({"type": "room", "world_id": f"{world_id:#010x}", "room_id": f"{room_id:#010x}",
                   "area_index": idx, "frame_time_ms": round(self.now_ms()), "frame": self.frame})

    def record_input(self):
        """Human mode: never touch the controller, just report what changed."""
        state = controller.get_gc_buttons(0)
        state = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in state.items()}
        last = getattr(self, "last_input", {})
        diff = {k: v for k, v in state.items() if last.get(k) != v}
        if diff:
            self.last_input = state
            self.send({"type": "input", "changes": diff, "frame_time_ms": round(self.now_ms()),
                       "frame": self.frame})

    def track_entities(self):
        """Scoring only. Every scripted object with an editor id: report when it
        switches on/off, appears or disappears (a gate opening, a node shot)."""
        t = self.tracker
        ol = memory.read_u32(t["object_list_ptr"])
        if not (0x80000000 <= ol < 0x81800000):
            return
        now = {}
        for i in range(1024):
            p = memory.read_u32(ol + 4 + 8 * i)
            if 0x80000000 <= p < 0x81800000:
                eid = memory.read_u32(p + 0xC)
                if eid != 0xFFFFFFFF:
                    now[eid] = bool(memory.read_u8(p + 0x30) & 0x80)
        if self.entities is not None and len(now) > 0:
            changes = []
            for eid in now.keys() | self.entities.keys():
                a, b = self.entities.get(eid), now.get(eid)
                if a != b:
                    changes.append([eid, a, b])
            # A room load swaps hundreds of objects at once; only log real
            # in-room changes, a room change is reported separately.
            if changes and len(changes) < 60:
                self.send({"type": "entities", "changes": changes,
                           "frame_time_ms": round(self.now_ms()), "frame": self.frame})
        self.entities = now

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


DEV = os.environ.get("RTGB_DEV") == "1"
HUMAN = os.environ.get("RTGB_HUMAN") == "1"  # a person plays; the bridge only records
OVERLAY = [l for l in os.environ.get("RTGB_OVERLAY", "").split("|") if l]  # key help for the player


TIMER_END_MS = None


CHAR_W, CHAR_H = 10.5, 17  # Dolphin's ImGui font at this DPI, measured on a screenshot
KEY = 0xFFFFC040  # amber: PC keys


def _label(x, y, text, color=0xFFFFFFFF):
    gui.draw_text((x - CHAR_W * len(text) / 2, y - CHAR_H / 2), color, text)


def draw_overlay(now_ms, pressed):
    """A GameCube controller in the bottom-left corner: the GameCube name on each
    input, the PC key next to it in amber; pressed inputs light up.
    Colours are 0xAARRGGBB. Redrawn every frame."""
    S = 1.3
    w, h = gui.get_display_size()
    ox, oy = 10, h - 10 - 268 * S
    P = lambda x, y: (ox + x * S, oy + y * S)
    on = lambda k: bool(pressed.get(k))
    lit = lambda base, k: 0xFFFFFFFF if on(k) else base
    seg = 32

    def circle(x, y, r, color):
        gui.draw_circle_filled(P(x, y), r * S, color, seg)

    def rect(x1, y1, x2, y2, color, rnd=0):
        gui.draw_rect_filled(P(x1, y1), P(x2, y2), color, rnd * S)

    def text(x, y, t, color=0xFFFFFFFF):
        _label(*P(x, y), t, color)

    rect(0, 0, 362, 268, 0xB0000000, 8)
    if TIMER_END_MS is not None:
        left = max(0, int((TIMER_END_MS - now_ms) / 1000))
        text(181, 12, f"TIME LEFT  {left // 60}:{left % 60:02d}", KEY)

    # shoulders and Z
    rect(25, 30, 145, 52, lit(0xFF8A8A96, "L"), 8)
    text(85, 41, "L", 0xFF000000)
    text(85, 64, "K", KEY)
    rect(217, 30, 337, 52, lit(0xFF8A8A96, "R"), 8)
    text(277, 41, "R", 0xFF000000)
    rect(240, 57, 314, 73, lit(0xFF7B5CD6, "Z"), 6)
    text(255, 65, "Z")
    text(337, 65, "Tab", KEY)
    text(205, 41, "Shift", KEY)

    # body and grips
    body = 0xFF4A4A5E
    rect(22, 80, 340, 188, body, 40)
    circle(78, 192, 44, body)
    circle(284, 192, 44, body)

    # main stick (W/S walk, A/D turn)
    sx, sy = pressed.get("StickX") or 0, pressed.get("StickY") or 0
    circle(78, 122, 30, 0xFF2E2E3A)
    circle(78 + 10 * sx, 122 - 10 * sy, 15, 0xFFB8B8C4)
    text(78, 100, "W", KEY)
    text(78, 145, "S", KEY)
    text(54, 122, "A", KEY)
    text(102, 122, "D", KEY)

    # D-pad (arrow keys)
    cx, cy = 128, 172
    rect(cx - 7, cy - 21, cx + 7, cy + 21, 0xFF2E2E3A, 2)
    rect(cx - 21, cy - 7, cx + 21, cy + 7, 0xFF2E2E3A, 2)
    for k, (dx, dy) in {"Up": (0, -14), "Down": (0, 14), "Left": (-14, 0), "Right": (14, 0)}.items():
        if on(k):
            rect(cx + dx - 6, cy + dy - 6, cx + dx + 6, cy + dy + 6, 0xFFFFFFFF, 2)
    text(cx, cy + 36, "arrows", KEY)

    # Start
    circle(181, 120, 8, lit(0xFFB8B8C4, "Start"))
    text(181, 101, "START")
    text(181, 140, "Enter", KEY)

    # face buttons: GameCube letter inside, PC key outside
    circle(282, 128, 19, lit(0xFF2FB35A, "A"))
    text(282, 128, "A", 0xFF000000)
    text(282, 160, "J", KEY)
    circle(246, 150, 11, lit(0xFFD23B3B, "B"))
    text(246, 150, "B")
    text(212, 162, "Space", KEY)
    circle(318, 112, 11, lit(0xFFC8C8D2, "X"))
    text(318, 112, "X", 0xFF000000)
    text(318, 134, "M", KEY)
    circle(276, 96, 11, lit(0xFFC8C8D2, "Y"))
    text(276, 96, "Y", 0xFF000000)
    text(300, 90, "N", KEY)

    # C-stick (1 up, 2 right, 3 down, 4 left)
    cx2, cy2 = 236, 196
    circle(cx2, cy2, 16, 0xFF2E2E3A)
    circle(cx2 + 6 * (pressed.get("CStickX") or 0), cy2 - 6 * (pressed.get("CStickY") or 0), 10, 0xFFE8C21E)
    text(cx2, cy2, "C", 0xFF000000)
    text(cx2, cy2 - 26, "1", KEY)
    text(cx2 + 26, cy2, "2", KEY)
    text(cx2, cy2 + 26, "3", KEY)
    text(cx2 - 26, cy2, "4", KEY)

    text(181, 254, "Q/E strafe = L + stick", 0xFFD0D0D0)


def resolve(addr_spec):
    """An address is an int, or a pointer chain [base, off1, off2, ...]."""
    if isinstance(addr_spec, int):
        return addr_spec
    addr = addr_spec[0]
    for off in addr_spec[1:]:
        ptr = memory.read_u32(addr)
        if not (0x80000000 <= ptr < 0x81800000):
            return None
        addr = ptr + off
    return addr


def read_value(cond):
    addr = resolve(cond["addr"])
    if addr is None:
        return None
    return {"u8": memory.read_u8, "u16": memory.read_u16, "u32": memory.read_u32,
            "s32": memory.read_s32, "f32": memory.read_f32}[cond.get("type", "u32")](addr)


def load_tracker():
    """Room tracker offsets from the game config (RTGB_GAME_CONFIG, "room_tracker")."""
    path = os.environ.get("RTGB_GAME_CONFIG")
    if not path:
        return None
    import json
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f).get("room_tracker")
    if not cfg:
        return None
    return {k: (int(v, 16) if isinstance(v, str) and v.startswith("0x") else v)
            for k, v in cfg.items() if k != "comment"}


def dev_dump(bridge, msg):
    import array
    start, size = msg.get("start", 0x80000000), msg.get("size", 0x01800000)
    buf = array.array("I", (memory.read_u32(start + i) for i in range(0, size, 4)))
    buf.byteswap()  # read_u32 gives host ints; store big-endian like the console
    with open(msg["path"], "wb") as f:
        buf.tofile(f)
    return {"path": msg["path"], "bytes": size}


def dev_read(bridge, msg):
    return [read_value({"addr": a, "type": t}) for a, t in msg["reads"]]


def dev_save_state(bridge, msg):
    savestate.save_to_file(msg["path"])
    return msg["path"]


def dev_load_state(bridge, msg):
    savestate.load_from_file(msg["path"])
    return msg["path"]


def dev_write_u32(bridge, msg):
    memory.write_u32(msg["addr"], msg["value"])
    return memory.read_u32(msg["addr"])


DEV_COMMANDS = {"write_u32": dev_write_u32, "dump": dev_dump, "read": dev_read,
                "save_state": dev_save_state, "load_state": dev_load_state}

bridge = Bridge()
event.on_frameadvance(bridge.on_frameadvance)
