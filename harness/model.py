"""OpenRouter client and prompt for GamecubeBench."""

import base64
import json
import os
import re
import time
import urllib.error
import urllib.request

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

SYSTEM_PROMPT = """You are playing a {console} game in real time through a controller.

How this works:
- The game NEVER pauses. While you think, it keeps running at normal speed.
- Each time you finish an answer you get the newest screenshot, its game time
  in milliseconds (frame_time_ms), and what is currently held on the controller.
- You answer with timed controller actions on the same game clock. Plan for
  the moment your answer will actually arrive: the game will be later than the
  screenshot by roughly your own answer time, which you are told each turn.
- An action whose start time has already passed when your answer arrives
  starts at once; one whose end has also passed is dropped.
- A new answer replaces everything still waiting from your previous answer.
  A hold that has already started keeps its end time unless your new answer
  mentions the same button or stick.
- Buttons stay held until released (a hold without "to" never ends by itself).

{controller}

Answer with ONLY a JSON object, no other text:
{
  "note": "one short sentence: what you see and intend",
  "actions": [
    {"hold": "A", "from": 15350, "to": 15650},
    {"stick": "MAIN", "x": 1.0, "y": 0.0, "from": 15200, "to": 16000},
    {"release": "B", "at": 15900}
  ]
}
An empty "actions" list means: do nothing new.

Your goal: {goal}
"""


GAMECUBE_CONTROLLER = """Controller: buttons A, B, X, Y, Z, Start, Up, Down, Left, Right (D-pad), L, R.
Sticks: MAIN (movement) and C (camera), x and y from -1.0 to 1.0
(x: -1 left, +1 right; y: -1 down, +1 up). A stick returns to centre at "to"."""

def load_env(path):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class Player:
    def __init__(self, model, goal, keep_images=0, max_tokens=800, reasoning=None,
                 console="Nintendo GameCube", controller=GAMECUBE_CONTROLLER):
        self.model = model
        self.keep_images = keep_images
        self.max_tokens = max_tokens
        self.reasoning = reasoning
        self.key = os.environ.get("OPENROUTER_API_KEY")
        if not self.key:
            raise SystemExit("OPENROUTER_API_KEY missing: put it in .env")
        prompt = (SYSTEM_PROMPT.replace("{goal}", goal).replace("{console}", console)
                  .replace("{controller}", controller))
        self.messages = [{"role": "system", "content": prompt}]

    def _trim_images(self):
        """keep_images 0 (the default since 2026-12-22): nothing is ever removed, the
        model keeps every screenshot and every answer of the run.

        Otherwise only the newest frames keep their pixels.

        Trimming in batches keeps the prompt cache working: OpenRouter/OpenAI only
        reuse a cached prompt when the new prompt extends the old one unchanged, and
        removing one old screenshot every turn changed the history every turn (0 cache
        hits in run 20261212-123515). So screenshots pile up to 2*keep_images - 1
        and are then cut back to keep_images in one go; between cuts every prompt
        extends the previous one."""
        if not self.keep_images:
            return
        with_img = [m for m in self.messages if m["role"] == "user" and isinstance(m["content"], list)
                    and any(p.get("type") == "image_url" for p in m["content"])]
        if len(with_img) <= max(1, 2 * self.keep_images - 1):
            return
        seen = 0
        for m in reversed(self.messages):
            if m["role"] != "user" or not isinstance(m["content"], list):
                continue
            has_img = any(p.get("type") == "image_url" for p in m["content"])
            if not has_img:
                continue
            seen += 1
            if seen > self.keep_images:
                m["content"] = [p for p in m["content"] if p.get("type") != "image_url"]
                m["content"].append({"type": "text", "text": "[older screenshot removed]"})

    def act(self, image_bytes, info_text, mime="image/webp"):
        img = f"data:{mime};base64," + base64.b64encode(image_bytes).decode("ascii")
        self.messages.append({"role": "user", "content": [
            {"type": "text", "text": info_text},
            {"type": "image_url", "image_url": {"url": img}},
        ]})
        self._trim_images()
        body = {"model": self.model, "messages": self.messages, "max_tokens": self.max_tokens}
        if self.model.startswith("anthropic/"):
            # Claude only caches when asked; OpenAI and Gemini do it by themselves.
            body["cache_control"] = {"type": "ephemeral"}
        if self.reasoning:
            body["reasoning"] = {"effort": self.reasoning}
        req = urllib.request.Request(
            OPENROUTER_URL, data=json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
                     "X-Title": "GamecubeBench"})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                resp = json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            self.messages.pop()
            return {"error": f"HTTP {e.code}: {detail}", "latency_s": time.perf_counter() - t0}
        except (urllib.error.URLError, TimeoutError) as e:
            self.messages.pop()
            return {"error": str(e), "latency_s": time.perf_counter() - t0}
        latency = time.perf_counter() - t0
        text = (resp.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        self.messages.append({"role": "assistant", "content": text})
        parsed = parse_answer(text)
        parsed["latency_s"] = latency
        parsed["raw"] = text
        parsed["usage"] = resp.get("usage")
        return parsed


def parse_answer(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"actions": [], "note": "", "parse_error": "no JSON object"}
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        return {"actions": [], "note": "", "parse_error": str(e)}
    actions = obj.get("actions") if isinstance(obj.get("actions"), list) else []
    return {"actions": [a for a in actions if isinstance(a, dict)], "note": str(obj.get("note", ""))}
