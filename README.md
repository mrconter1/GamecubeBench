# GamecubeBench

A benchmark where AI models play Nintendo GameCube games in real time, under the same
conditions as a human: they see only the screen, the game never waits for
them, and they act through a controller.

Games run in the Dolphin emulator (Felk's Python scripting build). The
benchmark is GameCube only (named GamecubeBench on 2026-12-12, formerly
RealtimeGameBench).

## The rules

1. **The game never pauses.** Humans play in real time, so slow thinking has
   to cost the model, as it costs a slow player.
2. **Screen only.** No reading of game memory or other hidden data. A human
   sees only the picture.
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

Memory lives in the model's own context (earlier turns are kept in the
conversation). Sound, a decision-rate cap and scoring are left out for now.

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

## Layout

| Path | What |
| --- | --- |
| `harness/run.py` | The harness: starts Dolphin, feeds frames to the model, sends its actions back |
| `harness/dolphin_bridge.py` | Runs inside Dolphin. Owns the game clock, applies the timed holds every frame, captures frames |
| `harness/protocol.py` | Length-prefixed JSON messages over a local socket, shared by both sides |
| `harness/model.py` | OpenRouter client and the system prompt |
| `setup.ps1` | Downloads the Dolphin scripting build into `emulator/dolphin` |
| `games/` | Your own game images (`.iso`, `.rvz`, `.dol`); not committed |
| `runs/` | Logs and frames of each run; not committed |

## Setup

```powershell
.\setup.ps1                         # downloads Dolphin scripting-preview4
copy .env.example .env              # then put your OpenRouter key in it
pip install -r requirements.txt
```

## Run

```powershell
python harness\run.py --game games\mygame.iso --model google/gemini-3.8-flash --suite suites\metroid-prime-gm8e01-r2.json   # 10 minutes by default
```

### Play it yourself (human baseline)

```powershell
python harness
un.py --suite metroid-prime --human --controls pc     # 10 minutes
```

Same start position, same scoring. Nothing goes to a model; the run folder
gets every room and event, every controller change (`inputs.jsonl`), a
screenshot each second and a save state every 30 seconds. PC controls
(keyboard only): the GameCube B, X, Y, Z, L and R buttons are the same
letter keys, A is J, W/S/A/D the main stick, Q/E strafe, Enter Start,
T/F/G/H the D-pad, 1-4 the C-stick (see `harness/controls/pc_gcpad.ini`).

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
`--instance N` on run.py runs several models at once.

The game clock is the emulator's frame counter (about 59.94 frames per
second), and the emulator runs at normal speed, so game time and wall time
move together.
