"""Build a self-contained HTML report for one run folder.

    python harness/report.py runs/<run-folder>          # writes report.html there

Safe to run while the run is still going: it reads whatever has been logged.
"""

import html
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from progress import Progress, drop_partial_objectives, load_suite  # noqa: E402

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 880, 260, 56, 16, 14, 34


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def scale(v, lo, hi, a, b):
    return a if hi == lo else a + (v - lo) * (b - a) / (hi - lo)


def axis(x_max_s, y_max, y_ticks, y_fmt):
    parts = []
    for v in y_ticks:
        y = scale(v, 0, y_max, H - PAD_B, PAD_T)
        parts.append(f'<line class="grid" x1="{PAD_L}" x2="{W - PAD_R}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text class="tick" x="{PAD_L - 8}" y="{y + 4:.1f}" text-anchor="end">{y_fmt(v)}</text>')
    step = 60 if x_max_s <= 900 else 300 if x_max_s <= 3600 else 600
    t = 0
    while t <= x_max_s:
        x = scale(t, 0, x_max_s, PAD_L, W - PAD_R)
        parts.append(f'<text class="tick" x="{x:.1f}" y="{H - PAD_B + 18}" text-anchor="middle">{t // 60} min</text>')
        t += step
    parts.append(f'<line class="axis" x1="{PAD_L}" x2="{W - PAD_R}" y1="{H - PAD_B}" y2="{H - PAD_B}"/>')
    return "".join(parts)


def chart(points, x_max_s, y_max, y_ticks, y_fmt, label, step=False, tips=None):
    """points: [(t_s, value)]. One series, line with hover dots."""
    if not points:
        return '<p class="muted">No data yet.</p>'
    coords = [(scale(t, 0, x_max_s, PAD_L, W - PAD_R), scale(v, 0, y_max, H - PAD_B, PAD_T)) for t, v in points]
    d = f"M{coords[0][0]:.1f},{coords[0][1]:.1f}"
    for i in range(1, len(coords)):
        if step:
            d += f" H{coords[i][0]:.1f} V{coords[i][1]:.1f}"
        else:
            d += f" L{coords[i][0]:.1f},{coords[i][1]:.1f}"
    if step:
        d += f" H{W - PAD_R}"
    dots = []
    for i, ((x, y), (t, v)) in enumerate(zip(coords, points)):
        tip = html.escape(tips[i] if tips else f"{t / 60:.1f} min: {y_fmt(v)}")
        dots.append(f'<circle class="hit" cx="{x:.1f}" cy="{y:.1f}" r="9" data-tip="{tip}"/>'
                    f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="{4 if step else 2.5}"/>')
    return (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(label)}">'
            f'{axis(x_max_s, y_max, y_ticks, y_fmt)}<path class="line" d="{d}"/>{"".join(dots)}</svg>')


def build(run_dir, live=False):
    refresh = '<meta http-equiv="refresh" content="30">' if live else ""
    cfg = json.load(open(os.path.join(run_dir, "config.json"), encoding="utf-8"))
    turns = read_jsonl(os.path.join(run_dir, "turns.jsonl"))
    scoring = drop_partial_objectives(
        read_jsonl(os.path.join(run_dir, "scoring.jsonl")) or read_jsonl(os.path.join(run_dir, "rooms.jsonl")))
    suite = load_suite(cfg["suite"]) if cfg.get("suite") else None

    rooms = [m for m in scoring if m.get("type", "room") == "room"]
    start_ms = (rooms[0]["frame_time_ms"] - 50 if rooms else
                min(m["frame_time_ms"] for m in scoring) - 50 if scoring else
                (turns[0]["frame"]["frame_time_ms"] if turns else 0))
    prog = Progress(suite, start_ms) if suite else None
    if prog:
        for m in scoring:
            m.setdefault("type", "room")
            prog.on_message(m)
        steps = [(t / 1000, pts) for t, pts, _ in prog.timeline]
        step_tips = [f"{t / 60000:.1f} min: {pts} pts, {label}" for t, pts, label in prog.timeline]
        route_len = max(1, prog.max_points)
    else:
        steps, step_tips, route_len = [(0.0, 0)], ["start"], 1

    ok = [t for t in turns if "ack" in t]
    lat = [((t["ack"]["frame_time_ms"] - start_ms) / 1000, t["latency_s"]) for t in ok]
    drop = [((t["ack"]["frame_time_ms"] - start_ms) / 1000,
             100 * t["ack"]["dropped_past"] / max(1, len(t.get("actions") or []))) for t in ok]
    last_t = max([p[0] for p in lat] + [p[0] for p in steps] + [60])
    x_max = max(60, int(last_t // 60 + 1) * 60)

    cost = sum((t.get("usage") or {}).get("cost") or 0 for t in turns)
    errors = sum(1 for t in turns if "error" in t)
    parse_errors = sum(1 for t in ok if t.get("parse_error"))
    med = statistics.median([v for _, v in lat]) if lat else 0
    total_actions = sum(len(t.get("actions") or []) for t in ok)
    total_dropped = sum(t["ack"]["dropped_past"] for t in ok)
    first_ms = prog.first_reached_ms if prog else None
    furthest = prog.route[prog.step] if prog and prog.route else "-"

    lat_max = max(10, max((v for _, v in lat), default=0) * 1.1)
    lat_ticks = [v for v in range(0, int(lat_max) + 1, 5 if lat_max > 15 else 2)]

    visits_rows = "".join(
        f"<tr><td>{v['t_ms'] / 1000:.1f} s</td><td>{html.escape(v['room'])}</td><td>{html.escape(v['world'])}</td></tr>"
        for v in (prog.visits if prog else []))
    route_rows = "".join(
        f"<tr class=\"{'done' if prog and i <= prog.step else ''}\"><td>{i}</td><td>{html.escape(r)}</td></tr>"
        for i, r in enumerate(suite["route"] if suite else []))

    title = f"{cfg['model']} on {os.path.basename(cfg['game'])}"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{refresh}<title>Run report</title>
<style>
:root{{--bg:#fbfbfa;--fg:#1d1d1b;--muted:#6b6a66;--grid:#e6e5e1;--axis:#bdbcb7;--accent:#2a63c9;--card:#ffffff;--done:#eaf1fc}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#161615;--fg:#ecebe7;--muted:#a3a29d;--grid:#2c2c2a;--axis:#4a4a47;--accent:#7aa7f2;--card:#1f1f1d;--done:#1d2a40}}}}
:root[data-theme="dark"]{{--bg:#161615;--fg:#ecebe7;--muted:#a3a29d;--grid:#2c2c2a;--axis:#4a4a47;--accent:#7aa7f2;--card:#1f1f1d;--done:#1d2a40}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}}
main{{max-width:920px;margin:0 auto;padding:24px 16px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 8px}}
.muted{{color:var(--muted)}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:16px}}
.tile{{background:var(--card);border:1px solid var(--grid);border-radius:8px;padding:10px 12px}}
.tile b{{display:block;font-size:22px;font-weight:600}} .tile span{{color:var(--muted);font-size:13px}}
svg{{width:100%;height:auto;display:block;background:var(--card);border:1px solid var(--grid);border-radius:8px}}
.grid{{stroke:var(--grid);stroke-width:1}} .axis{{stroke:var(--axis);stroke-width:1}}
.tick{{fill:var(--muted);font-size:11px}} .line{{fill:none;stroke:var(--accent);stroke-width:2}}
.dot{{fill:var(--accent);stroke:var(--card);stroke-width:2;pointer-events:none}} .hit{{fill:transparent;cursor:default}}
table{{border-collapse:collapse;width:100%;font-size:14px}} td,th{{text-align:left;padding:4px 8px;border-bottom:1px solid var(--grid)}}
tr.done td{{background:var(--done)}}
#tip{{position:fixed;pointer-events:none;background:var(--fg);color:var(--bg);padding:4px 8px;border-radius:4px;font-size:13px;display:none}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:16px}} @media (max-width:700px){{.cols{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>{html.escape(title)}</h1>
<p class="muted">Run folder {html.escape(os.path.basename(run_dir))}. Game time from the start position.</p>
<div class="tiles">
<div class="tile"><b>{prog.points if prog else 0} / {route_len}</b><span>points ({prog.step if prog else 0} rooms + {len(prog.events_done) if prog else 0} events)</span></div>
<div class="tile"><b>{html.escape(furthest)}</b><span>furthest room</span></div>
<div class="tile"><b>{f"{first_ms / 1000:.0f} s" if first_ms is not None else "not yet"}</b><span>first checkpoint ({html.escape((prog.first if prog else None) or "-")})</span></div>
<div class="tile"><b>{med:.1f} s</b><span>median answer time, {len(ok)} answers</span></div>
<div class="tile"><b>{total_dropped} of {total_actions}</b><span>actions dropped as already past</span></div>
<div class="tile"><b>${cost:.2f}</b><span>OpenRouter cost so far</span></div>
</div>
<h2>Points over time (one step per room or event)</h2>
{chart(steps, x_max, route_len, list(range(0, route_len + 1, max(1, route_len // 6))), lambda v: str(int(v)), "Points over time", step=True, tips=step_tips)}
<h2>Answer time per turn (seconds)</h2>
{chart(lat, x_max, lat_max, lat_ticks, lambda v: f"{v:.0f} s" if v == int(v) else f"{v:.1f} s", "Answer time per turn")}
<h2>Share of each answer's actions dropped as already past (%)</h2>
{chart(drop, x_max, 100, [0, 25, 50, 75, 100], lambda v: f"{v:.0f}%", "Dropped actions per turn")}
<p class="muted">{errors} model errors, {parse_errors} unparseable answers.</p>
<h2>Events</h2><table><tr><th>Time</th><th>Event</th></tr>{"".join(f"<tr><td>{e['t_ms'] / 1000:.1f} s</td><td>{html.escape(e['name'])}</td></tr>" for e in (prog.events_done if prog else [])) or '<tr><td colspan="2" class="muted">none yet</td></tr>'}</table>
<div class="cols"><div><h2>Rooms entered</h2><table><tr><th>Time</th><th>Room</th><th>World</th></tr>{visits_rows}</table></div>
<div><h2>Route</h2><table><tr><th>#</th><th>Room</th></tr>{route_rows}</table></div></div>
</main><div id="tip"></div>
<script>
const tip=document.getElementById('tip');
document.querySelectorAll('.hit').forEach(c=>{{
 c.addEventListener('mouseenter',()=>{{tip.textContent=c.dataset.tip;tip.style.display='block'}});
 c.addEventListener('mousemove',e=>{{tip.style.left=(e.clientX+12)+'px';tip.style.top=(e.clientY+12)+'px'}});
 c.addEventListener('mouseleave',()=>{{tip.style.display='none'}});
}});
</script></body></html>"""
    out = os.path.join(run_dir, "report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    return out


if __name__ == "__main__":
    print(build(os.path.abspath(sys.argv[1]), live="--live" in sys.argv))
