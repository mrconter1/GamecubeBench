"""Route and event progress from the bridge's "room" and "entities" messages
(scoring side only)."""

import json


def load_suite(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["_rooms"] = {int(k, 16): v for k, v in cfg.get("rooms", {}).items()}
    cfg["_worlds"] = {int(k, 16): v for k, v in cfg.get("worlds", {}).items()}
    events = []
    for e in cfg.get("events", []):
        ids = e.get("all") or [e["eid"]]
        events.append({"name": e["name"], "ids": {int(x, 16) for x in ids}, "active": e["active"]})
    cfg["_events"] = events
    return cfg


# First words of real Simpsons objectives (HUD text), seen in human runs.
OBJECTIVE_VERBS = {"DRIVE", "ENTER", "TALK", "GET", "COLLECT", "FIND", "RACE", "GO", "DESTROY", "FOLLOW",
                   "CHASE", "CATCH", "LOSE", "GIVE", "TAKE", "RETURN", "BRING", "DELIVER", "HIT", "SMASH",
                   "BEAT", "WIN", "ESCAPE", "GET", "PICK", "MEET", "HEAD", "STOP", "PROTECT", "EVADE",
                   "TAIL", "JUMP", "KICK", "BUY", "USE", "RAM", "REACH", "WAIT", "LEAD", "DRIVE"}


def drop_partial_objectives(messages):
    """The HUD types long objectives in; a reading taken mid-typing is a strict
    prefix of the next objective text. Drop those."""
    out = []
    for i, m in enumerate(messages):
        if m.get("type") == "objective":
            nxt = next((n for n in messages[i + 1:] if n.get("type") == "objective"), None)
            if nxt and nxt["text"] != m["text"] and nxt["text"].startswith(m["text"])                     and nxt["frame_time_ms"] - m["frame_time_ms"] < 3000:
                continue
        out.append(m)
    return out


class Progress:
    """Points = route steps reached in order + named events reached.

    A room only counts when it is the next one on the route, so wandering
    back neither adds nor removes progress. Each event counts once."""

    def __init__(self, suite, start_ms=0):
        self.route = suite.get("route", [])
        self.rooms = suite["_rooms"]
        self.worlds = suite["_worlds"]
        self.events = suite["_events"]
        self.reached_ids = set()  # objects that have reached their event state
        self.objectives_seen = set()  # (mission script, objective text)
        ct = suite.get("counter", {})
        self.counter_name, self.counter_unit = ct.get("name", "Score"), int(ct.get("unit", 1))
        self.counter_scale = int(ct.get("scale", 1))  # stored value x scale = value shown in the game
        self.counter_value = None
        self.counter_per_increase = ct.get("mode") == "per_increase"
        self.counter_per_goal = ct.get("mode") == "per_goal"
        # Simpsons: only instruction-like texts count and names get the mission; other games take any text
        self.objective_verbs = suite.get("objective_filter", "") == "verbs"
        # Spider-Man 2: its hint text cycles through tips on a timer, so it is not progress
        self.objectives_off = suite.get("objective_filter", "") == "off"
        self.first = suite.get("first_checkpoint")
        self.start_ms = start_ms
        self.step = 0
        self.started = False
        self.first_reached_ms = None
        self.events_done = []
        self.visits = []
        self.timeline = [(0, 0, "start")]  # (t_ms, points, label)

    @property
    def points(self):
        return self.step + len(self.events_done)

    @property
    def max_points(self):
        return len(self.route) - 1 + len(self.events)

    def _point(self, t, label):
        self.timeline.append((t, self.points, label))
        return f"{t / 1000:7.1f} s  +1 point ({self.points}): {label}"

    def on_room(self, msg):
        room = self.rooms.get(int(msg["room_id"], 16), f"unknown {msg['room_id']}")
        world = self.worlds.get(int(msg["world_id"], 16), f"unknown {msg['world_id']}")
        t = msg["frame_time_ms"] - self.start_ms
        self.visits.append({"t_ms": t, "world": world, "room": room})
        lines = [f"{t / 1000:7.1f} s  room: {room} ({world})"]
        if not self.started:
            if self.route and room == self.route[0]:
                self.started = True
            return lines
        if self.step + 1 < len(self.route) and room == self.route[self.step + 1]:
            self.step += 1
            lines.append(self._point(t, f"room {self.step}: {room}"))
            if room == self.first and self.first_reached_ms is None:
                self.first_reached_ms = t
                lines.append(f"{t / 1000:7.1f} s  FIRST CHECKPOINT reached: {room}")
        return lines

    def on_entities(self, msg):
        t = msg["frame_time_ms"] - self.start_ms
        lines = []
        for eid, _before, after in msg["changes"]:
            for ev in self.events:
                if eid in ev["ids"] and after == ev["active"]:
                    self.reached_ids.add((eid, after))  # the same object can mark two events (online, then shot)
        done = {e["name"] for e in self.events_done}
        for ev in self.events:
            if ev["name"] not in done and {(i, ev["active"]) for i in ev["ids"]} <= self.reached_ids:
                self.events_done.append({"t_ms": t, "name": ev["name"]})
                lines.append(self._point(t, ev["name"]))
        return lines

    def on_objective(self, msg):
        """Objective text (Simpsons): one point for each new objective shown in
        a mission script; the same text again in the same script does not count."""
        t = msg["frame_time_ms"] - self.start_ms
        # Only instructions count: mission titles ("THE COLA CAPER") and
        # "TASK COMPLETE!" are banners, not objectives.
        if self.objectives_off:
            return []
        if self.objective_verbs and msg["text"].split(" ")[0] not in OBJECTIVE_VERBS:
            return []
        if "ERROR TEXT" in msg["text"]:
            return []  # Spider-Man 2's placeholder before the first hint
        key = (msg["script"], msg["text"])
        if key in self.objectives_seen:
            return []
        self.objectives_seen.add(key)
        # A new objective on screen means the previous one was completed: score
        # that one, named after itself ("M0: Talk to marge"). The very first
        # objective is the starting task and scores nothing yet.
        done, self.current_objective = getattr(self, "current_objective", None), msg
        if done is None:
            return []
        # button icons arrive as stand-in characters (% ! " #): drop them
        name = " ".join("".join(ch for ch in done["text"] if ch not in '%!"#$&*').split()).capitalize()
        if self.objective_verbs:
            name = f"M{done['mission']}: {name}"  # Simpsons objectives repeat across missions
        self.events_done.append({"t_ms": t, "name": name})
        return [self._point(t, name)]

    def on_counter(self, msg):
        """A score counter (Spider-Man 2 Hero Points): one point per `unit` gained.
        The first reading is the starting value and scores nothing."""
        t = msg["frame_time_ms"] - self.start_ms
        v = msg["value"]
        prev = self.counter_value
        self.counter_value = v if prev is None else max(prev, v)
        if prev is None or v <= prev:
            return []
        if self.counter_per_goal:
            # each step of the counter is one goal: "Goal 1", "Goal 2", ...
            lines = []
            for k in range(prev + 1, v + 1):
                name = f"{self.counter_name} completed: {k}"
                self.events_done.append({"t_ms": t, "name": name})
                lines.append(self._point(t, name))
            return lines
        if self.counter_per_increase:
            # one step per increase, however large: "+90 hero points (180)"
            name = f"+{v - prev} {self.counter_name.lower()} ({v})"
            self.events_done.append({"t_ms": t, "name": name})
            return [self._point(t, name)]
        gained = v // self.counter_unit - prev // self.counter_unit
        lines = []
        for k in range(1, gained + 1):
            name = f"{self.counter_name} {(prev // self.counter_unit + k) * self.counter_unit * self.counter_scale:,}"
            self.events_done.append({"t_ms": t, "name": name})
            lines.append(self._point(t, name))
        return lines

    def on_message(self, header):
        if header.get("type") == "counter":
            return self.on_counter(header)
        if header.get("type") == "objective":
            return self.on_objective(header)
        if header.get("type") == "room":
            return self.on_room(header)
        if header.get("type") == "entities":
            return self.on_entities(header)
        return []

    def summary(self):
        return {"points": self.points, "max_points": self.max_points,
                "route_steps": len(self.route) - 1, "progress": self.step,
                "furthest_room": self.route[self.step] if self.route else None,
                "events": self.events_done,
                "first_checkpoint": self.first, "first_checkpoint_ms": self.first_reached_ms,
                "timeline": self.timeline, "visits": self.visits}
