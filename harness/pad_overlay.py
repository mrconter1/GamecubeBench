"""A drawn GameCube controller showing which PC key is which button, for human
play. Rendered with Pillow at 3x and scaled down (smooth edges, any size), and
shown in a small click-through, always-on-top window that never takes focus.

    python harness/pad_overlay.py preview out.png [height]   # render one image
"""

import ctypes
import os
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFont

W, H = 640, 470          # design space; everything below is in these units
SS = 3                   # supersampling factor

BG = (4, 4, 8)            # see-through key colour in the overlay window
BORDER = (205, 205, 220)
BODY = (88, 76, 160)     # GameCube indigo
BODY_EDGE = (58, 49, 112)
DARK = (40, 36, 70)
GREY = (190, 188, 204)
A_GREEN = (52, 178, 82)
B_RED = (226, 52, 59)
Z_PURPLE = (143, 123, 216)
C_YELLOW = (245, 197, 24)
KEY_BG = (255, 196, 64)
KEY_FG = (30, 24, 8)
WHITE = (255, 255, 255)
GLOW = (255, 255, 255)

# PC key for each GameCube input (matches harness/controls/pc_gcpad.ini)
KEYS = {"L": "L", "R": "R", "Z": "Z", "Start": "Enter", "A": "J", "B": "B",
        "X": "X", "Y": "Y", "Up": "W", "Down": "S", "Left": "A", "Right": "D",
        "C": "1 2 3 4", "DPad": "T F G H"}


def _font(size, bold=True):
    for name in (("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def render(height, pressed=None, time_left_s=None, extra="Q / E  =  strafe (L + stick)"):
    """Return an RGB image of the controller, `height` pixels tall."""
    pressed = pressed or {}
    s = SS * height / H
    img = Image.new("RGB", (int(W * s), int(H * s)), BG)
    d = ImageDraw.Draw(img)
    on = lambda k: bool(pressed.get(k))
    P = lambda x, y: (x * s, y * s)

    def box(x1, y1, x2, y2):
        return [x1 * s, y1 * s, x2 * s, y2 * s]

    def circle(x, y, r, fill, outline=None, width=0):
        d.ellipse(box(x - r, y - r, x + r, y + r), fill=fill, outline=outline, width=int(width * s))

    def lit(color, k):
        """Pressed: a lighter shade of the button's own colour."""
        return tuple(int(c + (255 - c) * 0.55) for c in color) if on(k) else color

    def ring(x, y, r, k):
        if on(k):
            circle(x, y, r + 7, None, GLOW, 5)

    def text(x, y, t, size, fill=WHITE, bold=True, outline=False):
        d.text(P(x, y), t, font=_font(int(size * s), bold), fill=fill, anchor="mm",
               stroke_width=int(3 * s) if outline else 0, stroke_fill=(10, 10, 14))

    def key(x, y, t, size=22):
        f = _font(int(size * s))
        l, tp, r, b = d.textbbox(P(x, y), t, font=f, anchor="mm")
        pad = 7 * s
        d.rounded_rectangle([l - pad, tp - pad * 0.7, r + pad, b + pad * 0.7], radius=8 * s, fill=KEY_BG)
        d.text(P(x, y), t, font=f, fill=KEY_FG, anchor="mm")

    # timer
    if time_left_s is not None:
        m, sec = divmod(max(0, int(time_left_s)), 60)
        text(W / 2, 26, f"TIME LEFT  {m}:{sec:02d}", 28, KEY_BG, outline=True)

    # light border around the controller silhouette (shoulders + body), drawn first
    e = 7
    for x1, x2 in ((92, 250), (390, 548)):
        d.rounded_rectangle(box(x1 - e, 62 - e, x2 + e, 128 + e), radius=(26 + e) * s, fill=BORDER)
    for cx, cy in ((182, 300), (458, 300)):
        d.ellipse(box(cx - 92 - e, cy - 104 - e, cx + 92 + e, cy + 104 + e), fill=BORDER)
    d.rounded_rectangle(box(80 - e, 104 - e, 560 + e, 300 + e), radius=(92 + e) * s, fill=BORDER)
    for x1, x2 in ((92, 250), (390, 548)):
        d.rounded_rectangle(box(x1, 62, x2, 128), radius=26 * s, fill=BODY_EDGE)

    # shoulders (behind the body)
    for name, x1, x2 in (("L", 92, 250), ("R", 390, 548)):
        d.rounded_rectangle(box(x1, 62, x2, 128), radius=26 * s, fill=lit(GREY, name),
                            outline=GLOW if on(name) else BODY_EDGE, width=int((6 if on(name) else 3) * s))
        text((x1 + x2) / 2, 84, name, 24, DARK)
    key(171, 50, KEYS["L"])
    key(469, 50, KEYS["R"])

    # body: centre block + two grips
    for cx, cy in ((182, 300), (458, 300)):
        d.ellipse(box(cx - 92, cy - 104, cx + 92, cy + 104), fill=BODY_EDGE)
    d.rounded_rectangle(box(80, 104, 560, 300), radius=92 * s, fill=BODY_EDGE)
    for cx, cy in ((182, 300), (458, 300)):
        d.ellipse(box(cx - 86, cy - 98, cx + 86, cy + 98), fill=BODY)
    d.rounded_rectangle(box(86, 110, 554, 294), radius=88 * s, fill=BODY)

    # Z (on the right shoulder edge)
    d.rounded_rectangle(box(410, 96, 520, 118), radius=10 * s, fill=lit(Z_PURPLE, "Z"),
                        outline=GLOW if on("Z") else None, width=int(4 * s))
    text(465, 107, "Z", 18, WHITE)
    key(572, 104, KEYS["Z"], 20)

    # main stick
    sx, sy = pressed.get("StickX") or 0, pressed.get("StickY") or 0
    circle(185, 192, 58, DARK)
    circle(185 + 16 * sx, 192 - 16 * sy, 36, GREY, BODY_EDGE, 2)
    key(185, 116, KEYS["Up"], 20)
    key(185, 270, KEYS["Down"], 20)
    key(104, 192, KEYS["Left"], 20)
    key(266, 192, KEYS["Right"], 20)

    # D-pad
    cx, cy = 245, 315
    arm, half = 30, 12
    d.rounded_rectangle(box(cx - half, cy - arm, cx + half, cy + arm), radius=4 * s, fill=DARK)
    d.rounded_rectangle(box(cx - arm, cy - half, cx + arm, cy + half), radius=4 * s, fill=DARK)
    for k, (dx, dy) in {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}.items():
        if pressed.get(k) is True:
            circle(cx + dx * 19, cy + dy * 19, 9, GLOW)
    if any(pressed.get(k) is True for k in ("Up", "Down", "Left", "Right")):
        d.rounded_rectangle(box(cx - arm - 6, cy - arm - 6, cx + arm + 6, cy + arm + 6),
                            radius=10 * s, outline=GLOW, width=int(4 * s))
    key(cx, cy - 46, "T", 18)
    key(cx, cy + 46, "G", 18)
    key(cx - 48, cy, "F", 18)
    key(cx + 48, cy, "H", 18)

    # Start
    ring(320, 190, 13, "Start")
    circle(320, 190, 13, lit(GREY, "Start"))
    text(320, 160, "START", 16, GREY)
    key(320, 225, KEYS["Start"], 20)

    # face buttons
    ring(452, 192, 42, "A")
    circle(452, 192, 42, lit(A_GREEN, "A"), BODY_EDGE, 2)
    text(452, 192, "A", 34, WHITE)
    key(452, 256, KEYS["A"])
    ring(382, 242, 24, "B")
    circle(382, 242, 24, lit(B_RED, "B"), BODY_EDGE, 2)
    text(382, 242, "B", 22, WHITE)
    key(316, 268, KEYS["B"], 20)
    ring(522, 162, 24, "X")
    circle(522, 162, 24, lit(GREY, "X"), BODY_EDGE, 2)
    text(522, 162, "X", 22, DARK)
    key(590, 162, KEYS["X"], 20)
    ring(426, 142, 22, "Y")
    circle(426, 142, 22, lit(GREY, "Y"), BODY_EDGE, 2)
    text(426, 142, "Y", 20, DARK)
    key(380, 142, KEYS["Y"], 20)

    # C-stick
    cx, cy = 425, 345
    csx, csy = pressed.get("CStickX") or 0, pressed.get("CStickY") or 0
    circle(cx, cy, 34, DARK)
    circle(cx + 10 * csx, cy - 10 * csy, 22, C_YELLOW, BODY_EDGE, 2)
    text(cx, cy, "C", 20, DARK)
    key(cx, cy - 52, "1", 18)
    key(cx + 54, cy, "2", 18)
    key(cx, cy + 52, "3", 18)
    key(cx - 54, cy, "4", 18)

    if extra:
        text(W / 2, H - 22, extra, 20, WHITE, outline=True)

    return img.resize((int(W * height / H), int(height)), Image.LANCZOS)


SNES_GREY = (200, 200, 206)
SNES_DARK = (70, 70, 80)
SNES_FACE = {"A": (206, 46, 52), "B": (236, 186, 40), "X": (40, 90, 200), "Y": (40, 150, 70)}
SNES_KEYS = {"A": "L", "B": "K", "X": "I", "Y": "J", "L": "U", "R": "O", "Start": "Enter", "Select": "Q"}


def render_snes(height, pressed=None, time_left_s=None):
    """A Super Nintendo pad with the PC key on each button (same look as the GameCube one)."""
    pressed = pressed or {}
    s = SS * height / H
    img = Image.new("RGB", (int(W * s), int(H * s)), BG)
    d = ImageDraw.Draw(img)
    on = lambda k: bool(pressed.get(k))
    P = lambda x, y: (x * s, y * s)
    box = lambda x1, y1, x2, y2: [x1 * s, y1 * s, x2 * s, y2 * s]
    lit = lambda c, k: tuple(int(v + (255 - v) * 0.55) for v in c) if on(k) else c

    def circle(x, y, r, fill, outline=None, width=0):
        d.ellipse(box(x - r, y - r, x + r, y + r), fill=fill, outline=outline, width=int(width * s))

    def text(x, y, t, size, fill=WHITE, outline=False):
        d.text(P(x, y), t, font=_font(int(size * s)), fill=fill, anchor="mm",
               stroke_width=int(3 * s) if outline else 0, stroke_fill=(10, 10, 14))

    def key(x, y, t, size=22):
        f = _font(int(size * s))
        l, tp, r, b = d.textbbox(P(x, y), t, font=f, anchor="mm")
        pad = 7 * s
        d.rounded_rectangle([l - pad, tp - pad * 0.7, r + pad, b + pad * 0.7], radius=8 * s, fill=KEY_BG)
        d.text(P(x, y), t, font=f, fill=KEY_FG, anchor="mm")

    if time_left_s is not None:
        m, sec = divmod(max(0, int(time_left_s)), 60)
        text(W / 2, 26, f"TIME LEFT  {m}:{sec:02d}", 28, KEY_BG, outline=True)
    for cx in (175, 465):
        circle(cx, 255, 128, BORDER)
    d.rectangle(box(175, 134, 465, 376), fill=BORDER)
    for cx in (175, 465):
        circle(cx, 255, 121, SNES_GREY)
    d.rectangle(box(175, 141, 465, 369), fill=SNES_GREY)
    # shoulders on top of the body edge
    for name, x1, x2 in (("L", 90, 250), ("R", 390, 550)):
        d.rounded_rectangle(box(x1 - 6, 84, x2 + 6, 150), radius=26 * s, fill=BORDER)
        d.rounded_rectangle(box(x1, 90, x2, 144), radius=22 * s, fill=lit(SNES_DARK, name))
        text((x1 + x2) / 2, 108, name, 22, WHITE)
        key((x1 + x2) / 2, 62, SNES_KEYS[name])
    # D-pad on W/A/S/D
    cx, cy, arm, half = 175, 255, 48, 17
    d.rounded_rectangle(box(cx - half, cy - arm, cx + half, cy + arm), radius=4 * s, fill=SNES_DARK)
    d.rounded_rectangle(box(cx - arm, cy - half, cx + arm, cy + half), radius=4 * s, fill=SNES_DARK)
    for k, (dx, dy), lbl in (("Up", (0, -1), "W"), ("Down", (0, 1), "S"), ("Left", (-1, 0), "A"), ("Right", (1, 0), "D")):
        if on(k):
            circle(cx + dx * 31, cy + dy * 31, 11, GLOW)
        key(cx + dx * 78, cy + dy * 78, lbl, 20)
    # Select / Start
    for name, x in (("Select", 285), ("Start", 355)):
        d.rounded_rectangle(box(x - 26, 300, x + 26, 314), radius=7 * s, fill=lit(SNES_DARK, name))
        text(x, 284, name.upper(), 13, (90, 90, 100))
        key(x, 340, SNES_KEYS[name], 18)
    # face buttons in the SNES diamond: X top, A right, B bottom, Y left
    fx, fy = 465, 255
    for name, (dx, dy) in (("X", (0, -52)), ("A", (52, 0)), ("B", (0, 52)), ("Y", (-52, 0))):
        x, y = fx + dx, fy + dy
        if on(name):
            circle(x, y, 33, None, GLOW, 5)
        circle(x, y, 26, lit(SNES_FACE[name], name), BODY_EDGE, 2)
        text(x, y, name, 22, WHITE)
    key(fx, fy - 96, SNES_KEYS["X"], 18)
    key(fx + 96, fy, SNES_KEYS["A"], 18)
    key(fx, fy + 96, SNES_KEYS["B"], 18)
    key(fx - 96, fy, SNES_KEYS["Y"], 18)
    return img.resize((int(W * height / H), int(height)), Image.LANCZOS)


class Overlay:
    """Click-through, never-focused window drawing the controller. Call
    update(pressed, time_left_s) from any thread."""

    def __init__(self, area, height_frac=0.36, margin=16, pad="gamecube"):
        self.render = render_snes if pad == "snes" else render
        x, y, w, h = area
        self.height = int(h * height_frac)
        self.width = int(self.height * W / H)
        self.pos = (x + margin, y + h - self.height - margin)
        self.state = ({}, None)
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def update(self, pressed, time_left_s):
        with self.lock:
            self.state = (dict(pressed), time_left_s)

    def _run(self):
        import tkinter as tk
        from PIL import ImageTk

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.7)
        root.attributes("-transparentcolor", "#%02x%02x%02x" % BG)
        root.geometry(f"{self.width}x{self.height}+{self.pos[0]}+{self.pos[1]}")
        label = tk.Label(root, bd=0, bg="#%02x%02x%02x" % BG)
        label.pack()
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        GWL_EXSTYLE = -20
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        # layered | click-through | no-activate | tool window (no taskbar button) | topmost
        style |= 0x80000 | 0x20 | 0x08000000 | 0x80 | 0x8
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        last = None
        photo = None

        def tick():
            nonlocal last, photo
            with self.lock:
                pressed, tl = self.state
            key_state = (tuple(sorted(pressed.items())), None if tl is None else int(tl))
            if key_state != last:
                last = key_state
                photo = ImageTk.PhotoImage(self.render(self.height, pressed, tl))
                label.configure(image=photo)
            root.after(33, tick)

        tick()
        root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "preview":
        h = int(sys.argv[3]) if len(sys.argv) > 3 else 470
        demo = {"A": True, "StickX": 0.0, "StickY": 1.0, "L": True}
        render(h, demo, 543).save(sys.argv[2])
        print(sys.argv[2])
