"""Route progress from the bridge's "room" messages (scoring side only)."""

import json


def load_suite(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["_rooms"] = {int(k, 16): v for k, v in cfg.get("rooms", {}).items()}
    cfg["_worlds"] = {int(k, 16): v for k, v in cfg.get("worlds", {}).items()}
    return cfg


class Progress:
    """A room counts only when it is the next one on the route, so wandering
    back neither adds nor removes progress."""

    def __init__(self, suite, start_ms=0):
        self.route = suite.get("route", [])
        self.rooms = suite["_rooms"]
        self.worlds = suite["_worlds"]
        self.first = suite.get("first_checkpoint")
        self.start_ms = start_ms
        self.step = 0          # index of the furthest route entry reached
        self.started = False
        self.first_reached_ms = None
        self.visits = []

    def on_room(self, msg):
        """Returns a list of human-readable events for this room change."""
        room = self.rooms.get(int(msg["room_id"], 16), f"unknown {msg['room_id']}")
        world = self.worlds.get(int(msg["world_id"], 16), f"unknown {msg['world_id']}")
        t = msg["frame_time_ms"] - self.start_ms
        self.visits.append({"t_ms": t, "world": world, "room": room})
        events = [f"{t / 1000:7.1f} s  room: {room} ({world})"]
        if not self.started:
            if self.route and room == self.route[0]:
                self.started = True
            return events
        if self.step + 1 < len(self.route) and room == self.route[self.step + 1]:
            self.step += 1
            events.append(f"{t / 1000:7.1f} s  progress {self.step}/{len(self.route) - 1}: {room}")
            if room == self.first and self.first_reached_ms is None:
                self.first_reached_ms = t
                events.append(f"{t / 1000:7.1f} s  FIRST CHECKPOINT reached: {room}")
        return events

    def summary(self):
        return {"route_steps": len(self.route) - 1, "progress": self.step,
                "furthest_room": self.route[self.step] if self.route else None,
                "first_checkpoint": self.first, "first_checkpoint_ms": self.first_reached_ms,
                "visits": self.visits}
