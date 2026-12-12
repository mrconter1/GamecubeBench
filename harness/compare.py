"""Comparison page across runs: points over time, one line per run, human runs
as the reference.

    python harness/compare.py [--min-minutes 2]     # writes runs/compare.html
"""

import argparse
import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from progress import Progress, drop_partial_objectives, load_suite  # noqa: E402
from report import read_jsonl  # noqa: E402

# Categorical slots in fixed order (light, dark); validated reference palette.
SERIES = [("#2a78d6", "#3987e5"), ("#eb6834", "#d95926"), ("#1baf7a", "#199e70"),
          ("#eda100", "#c98500"), ("#e87ba4", "#d55181"), ("#008300", "#008300"),
          ("#6250d6", "#9085e9"), ("#e34948", "#e66767")]

W, H, L, R, T, B = 900, 380, 48, 210, 16, 40

# Favicon: a rising step line on a dark tile (URL-encoded inline SVG).
FAVICON = ("%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
           "%3Crect width='32' height='32' rx='7' fill='%23222221'/%3E"
           "%3Cpath d='M5 26H11V19H17V12H23V6H27' fill='none' stroke='%23eda100' stroke-width='3.5' "
           "stroke-linejoin='round' stroke-linecap='round'/%3E%3C/svg%3E")


def load_run(run_dir):
    cfg_path = os.path.join(run_dir, "config.json")
    if not os.path.exists(cfg_path):
        return None
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    if not cfg.get("suite"):
        return None
    suite = load_suite(cfg["suite"])
    scoring = drop_partial_objectives(
        read_jsonl(os.path.join(run_dir, "scoring.jsonl")) or read_jsonl(os.path.join(run_dir, "rooms.jsonl")))
    turns = read_jsonl(os.path.join(run_dir, "turns.jsonl"))
    if not scoring:
        return None
    rooms = [m for m in scoring if m.get("type", "room") == "room"]
    start = (rooms[0]["frame_time_ms"] - 50 if rooms
             else min(m["frame_time_ms"] for m in scoring) - 50)  # games without rooms: first scoring message
    prog = Progress(suite, start)
    for m in scoring:
        m.setdefault("type", "room")
        prog.on_message(m)
    ends = [m["frame_time_ms"] for m in scoring]
    ends += [t["ack"]["frame_time_ms"] for t in turns if "ack" in t]
    prog_path = os.path.join(run_dir, "progress.json")
    if os.path.exists(prog_path):  # end of the game clock, written since 2026-12-12
        end_ms = json.load(open(prog_path, encoding="utf-8")).get("end_ms")
        if end_ms:
            ends.append(end_ms)
    frames_dir = os.path.join(run_dir, "frames")
    if cfg.get("human") and os.path.isdir(frames_dir):
        names = [int(f[:-4]) for f in os.listdir(frames_dir) if f[:-4].isdigit()]
        ends += names
    duration_s = (max(ends) - start) / 1000 if ends else 0
    full_s = cfg.get("minutes", 10) * 60
    if (not cfg.get("human") and os.path.exists(os.path.join(run_dir, "progress.json"))
            and not any(m.get("end_ms") for m in [json.load(open(os.path.join(run_dir, "progress.json"), encoding="utf-8"))])
            and full_s - 60 <= duration_s < full_s):
        # Model runs before 2026-12-12 stopped on the wall clock while the emulator
        # ran slightly slow, so their last answer landed at ~9.4-9.9 game minutes.
        # They did play the whole run, so they are shown at their full length.
        duration_s = full_s
    name = os.path.basename(run_dir)
    events_tracked = any(m.get("type") in ("entities", "objective", "counter") for m in scoring)
    return {
        "dir": name, "model": cfg.get("model"), "reasoning": cfg.get("reasoning"), "human": bool(cfg.get("human")),
        "suite": suite.get("name"), "suite_key": re.sub(r"-g[a-z0-9]{4,5}(-r[0-9]+)?$", "", os.path.basename(cfg["suite"])[:-5]),
        "timeline": [(t / 1000, p, label) for t, p, label in prog.timeline],
        "points": prog.points, "rooms": prog.step, "events": len(prog.events_done),
        "events_tracked": events_tracked,
        "furthest": prog.route[prog.step] if prog.route else "-", "first_ms": prog.first_reached_ms,
        "duration_s": duration_s,
        "cost": sum((t.get("usage") or {}).get("cost") or 0 for t in turns),
        "answers": sum(1 for t in turns if "ack" in t),
        "running": not os.path.exists(os.path.join(run_dir, "progress.json")),
        "stopped": "STOPPED" in name or (cfg.get("human") and duration_s < cfg.get("minutes", 10) * 60 - 20),
    }


def label_of(run):
    who = "You (human)" if run["human"] else run["model"].split("/")[-1]
    if not run["human"] and run.get("reasoning"):
        who += f" ({run['reasoning']} thinking)"
    when = run["dir"][9:13]
    return f"{who} {when[:2]}:{when[2:]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-minutes", type=float, default=2.0)
    ap.add_argument("--live", action="store_true", help="reload every 20 s; include running runs")
    args = ap.parse_args()
    runs = []
    for d in sorted(os.listdir(os.path.join(ROOT, "runs"))):
        p = os.path.join(ROOT, "runs", d)
        if os.path.isdir(p) and "ABORTED" not in d:
            r = load_run(p)
            if r and (r["duration_s"] >= args.min_minutes * 60 or (args.live and r["running"])):
                runs.append(r)

    max_pts = max([r["points"] for r in runs] + [4])
    y_max = max_pts + 2
    x_max = 600

    def X(t):
        return L + min(t, x_max) / x_max * (W - L - R)

    def Y(v):
        return H - B - v / y_max * (H - T - B)

    parts = []
    for v in range(0, y_max + 1, 2):
        parts.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                     f'<text class="tick" x="{L - 8}" y="{Y(v) + 4:.1f}" text-anchor="end">{v}</text>')
    for m in range(0, 11, 2):
        parts.append(f'<text class="tick" x="{X(m * 60):.1f}" y="{H - B + 18}" text-anchor="middle">{m} min</text>')
    parts.append(f'<line class="axis" x1="{L}" x2="{W - R}" y1="{H - B}" y2="{H - B}"/>')

    css_vars, legend, label_ys = [], [], []
    for i, r in enumerate(runs):
        light, dark = SERIES[i % len(SERIES)]
        css_vars.append((f"--s{i}", light, dark))
        pts = r["timeline"]
        d = f"M{X(0):.1f},{Y(0):.1f}"
        for t, p, _ in pts[1:]:
            d += f" H{X(t):.1f} V{Y(p):.1f}"
        d += f" H{X(r['duration_s']):.1f}"
        width = 3 if r["human"] else 2
        dash = "" if r["human"] else ' stroke-dasharray="6 4"'
        parts.append(f'<path d="{d}" fill="none" stroke="var(--s{i})" stroke-width="{width}"{dash}/>')
        for t, p, lab in pts[1:]:
            tip = html.escape(f"{label_of(r)}: {t / 60:.1f} min, {p} pts, {lab}")
            parts.append(f'<circle class="hit" cx="{X(t):.1f}" cy="{Y(p):.1f}" r="9" data-tip="{tip}"/>'
                         f'<circle cx="{X(t):.1f}" cy="{Y(p):.1f}" r="4" fill="var(--s{i})" stroke="var(--card)" stroke-width="2"/>')
        # direct label at the line end, nudged apart
        ly = Y(r["points"])
        while any(abs(ly - o) < 15 for o in label_ys):
            ly -= 15
        label_ys.append(ly)
        parts.append(f'<text class="lbl" x="{X(r["duration_s"]) + 8:.1f}" y="{ly + 4:.1f}">'
                     f'{html.escape(label_of(r))}: {r["points"]}</text>')
        legend.append(f'<span><i style="background:var(--s{i})"></i>{html.escape(label_of(r))}</span>')

    def row(i, r):
        first = f"{r['first_ms'] / 1000:.0f} s" if r["first_ms"] is not None else "-"
        events = r["events"] if r["events_tracked"] else "not tracked"
        length = f"{r['duration_s'] / 60:.1f} min" + (" (running)" if r["running"] else " (stopped)" if r["stopped"] else "")
        spend = "" if r["human"] else f"{r['answers']} / ${r['cost']:.2f}"
        return (f"<tr><td><i class='sw' style='background:var(--s{i})'></i>{html.escape(label_of(r))}</td>"
                f"<td>{r['points']}</td><td>{r['rooms']}</td><td>{events}</td>"
                f"<td>{html.escape(r['furthest'])}</td><td>{first}</td><td>{length}</td><td>{spend}</td></tr>")

    rows = "".join(row(i, r) for i, r in enumerate(runs))

    light_vars = ";".join(f"{n}:{l}" for n, l, _ in css_vars)
    dark_vars = ";".join(f"{n}:{d}" for n, _, d in css_vars)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{'<meta http-equiv="refresh" content="20">' if args.live else ''}
<link rel="icon" href="data:image/svg+xml,{FAVICON}"><title>GamecubeBench comparison</title>
<style>
:root{{--bg:#fcfcfb;--card:#ffffff;--fg:#0b0b0b;--muted:#52514e;--grid:#e6e5e1;--axis:#bdbcb7;{light_vars}}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#1a1a19;--card:#222221;--fg:#f0efec;--muted:#c3c2b7;--grid:#2e2e2c;--axis:#4a4a47;{dark_vars}}}}}
:root[data-theme="dark"]{{--bg:#1a1a19;--card:#222221;--fg:#f0efec;--muted:#c3c2b7;--grid:#2e2e2c;--axis:#4a4a47;{dark_vars}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}}
main{{max-width:960px;margin:0 auto;padding:24px 16px}}
h1{{font-size:22px;margin:0 0 4px}} .muted{{color:var(--muted)}}
svg{{width:100%;height:auto;display:block;background:var(--card);border:1px solid var(--grid);border-radius:8px;margin-top:12px}}
.grid{{stroke:var(--grid)}} .axis{{stroke:var(--axis)}} .tick{{fill:var(--muted);font-size:11px}}
.lbl{{fill:var(--fg);font-size:12px}} .hit{{fill:transparent}}
.legend{{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:12px;font-size:13px}}
.legend i,.sw{{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}}
table{{border-collapse:collapse;width:100%;font-size:14px;margin-top:20px}}
td,th{{text-align:left;padding:5px 8px;border-bottom:1px solid var(--grid)}}
#tip{{position:fixed;pointer-events:none;background:var(--fg);color:var(--bg);padding:4px 8px;border-radius:4px;font-size:13px;display:none}}
</style></head><body><main>
<h1>Metroid Prime, frigate: points over 10 minutes</h1>
<p class="muted">One point per room reached in route order, plus one per named event (the four hangar barrier nodes).
Solid lines are human runs, dashed lines are models. Runs shorter than {args.min_minutes:g} minutes are left out.</p>
<div class="legend">{"".join(legend)}</div>
<svg viewBox="0 0 {W} {H}" role="img" aria-label="Points over time per run">{"".join(parts)}</svg>
<table><tr><th>Run</th><th>Points</th><th>Rooms</th><th>Events</th><th>Furthest room</th><th>First checkpoint</th><th>Length</th><th>Answers / cost</th></tr>{rows}</table>
</main><div id="tip"></div>
<script>
const tip=document.getElementById('tip');
document.querySelectorAll('.hit').forEach(c=>{{
 c.addEventListener('mouseenter',()=>{{tip.textContent=c.dataset.tip;tip.style.display='block'}});
 c.addEventListener('mousemove',e=>{{tip.style.left=(e.clientX+12)+'px';tip.style.top=(e.clientY+12)+'px'}});
 c.addEventListener('mouseleave',()=>{{tip.style.display='none'}});
}});
</script></body></html>"""
    out = os.path.join(ROOT, "runs", "compare.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print(out)
    for r in runs:
        print(f"  {label_of(r):32s} {r['points']:3d} pts  {r['duration_s'] / 60:4.1f} min  {r['furthest']}")


if __name__ == "__main__":
    main()
