"""Published results: collect the finished runs and draw the README charts.

    python harness/charts.py --collect [--runs DIR]   # runs/ -> results/results.json, then draw
    python harness/charts.py                          # redraw from results/results.json

results.json is committed, so the charts can be redrawn without the raw logs.
Needs matplotlib (not needed to run the benchmark itself).
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "results")
DATA = os.path.join(OUT, "results.json")
sys.path.insert(0, HERE)

GAMES = [("metroid-prime", "Metroid Prime"), ("simpsons-hit-and-run", "The Simpsons: Hit & Run"),
         ("spider-man-2", "Spider-Man 2"), ("thps4", "Tony Hawk's Pro Skater 4")]
INK, MUTED, GRID, SURFACE = "#191919", "#666666", "#e6e5e1", "#ffffff"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"


def collect(runs_dir):
    from compare import load_run
    out = []
    for d in sorted(os.listdir(runs_dir)):
        p = os.path.join(runs_dir, d)
        if not (os.path.isdir(p) and d[:4].isdigit()):
            continue
        r = load_run(p)
        if not r or r["running"] or r["stopped"]:  # only runs that played their full 10 minutes
            continue
        cfg = json.load(open(os.path.join(p, "config.json"), encoding="utf-8"))
        out.append({
            "game": next(k for k, _ in GAMES if r["suite_key"].startswith(k)),
            "player": "human" if r["human"] else r["model"],
            "reasoning": r["reasoning"],
            "date": f"{d[:4]}-{d[4:6]}-{d[6:8]}",
            # 0 = every screenshot kept in context, n = only the newest n to 2n-1
            "keep_images": None if r["human"] else cfg.get("keep_images"),
            "points": r["points"],
            "answers": None if r["human"] else r["answers"],
            "cost_usd": None if r["human"] else round(r["cost"], 2),
            "timeline": [[round(t, 1), pts, label] for t, pts, label in r["timeline"]],
        })
    os.makedirs(OUT, exist_ok=True)
    with open(DATA, "w", encoding="utf-8", newline="\n") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n]\n")
    print(f"{len(out)} runs -> {DATA}")


def name_of(r):
    if r["player"] == "human":
        return "Human"
    return r["player"].split("/")[-1] + (f" ({r['reasoning']})" if r["reasoning"] else "")


def bare(ax):
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.tick_params(length=0, colors=INK)


def points_chart(runs, plt):
    rows = [[r for r in runs if r["game"] == k] for k, _ in GAMES]
    heights = [max(len(rows[0]), len(rows[1])), max(len(rows[2]), len(rows[3]))]
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), gridspec_kw={"height_ratios": [h + 1 for h in heights]})
    for i, (ax, (_, title), group) in enumerate(zip(axes.flat, GAMES, rows)):
        group = sorted(group, key=lambda r: (r["player"] != "human", -r["points"], name_of(r)))
        top = max(r["points"] for r in group)
        for y, r in enumerate(group):
            ax.barh(y, r["points"], height=0.56, color=ORANGE if r["player"] == "human" else BLUE)
            ax.text(r["points"] + top * 0.015, y, str(r["points"]), va="center", color=INK, fontsize=13)
        ax.set_yticks(range(len(group)), [name_of(r) for r in group], fontsize=12)
        ax.set_ylim(heights[i // 2] - 0.4, -0.6)
        ax.set_xlim(0, top * 1.1)
        ax.set_xticks([])
        ax.set_title(title, loc="left", fontsize=15, fontweight="bold", color=INK, pad=8)
        bare(ax)
        ax.axvline(0, color="#bdbcb7", lw=1)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (ORANGE, BLUE)]
    fig.suptitle("Points after 10 minutes of real-time play", x=0.012, y=0.985, ha="left",
                 fontsize=19, fontweight="bold", color=INK)
    fig.legend(handles, ["Human", "AI model"], loc="upper right", ncols=2, frameon=False, fontsize=13)
    fig.text(0.012, 0.012, "Preliminary: one run per bar, one human player. Each game has its own scale; "
             "points do not compare across games.", fontsize=12, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95), w_pad=3, h_pad=2)
    fig.savefig(os.path.join(OUT, "points.png"), dpi=130, facecolor=SURFACE)


def timeline_chart(runs, plt):
    pick = [("human", ORANGE), ("anthropic/claude-opus-5.6", BLUE), ("openai/gpt-6.3-astra", AQUA)]
    fig, ax = plt.subplots(figsize=(13, 6.4))
    for player, color in pick:
        r = next(r for r in runs if r["game"] == "metroid-prime" and r["player"] == player)
        xs = [t / 60 for t, _, _ in r["timeline"]] + [10]
        ys = [p for _, p, _ in r["timeline"]] + [r["points"]]
        ax.step(xs, ys, where="post", color=color, lw=2.2, label=f"{name_of(r)}: {r['points']} points", zorder=3)
    ax.axhline(12, color=MUTED, lw=1.5, dashes=(6, 4), zorder=2)
    ax.text(9.95, 12.4, "12 points: both barriers in the first room are down", ha="right", fontsize=12, color=MUTED)
    ax.set_xlim(0, 10.05)
    ax.set_ylim(0, 28)
    ax.set_xticks(range(0, 11, 2), [f"{m} min" for m in range(0, 11, 2)], fontsize=12)
    ax.set_yticks(range(0, 29, 4), [str(v) for v in range(0, 29, 4)], fontsize=12)
    ax.grid(axis="y", color=GRID, lw=1)
    ax.set_axisbelow(True)
    bare(ax)
    ax.legend(loc="upper left", frameon=False, fontsize=13)
    fig.suptitle("Metroid Prime: points over game time", x=0.012, y=0.98, ha="left",
                 fontsize=19, fontweight="bold", color=INK)
    fig.text(0.012, 0.015, "Preliminary: one run per line. The two models kept different amounts of screenshot "
             "history (see the README).", fontsize=12, color=MUTED)
    fig.tight_layout(rect=(0, 0.05, 1, 0.95))
    fig.savefig(os.path.join(OUT, "metroid-timeline.png"), dpi=130, facecolor=SURFACE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true", help="rebuild results.json from the run logs first")
    ap.add_argument("--runs", default=os.path.join(ROOT, "runs"))
    args = ap.parse_args()
    if args.collect:
        collect(args.runs)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans"]
    runs = json.load(open(DATA, encoding="utf-8"))
    points_chart(runs, plt)
    timeline_chart(runs, plt)
    print("charts ->", OUT)


if __name__ == "__main__":
    main()
