"""Run several models one after another, at most N games at a time.

    python harness/batch.py --parallel 3 google/gemini-3.8-flash anthropic/claude-sonnet-5.5 ...

Counts every running Dolphin.exe (also games started elsewhere) against the
limit, gives each run a free --instance number, and passes the remaining
options through to run.py.
"""

import argparse
import subprocess
import sys
import time
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def dolphins():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Dolphin.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return sum(1 for line in out.splitlines() if "Dolphin" in line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--suite", default="metroid-prime")
    ap.add_argument("--first-instance", type=int, default=2,
                    help="instance numbers to use start here (0/1 may be in use elsewhere)")
    args, rest = ap.parse_known_args()

    todo = list(args.models)
    running = {}  # instance -> (model, Popen)
    while todo or running:
        for inst, (model, p) in list(running.items()):
            if p.poll() is not None:
                print(f"finished: {model} (instance {inst}, exit {p.returncode})", flush=True)
                del running[inst]
        if todo and dolphins() < args.parallel:
            inst = args.first_instance
            while inst in running:
                inst += 1
            model = todo.pop(0)
            cmd = [sys.executable, "-u", os.path.join(HERE, "run.py"), "--suite", args.suite,
                   "--model", model, "--instance", str(inst), "--save-frames", *rest]
            log = open(os.path.join(HERE, "..", "runs", f"batch-{inst}-{model.replace('/', '_')}.log"), "w")
            running[inst] = (model, subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT))
            print(f"started: {model} (instance {inst})", flush=True)
            time.sleep(25)  # let it boot before counting Dolphins again
        time.sleep(3)
    print("batch done", flush=True)


if __name__ == "__main__":
    main()
