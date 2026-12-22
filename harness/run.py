"""GamecubeBench harness: one model plays one game in real time.

    python harness/run.py --game games/mygame.iso --goal "Finish the first level"

Starts Dolphin with the bridge script, then loops: newest frame -> model ->
timed actions -> newest frame, without ever pausing the game.
"""

import argparse
import io
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import protocol  # noqa: E402
import window  # noqa: E402
from model import Player, load_env  # noqa: E402
from progress import Progress, load_suite  # noqa: E402

DOLPHIN = os.path.join(ROOT, "emulator", "dolphin", "Dolphin.exe")
USER_DIR = os.path.join(ROOT, "emulator", "user")

DOLPHIN_INI = """[Analytics]
PermissionAsked = True
Enabled = False
[Interface]
ConfirmStop = False
LockCursor = True
PauseOnFocusLost = False
[AutoUpdate]
UpdateTrack =
[Core]
EmulationSpeed = 1.00000000
"""


def prepare_user_dir(screen="laptop"):
    cfg = os.path.join(USER_DIR, "Config")
    os.makedirs(cfg, exist_ok=True)
    ini = os.path.join(cfg, "Dolphin.ini")
    if not os.path.exists(ini):
        with open(ini, "w", encoding="utf-8") as f:
            f.write(DOLPHIN_INI)
    # No Dolphin hotkeys at all: by default Escape stops the game (and closes it
    # in batch mode), F1-F8 load/save states. An empty profile disables them.
    with open(os.path.join(cfg, "Hotkeys.ini"), "w", encoding="utf-8") as f:
        f.write("[Hotkeys1]\nDevice = DInput/0/Keyboard Mouse\n")
    # Per-game Dolphin settings kept in the repo (e.g. Spider-Man 2: dual core + GPU sync).
    import shutil
    gs = os.path.join(USER_DIR, "GameSettings")
    os.makedirs(gs, exist_ok=True)
    for f in os.listdir(os.path.join(HERE, "gamesettings")):
        shutil.copy(os.path.join(HERE, "gamesettings", f), os.path.join(gs, f))
    # Don't let Dolphin's error pop-ups ("Invalid read from ...") stop a game mid-run.
    set_ini(ini, "Interface", "UsePanicHandlers", "False")
    # Start silent (decided 2026-12-08): volume 0. Raise it here to hear the game.
    for key, value in (("Backend", "Cubeb"), ("Volume", "0"), ("DSPThread", "True")):
        set_ini(ini, "DSP", key, value)
    area = window.work_area(screen)  # render window opens filling that screen
    if area:
        x, y, w, h = area
        for key, value in (("RenderWindowXPos", x), ("RenderWindowYPos", y), ("RenderWindowWidth", w),
                           ("RenderWindowHeight", h), ("RenderWindowAutoSize", "False")):
            set_ini(ini, "Display", key, value)


def frame_to_png(header, payload, scale):
    w, h = header["width"], header["height"]
    n = len(payload)
    if n == w * h * 4:
        img = Image.frombytes("RGBA", (w, h), payload).convert("RGB")
    elif n == w * h * 3:
        img = Image.frombytes("RGB", (w, h), payload)
    else:
        raise ValueError(f"unexpected frame size {n} for {w}x{h}")
    if scale != 1.0:
        # whole-number upscales keep pixel art sharp (each pixel becomes a clean block)
        method = Image.NEAREST if scale > 1 and float(scale).is_integer() else Image.BILINEAR
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), method)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False, compress_level=1)
    return buf.getvalue(), img


class Link:
    def __init__(self, port, timeout_s=90):
        deadline = time.time() + timeout_s
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=2)
                break
            except OSError:
                if time.time() > deadline:
                    raise SystemExit("Dolphin bridge did not open its port; see bridge.log in the run folder")
                time.sleep(0.5)
        self.sock.settimeout(None)
        self.reader = protocol.Reader()
        self.pending = []

    def send(self, header):
        self.sock.sendall(protocol.encode(header))

    def wait_for(self, kind, timeout_s=10):
        self.sock.settimeout(timeout_s)
        try:
            while True:
                for i, (h, p) in enumerate(self.pending):
                    if h.get("type") == kind:
                        return self.pending.pop(i)
                data = self.sock.recv(1 << 20)
                if not data:
                    raise ConnectionError("bridge closed the connection")
                self.reader.feed(data)
                self.pending.extend(self.reader.messages())
        finally:
            self.sock.settimeout(None)

    def drain(self, kind):
        """Return already-received messages of one kind without waiting."""
        self.sock.setblocking(False)
        try:
            while True:
                data = self.sock.recv(1 << 20)
                if not data:
                    break
                self.reader.feed(data)
        except BlockingIOError:
            pass
        finally:
            self.sock.setblocking(True)
        self.pending.extend(self.reader.messages())
        got = [m for m in self.pending if m[0].get("type") == kind]
        self.pending = [m for m in self.pending if m[0].get("type") != kind]
        return got


def set_ini(path, section, key, value):
    """Set one key in an ini file, adding the section or key if missing."""
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
    out, in_sec, done = [], False, False
    for line in lines:
        if line.startswith("["):
            if in_sec and not done:
                out.append(f"{key} = {value}")
                done = True
            in_sec = line.strip() == f"[{section}]"
        elif in_sec and line.split("=")[0].strip() == key:
            line, done = f"{key} = {value}", True
        out.append(line)
    if not done:
        if not in_sec:
            out.append(f"[{section}]")
        out.append(f"{key} = {value}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def apply_controls(mapping_path):
    """Replace the [GCPad1] section of Dolphin's controller config."""
    with open(mapping_path, encoding="utf-8") as f:
        section = "".join(l for l in f if not l.startswith(";"))
    ini = os.path.join(USER_DIR, "Config", "GCPadNew.ini")
    rest = ""
    if os.path.exists(ini):
        with open(ini, encoding="utf-8") as f:
            old = f.read()
        if "[GCPad2]" in old:
            rest = old[old.index("[GCPad2]"):]
    with open(ini, "w", encoding="utf-8") as f:
        f.write(section.rstrip() + "\n" + rest)


def human_session(link, proc, run_dir, minutes, check_rooms, overlay=None):
    """A person plays with their own controls. Records scoring events, every
    controller change, a screenshot and a save state (all of memory) every second."""
    states = os.path.join(run_dir, "states")
    os.makedirs(states, exist_ok=True)
    inputs_log = open(os.path.join(run_dir, "inputs.jsonl"), "w", encoding="utf-8")
    t0 = time.time()
    end = t0 + minutes * 60
    link.send({"type": "timer", "seconds": minutes * 60})
    print(f"YOUR TURN: play for {minutes:g} minutes. Click the Dolphin window first.", flush=True)
    try:
        _human_loop(link, proc, run_dir, check_rooms, inputs_log, states, t0, end, overlay)
    except (ConnectionError, OSError) as e:
        print(f"game window closed ({e.__class__.__name__}); saving what was recorded", flush=True)
    inputs_log.close()
    print("TIME IS UP" if time.time() >= end else "SESSION ENDED EARLY", flush=True)


def _human_loop(link, proc, run_dir, check_rooms, inputs_log, states, t0, end, overlay=None):
    next_shot, next_state, next_note = t0, t0 + 1, t0 + 60
    pressed = {}
    while time.time() < end and proc.poll() is None:
        check_rooms()
        for h, _ in link.drain("input"):
            inputs_log.write(json.dumps(h) + "\n")
            pressed.update(h["changes"])
        inputs_log.flush()
        if overlay:
            overlay.update(pressed, end - time.time())
        now = time.time()
        if now >= next_shot:
            link.send({"type": "want_frame"})
            h, p = link.wait_for("frame")
            _, img = frame_to_png(h, p, 1.0)
            img.save(os.path.join(run_dir, "frames", f"{h['frame_time_ms']:08d}.png"))
            next_shot += 1
        if now >= next_state:
            path = os.path.join(states, f"{int(now - t0):04d}s.sav")  # one per second
            link.send({"type": "save_state", "path": path})
            link.wait_for("dev_result", timeout_s=30)
            next_state += 1
        if now >= next_note:
            print(f"{(end - now) / 60:.0f} min left", flush=True)
            next_note += 60
        time.sleep(0.05)


def _same_suite(run_dir, suite):
    """A running run counts as a duplicate only for the same game."""
    try:
        with open(os.path.join(run_dir, "config.json"), encoding="utf-8") as f:
            other = json.load(f).get("suite")
    except (OSError, ValueError):
        return True
    return os.path.basename(str(other)) == os.path.basename(str(suite))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", default=None, help="path to .iso/.rvz/.gcm/.dol (default: the suite's game)")
    ap.add_argument("--model", default="google/gemini-3.8-flash")
    ap.add_argument("--goal", default=None, help="defaults to the suite's goal")
    ap.add_argument("--minutes", type=float, default=10.0)
    ap.add_argument("--keep-images", type=int, default=0,
                    help="screenshots kept in context (0: all of them)")
    ap.add_argument("--scale", type=float, default=None,
                    help="resize frames before sending (default: the suite's frame_scale, else 1)")
    ap.add_argument("--reasoning", choices=["minimal", "low", "medium", "high"], default=None)
    ap.add_argument("--max-tokens", type=int, default=2000)
    ap.add_argument("--save-frames", action="store_true")
    ap.add_argument("--port", type=int, default=protocol.PORT)
    ap.add_argument("--instance", type=int, default=0,
                    help="run several games at once: instance N gets its own port and Dolphin user folder")
    ap.add_argument("--dolphin", default=DOLPHIN)
    ap.add_argument("--suite", default=None, help="game config JSON (room tracker, route, start state)")
    ap.add_argument("--stop-at-first-checkpoint", action="store_true")
    ap.add_argument("--human", action="store_true",
                    help="a person plays; nothing is sent to a model, everything is recorded")
    ap.add_argument("--screen", choices=["laptop", "middle"], default="laptop",
                    help="where the Dolphin window goes (Windows only). laptop: the built-in display of a laptop, in the background without taking focus; middle: the primary monitor, maximized and in front. If that display is not found the window stays where it opens")
    ap.add_argument("--controls", choices=["pc", "keep"], default="keep",
                    help="pc: keyboard + mouse on GameCube port 1 (harness/controls/pc_gcpad.ini)")
    args = ap.parse_args()
    if args.instance:
        global USER_DIR
        args.port = protocol.PORT + 10 * args.instance
        base = USER_DIR
        USER_DIR = os.path.join(ROOT, "emulator", f"user-{args.instance}")
        if not os.path.exists(USER_DIR):
            import shutil
            shutil.copytree(os.path.join(base, "Config"), os.path.join(USER_DIR, "Config"))
    if args.suite and not os.path.exists(args.suite):
        matches = sorted(f for f in os.listdir(os.path.join(ROOT, "suites")) if f.startswith(args.suite))
        if not matches:
            raise SystemExit(f"no suite named {args.suite} in suites/")
        args.suite = os.path.join(ROOT, "suites", matches[0])
    suite = load_suite(args.suite) if args.suite else None
    if args.game is None:
        if not (suite and suite.get("game")):
            raise SystemExit("--game is required when the suite names no game")
        args.game = os.path.join(ROOT, suite["game"])
    if args.human:
        args.model = "human"
        args.save_frames = True

    load_env(os.path.join(ROOT, ".env"))
    if not os.path.exists(args.dolphin):
        raise SystemExit(f"Dolphin not found at {args.dolphin}; run setup.ps1")
    game = os.path.abspath(args.game)
    if not os.path.exists(game):
        raise SystemExit(f"game not found: {game}")

    for d in os.listdir(os.path.join(ROOT, "runs")):
        rd = os.path.join(ROOT, "runs", d)
        if (d.endswith(args.model.replace("/", "_")) and not args.human
                and not os.path.exists(os.path.join(rd, "progress.json"))
                and time.time() - os.path.getmtime(os.path.join(rd, "turns.jsonl") if os.path.exists(
                    os.path.join(rd, "turns.jsonl")) else rd) < 120
                and _same_suite(rd, args.suite)):
            raise SystemExit(f"{args.model} is already running in runs/{d}; not starting a second one")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = os.path.join(ROOT, "runs", f"{stamp}-{args.model.replace('/', '_')}")
    os.makedirs(run_dir, exist_ok=True)
    if args.save_frames:
        os.makedirs(os.path.join(run_dir, "frames"), exist_ok=True)
    with open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(vars(args) | {"game": game}, f, indent=2)

    goal = args.goal or (suite or {}).get("goal") or "Play the game and make as much progress as you can."
    import model as model_mod
    player = None if args.human else Player(
        args.model, goal, keep_images=args.keep_images, max_tokens=args.max_tokens, reasoning=args.reasoning,
        console="Nintendo GameCube", controller=model_mod.GAMECUBE_CONTROLLER)

    prepare_user_dir(args.screen)
    if args.controls == "pc":
        apply_controls(os.path.join(HERE, "controls", "pc_gcpad.ini"))
        set_ini(os.path.join(USER_DIR, "Config", "Dolphin.ini"), "Interface", "LockCursor", "True")
        # Keyboard-only controls: hide the pointer over the game (ShowCursor enum: 0 = Never).
        set_ini(os.path.join(USER_DIR, "Config", "Dolphin.ini"), "Interface", "CursorVisibility", "0")
    env = dict(os.environ, RTGB_HARNESS_DIR=HERE, RTGB_RUN_DIR=run_dir, RTGB_PORT=str(args.port))
    env.pop("OPENROUTER_API_KEY", None)  # the emulator has no business with the key
    if args.suite:
        env["RTGB_GAME_CONFIG"] = os.path.abspath(args.suite)
        if suite.get("frame_ms"):
            env["RTGB_FRAME_MS"] = str(suite["frame_ms"])
    if args.human:
        env["RTGB_HUMAN"] = "1"
        # (the controller picture is drawn by pad_overlay.py, not inside Dolphin)
    frame_scale = args.scale if args.scale is not None else float((suite or {}).get("frame_scale", 1.0))
    cmd = [args.dolphin, "-u", USER_DIR, "-b", "-e", game,
           "--script", os.path.join(HERE, "dolphin_bridge.py")]
    print("starting:", " ".join(cmd))
    proc = subprocess.Popen(cmd, env=env)
    # laptop: in the background, no focus; middle: maximized and in front, for playing
    window.start_placing(proc.pid, args.screen, maximize=args.screen == "middle",
                         front=args.screen == "middle")

    log = open(os.path.join(run_dir, "turns.jsonl"), "w", encoding="utf-8")
    try:
        link = Link(args.port)
        hello, _ = link.wait_for("hello", timeout_s=30)
        print(f"bridge connected at game time {hello['frame_time_ms']} ms")
        start_ms = hello["frame_time_ms"]
        if suite and suite.get("start_state"):
            link.send({"type": "load_state", "path": os.path.join(ROOT, suite["start_state"])})
            res, _ = link.wait_for("dev_result", timeout_s=60)
            if not res.get("ok"):
                raise SystemExit(f"could not load start state: {res}")
            start_ms = res["frame_time_ms"]
            print(f"start state loaded at game time {start_ms} ms")
        progress = Progress(suite, start_ms) if suite else None
        scoring_log = open(os.path.join(run_dir, "scoring.jsonl"), "w", encoding="utf-8")

        def check_rooms():
            if not progress:
                return False
            msgs = ([h for h, _ in link.drain("room")] + [h for h, _ in link.drain("entities")]
                    + [h for h, _ in link.drain("objective")] + [h for h, _ in link.drain("counter")])
            for h in sorted(msgs, key=lambda m: m["frame"]):
                scoring_log.write(json.dumps(h) + "\n")
                scoring_log.flush()
                for line in progress.on_message(h):
                    print(line)
            return args.stop_at_first_checkpoint and progress.first_reached_ms is not None

        if args.human:
            overlay = None
            if args.controls == "pc":
                import pad_overlay
                area = window.work_area(args.screen)
                overlay = pad_overlay.Overlay(area) if area else None
            human_session(link, proc, run_dir, args.minutes, check_rooms, overlay)
        # A run lasts its minutes on the GAME clock, not the wall clock: the emulator
        # runs a little under full speed (a "10 minute" run ended at 9.4 game minutes
        # on 2026-12-12), so the wall clock only serves as a safety cap.
        game_end_ms = start_ms + args.minutes * 60_000
        game_now_ms = start_ms
        end_wall = time.time() + args.minutes * 60 * 1.5
        turn = 0
        last_latency_ms = None
        last_ack = None
        while not args.human and game_now_ms < game_end_ms and time.time() < end_wall and proc.poll() is None:
            if check_rooms():
                break
            turn += 1
            link.send({"type": "want_frame"})
            header, payload = link.wait_for("frame")
            game_now_ms = max(game_now_ms, header["frame_time_ms"])
            png, img = frame_to_png(header, payload, frame_scale)
            if args.save_frames:
                img.save(os.path.join(run_dir, "frames", f"{turn:05d}_{header['frame_time_ms']}.png"))

            info = {"frame_time_ms": header["frame_time_ms"], "held": header["held"]}
            if last_latency_ms is not None:
                info["your_last_answer_took_ms"] = last_latency_ms
            if last_ack:
                info["your_last_answer_arrived_at_ms"] = last_ack.get("frame_time_ms")
                if last_ack.get("dropped_past"):
                    info["actions_dropped_as_past"] = last_ack["dropped_past"]
            # WebP, about a ninth of the PNG: every request carries all screenshots so
            # far, and 100+ PNGs would pass the 32 MB request limit
            shot = io.BytesIO()
            img.save(shot, "WEBP", quality=85)
            answer = player.act(shot.getvalue(), json.dumps(info))

            if "error" in answer:
                print(f"turn {turn}: model error: {answer['error'][:200]}")
                rec = {"turn": turn, "frame": info, "error": answer["error"], "latency_s": answer["latency_s"]}
                log.write(json.dumps(rec) + "\n")
                log.flush()
                time.sleep(1)
                continue

            link.send({"type": "actions", "answer_id": turn, "actions": answer["actions"]})
            ack, _ = link.wait_for("ack")
            game_now_ms = max(game_now_ms, ack["frame_time_ms"])
            last_ack = ack
            last_latency_ms = round(answer["latency_s"] * 1000)
            print(f"turn {turn}: seen {header['frame_time_ms']} ms, acted {ack['frame_time_ms']} ms "
                  f"({last_latency_ms} ms), {ack['scheduled']} events, {ack['dropped_past']} dropped | {answer['note'][:90]}")
            log.write(json.dumps({
                "turn": turn, "frame": info, "ack": ack, "latency_s": answer["latency_s"],
                "note": answer["note"], "actions": answer["actions"],
                "parse_error": answer.get("parse_error"), "raw": answer["raw"], "usage": answer.get("usage"),
            }) + "\n")
            log.flush()
        try:
            # the last answer usually lands before the end: let the game play on
            # (its actions still running) until the game clock reaches the end
            while (not args.human and game_now_ms < game_end_ms and time.time() < end_wall
                   and proc.poll() is None):
                if check_rooms():
                    break
                link.send({"type": "want_frame"})
                header, _ = link.wait_for("frame")
                game_now_ms = max(game_now_ms, header["frame_time_ms"])
                time.sleep(0.25)
            check_rooms()
        except (ConnectionError, OSError):
            pass  # the game is already closed; keep what was logged
        if progress:
            summary = progress.summary()
            if not args.human:
                summary["end_ms"] = game_now_ms
            with open(os.path.join(run_dir, "progress.json"), "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2)
            print(f"points {summary['points']}, rooms {summary['progress']}/{summary['route_steps']}, "
                  f"events {len(summary['events'])}, furthest room: "
                  f"{summary['furthest_room']}, first checkpoint: {summary['first_checkpoint_ms']} ms")
    finally:
        log.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        print("run folder:", run_dir)


if __name__ == "__main__":
    main()
