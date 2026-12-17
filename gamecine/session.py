"""A session is one watched match and everything made from it.

<out_dir>/<id>/
  session.json        game, target, cameras, timings, host
  raw/                adapter material (logs, demos)
  render/             one video per camera recording
  work/               temporary edit files
  cut/                shot files and their .json tags (if kept)
  directors_cut.mp4   the result, with chapters and metadata
  cut.json            the full index: config, players, events, shots with tags
  events.jsonl        all events, one per line
  directors_cut.otio  timeline for Resolve / Premiere (via OpenTimelineIO)
"""
import json
import os
import time


class Session:
    def __init__(self, path, meta=None):
        self.dir = os.path.abspath(path)
        self.id = os.path.basename(self.dir)
        self.meta = meta if meta is not None else self._load()
        for sub in ("raw", "render", "work", "cut"):
            os.makedirs(os.path.join(self.dir, sub), exist_ok=True)

    @classmethod
    def new(cls, out_dir, game):
        sid = f"{game}-{time.strftime('%Y%m%d-%H%M%S')}"
        path = os.path.join(out_dir, sid)
        os.makedirs(path, exist_ok=True)
        s = cls(path, {"id": sid, "game": game, "created": time.strftime("%Y-%m-%d %H:%M:%S")})
        s.save()
        return s

    def _load(self):
        return json.load(open(os.path.join(self.dir, "session.json")))

    def save(self):
        json.dump(self.meta, open(os.path.join(self.dir, "session.json"), "w"), indent=2, ensure_ascii=False)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)
