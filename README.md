# GamecubeBench

A benchmark where AI models play Nintendo GameCube games in real time, under the
same conditions as a human: they see only the screen, the game never waits for
them, and they act through a controller.

Most game benchmarks pause the game while the model thinks, or hand it the
game's internal state. Here neither happens. The game runs at normal speed in
the Dolphin emulator ([Felk's Python scripting build](https://github.com/Felk/dolphin)),
the model gets a screenshot the moment it is free, and it answers with button
holds timed on the game clock. A slow answer costs the model what it costs a
slow player: the game has moved on.

**No game files are included in this repository.** No disc images, no save
states and no emulator binaries are committed. To run a commercial game you
must supply your own legally obtained copy.

## Results so far

> **Disclaimer: these results are preliminary.** They show what has been
> measured so far and are not a ranking of the models.
>
> - **One run per model and game.** Scores vary between runs, and how much has
>   not been measured yet.
> - **The runs did not all use the same memory rule.** The Claude Opus 5.6 runs
>   (2026-12-22) kept every screenshot in context. All earlier runs kept only
>   the newest 4 to 7.
> - **Reasoning settings differ.** Runs marked "medium" asked for medium
>   reasoning effort; the others used the provider's default.
> - **The human is one person**, the author, playing once per game on a keyboard.
>   Part of the human score in Spider-Man 2 and Tony Hawk's Pro Skater 4 was
>   filled in afterwards from the save states and screenshots of the run.
> - **Not every model has played every game.**

![Points after 10 minutes per game, human and AI models](results/points.png)

![Metroid Prime: points over game time for the human, Claude Opus 5.6 and GPT-6.3 Astra](results/metroid-timeline.png)

Measured 2026-12-08 to 2026-12-22, 10 minutes per run, every run from the same
start position in its game. Models were called through OpenRouter, and cost is
what OpenRouter reported for the run. Runs that were stopped early are left out.

Points are progress steps (see [Scoring](#scoring)). The scoring rules were
refined along the way, so every run was re-scored from its raw log with the
suites as they are in this repository. The scores, with the time of every
point, are in [`results/results.json`](results/results.json).

**Metroid Prime** (start: the docking hangar outside the frigate)

| Player | Points | Furthest | Answers | Cost |
| --- | --- | --- | --- | --- |
| Human | 26 | Reactor Core, 14 rooms on | - | - |
| anthropic/claude-opus-5.6 (medium reasoning) | 12 | first room, both barriers down | 122 | $1.82 |
| openai/gpt-6.2-astra | 12 | first room, both barriers down | 136 | $13.40 |
| openai/gpt-6.3-astra (medium reasoning) | 12 | first room, both barriers down | 94 | $2.51 |
| google/gemini-4-neon | 9 | first room | 40 | $1.67 |
| google/gemini-3.8-flash | 3 | first room | 75 | $1.01 |
| anthropic/claude-haiku-5.5 | 1 | first room | 356 | $1.35 |
| openai/gpt-5.6-luna | 1 | first room | 137 | $0.46 |
| openai/gpt-5.6-terra | 1 | first room | 122 | $3.84 |

**The Simpsons: Hit & Run** (start: Level 1, first mission)

| Player | Points | Furthest | Answers | Cost |
| --- | --- | --- | --- | --- |
| Human | 41 | mission 3 | - | - |
| anthropic/claude-opus-5.6 (medium reasoning) | 3 | first mission: told to drive to the Kwik-E-Mart | 148 | $2.42 |
| google/gemini-4-neon | 2 | first mission: told to drive to the Kwik-E-Mart | 55 | $2.08 |
| openai/gpt-6.2-astra | 2 | first mission: reached the Kwik-E-Mart | 135 | $13.18 |
| openai/gpt-6.3-astra (medium reasoning) | 2 | first mission: reached the Kwik-E-Mart | 98 | $2.62 |
| google/gemini-3.8-flash | 0 | first mission | 49 | $0.50 |
| anthropic/claude-haiku-5.5 | 0 | first mission | 228 | $0.55 |
| openai/gpt-5.6-luna | 0 | first mission | 112 | $0.29 |
| openai/gpt-5.6-terra | 0 | first mission | 125 | $2.95 |

Points and distance can disagree here, because a point is given for each new
instruction that shows on screen and some players skip past one. Claude Opus 5.6
has one point more than the two GPT Astra models, but they got further in the
mission.

**Spider-Man 2** (start: a rooftop in New York)

| Player | Points | Furthest | Answers | Cost |
| --- | --- | --- | --- | --- |
| Human | 7 | Chapter 3 | - | - |
| openai/gpt-6.2-astra | 2 | Chapter 2 | 118 | $13.49 |
| google/gemini-4-neon | 0 | Chapter 1 | 61 | $2.23 |

**Tony Hawk's Pro Skater 4** (start: career mode, first talk prompt)

| Player | Points | Furthest | Answers | Cost |
| --- | --- | --- | --- | --- |
| Human | 1 | 1 goal completed | - | - |
| google/gemini-3.8-flash | 0 | no goal completed | 107 | $1.35 |

What these runs show: in ten minutes no model left the first room of Metroid
Prime or finished the first mission of The Simpsons: Hit & Run, while a human
on a keyboard got 14 rooms and 3 missions further. The one model that reached
a new stage anywhere was gpt-6.2-astra, with Chapter 2 of Spider-Man 2. The
raw run logs (`runs/`) are not committed, so the scores themselves cannot be
recomputed from the repository alone.

## The rules

1. **The game never pauses.** Humans play in real time, so slow thinking has
   to cost the model, as it costs a slow player.
2. **Screen only.** The model gets no game memory or other hidden data. A
   human sees only the picture.
3. **The newest frame arrives the moment the model is free**, together with
   its game time and the buttons currently held. A human never asks for a
   frame; their eyes go back to the screen as soon as their mind is free.
4. **The model answers with timed holds on the game clock.** Humans fire off
   ready-made timed movements ("jump and hold for half a second"). Without
   timing, a short hop or a precise jump is impossible.
5. **Nothing happens in the past.** A hold whose start has already passed
   when the answer arrives starts at once; one whose end has also passed is
   dropped.
6. **A new answer replaces whatever is still waiting** from the previous one.
   Humans change their minds mid-move when they see something new.
7. **Buttons stay held until released.** That is how a real controller and a
   human thumb work.

Memory lives in the model's own context: every earlier turn is kept in the
conversation, screenshots included. This is the rule since 2026-12-22; before
that only the newest 4 to 7 screenshots were kept. Sound and a decision-rate
cap are left out for now.

## What the model sees and says

Input, sent automatically the moment the model is free:

```
frame: <newest screenshot>
frame_time_ms: 12480
held: {"RIGHT": "since 11900"}
```

Output, JSON:

```json
{
  "note": "pit ahead, jumping over it",
  "actions": [
    {"hold": "B", "from": 15200, "to": 15900},
    {"hold": "A", "from": 15350, "to": 15650},
    {"stick": "MAIN", "x": 1.0, "y": 0.0, "from": 15200, "to": 16000},
    {"release": "RIGHT", "at": 15900}
  ]
}
```

A hold without `"to"` stays held until a later `release`.

## Scoring

Scoring is separate from play. The bridge inside Dolphin reads a few values
from the emulated console's memory (the current room or mission, object
states, a counter such as Hero Points) and sends them to the harness only.
The model never receives them; it gets the screenshot, the game time and the
held buttons, nothing else.

Each game has a suite file in `suites/` that names the memory addresses, the
route and the goal text given to the model. Points are:

- one per route step (room, mission or chapter) reached in order, so wandering
  back neither adds nor removes progress;
- one per named in-room event (Metroid Prime: the 12 barrier nodes, scan and
  switches of the first hangar), each counted once;
- one per new on-screen mission instruction (The Simpsons: Hit & Run), one per
  Hero Points reward (Spider-Man 2), or one per completed goal (Tony Hawk's
  Pro Skater 4).

Points are comparable within one game, not across games.

## Layout

| Path | What |
| --- | --- |
| `harness/run.py` | The harness: starts Dolphin, feeds frames to the model, sends its actions back |
| `harness/dolphin_bridge.py` | Runs inside Dolphin. Owns the game clock, applies the timed holds every frame, captures frames |
| `harness/protocol.py` | Length-prefixed JSON messages over a local socket, shared by both sides |
| `harness/model.py` | OpenRouter client and the system prompt |
| `harness/progress.py` | Turns the bridge's scoring messages into points |
| `harness/batch.py` | Runs a list of models, a limited number of games at a time |
| `harness/live.py`, `report.py`, `compare.py` | Live page, per-run report, comparison chart |
| `harness/dev_session.py`, `devctl.py` | Developer session for building a suite: save states, memory reads. Never part of a benchmark run |
| `harness/charts.py` | Collects finished runs into `results/results.json` and draws the charts above (needs matplotlib) |
| `results/` | The published scores and charts |
| `suites/` | One JSON file per game: goal, route, memory addresses for scoring, start state |
| `setup.ps1` | Downloads the Dolphin scripting build into `emulator/dolphin` |
| `games/` | Your own game images (`.iso`, `.rvz`, `.gcm`, `.dol`); not committed |
| `runs/` | Logs and frames of each run; not committed |

## Setup

Windows only: the harness places the Dolphin window through the Win32 API and
`setup.ps1` unpacks Dolphin with 7-Zip, which it expects in
`C:\Program Files\7-Zip`.

```powershell
.\setup.ps1                         # downloads Dolphin scripting-preview4
copy .env.example .env              # then put your OpenRouter key in it
pip install -r requirements.txt
```

## Run

```powershell
python harness\run.py --game games\mygame.iso --model google/gemini-3.8-flash --goal "Finish the first level"   # 10 minutes by default
```

With `--suite` the run is scored and uses the suite's goal and game path:

```powershell
python harness\run.py --suite metroid-prime --model google/gemini-3.8-flash
```

A suite expects two things you have to provide yourself: your own copy of the
game at the path in the suite's `game` field (matching the disc id in the file
name, for example `GM8E01` revision 2 for Metroid Prime), and a save state at
its `start_state` path. The start states used for the results above are not in
the repository, because a save state contains game data. Make your own with
the developer session (`harness\dev_session.py`, then
`python harness\devctl.py save_state <path>`) and point `start_state` at it.
A different start position gives different scores.

### Play it yourself (human baseline)

```powershell
python harness\run.py --suite metroid-prime --human --controls pc     # 10 minutes
```

Same start position, same scoring. Nothing goes to a model; the run folder
gets every room and event, every controller change (`inputs.jsonl`), a
screenshot each second and a save state every 30 seconds. PC controls
(keyboard only): the GameCube B, X, Y, Z, L and R buttons are the same
letter keys, A is J, W/S/A/D the main stick, Q/E strafe, Enter Start,
T/F/G/H the D-pad, 1-4 the C-stick (see `harness/controls/pc_gcpad.ini`).

`--screen` chooses where the Dolphin window goes (Windows only). The default,
`laptop`, puts it on a laptop's built-in display, in the background and
without taking focus; `--screen middle` puts it on the primary monitor,
maximized and in front, which is the one to use when playing yourself. If
the chosen display is not found, the window stays where Dolphin opens it.

### Smoke test without a commercial game

The free homebrew 240p Test Suite (GameCube build) is enough to check frames,
model calls and controller input end to end:

```powershell
curl.exe -L -o gc.zip https://sourceforge.net/projects/testsuite240p/files/OldFiles/Gamecube/GameCube-240pSuite-1.10b.zip/download
# unzip into games\, then:
python harness\run.py --game games\GameCube-240pSuite-1.10b.dol --minutes 0.6 --save-frames --goal "Move the cursor down two entries and open that test pattern with A."
```

Each run writes `runs/<time>-<model>/turns.jsonl` (what the model saw, said
and did, its answer time, how many actions were dropped as already past),
`bridge.log`, and with `--save-frames` every screenshot it was shown.

### Watch runs live

```powershell
python harness\live.py        # http://127.0.0.1:8790/ , this computer only
```

All runs in `runs/` (not `runs/_archive`) as step lines of points over time,
updated every 2 seconds, with the room or event name next to each step.
`--instance N` on run.py runs several models at once, and `harness\batch.py`
queues a list of models with a limit on how many games run at the same time.

Two static pages can be built from the same logs:

```powershell
python harness\report.py runs\<run-folder>    # writes report.html into that run folder
python harness\compare.py                     # writes runs\compare.html, all runs on one chart
```

The game clock is the emulator's frame counter (about 59.94 frames per
second), and the emulator runs at normal speed, so game time and wall time
move together.
