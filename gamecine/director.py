"""Shot planning: from events and camera tracks to an ordered list of shots.

1. score every event with the configured weights
2. moments = windows [t - pre, t + post] around scored events, merged when close
3. each moment gets the camera that was following the player who made it
   (cameras that were on someone else do not show the moment)
4. shots are kept between min and max length, best first up to the target
   length, then put back in match order
5. some strong shots get slow motion around their peak (seeded, repeatable)
"""
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import events as ev

MULTIKILL_LEVELS = {"TRIPLE FRAG": 0, "RAGE": 1, "MASSACRE": 2, "MAYHEM": 3, "BERSERKER": 4, "CARNAGE": 5, "ARMAGEDDON": 6}


@dataclass
class Shot:
    camera: int
    role: str
    following: str
    media_id: str
    video: str
    has_audio: bool
    media_start: float            # capture-clock time the camera's recording started
    t_in: float                   # capture clock
    t_out: float
    events: List[ev.Event] = field(default_factory=list)
    peak: Optional[ev.Event] = None
    score: float = 0.0
    slowmo: Optional[Tuple[float, float, float]] = None   # (from, to, factor) in shot seconds
    ai: Optional[dict] = None                              # AI director's view: score, title, reason

    @property
    def src_in(self):
        return self.t_in - self.media_start

    @property
    def src_out(self):
        return self.t_out - self.media_start

    @property
    def duration(self):
        return self.t_out - self.t_in


def score_event(e, w):
    if e.type == ev.KILL:
        return w.get(ev.KILL, 0) + float(e.tag("ended_spree") or 0) * w.get("ended_spree_per_frag", 0)
    if e.type == ev.MULTIKILL:
        return w.get(ev.MULTIKILL, 0) + MULTIKILL_LEVELS.get(e.tag("multikill") or "", 0) * w.get("multikill_level", 0)
    return float(w.get(e.type, 0))


class Director:
    def __init__(self, cfg):
        self.d = cfg["director"]
        self.rng = random.Random(self.d["slowmo"]["seed"])

    def moments(self, events):
        for e in events:
            e.score = score_event(e, self.d["weights"])
        # a moment belongs to one player: only their consecutive actions merge
        wins, open_by_actor = [], {}
        for e in sorted((e for e in events if e.score > 0), key=lambda e: e.t):
            a, b = e.t - self.d["pre_seconds"], e.t + self.d["post_seconds"]
            w = open_by_actor.get(e.actor)
            if w and a - w["b"] <= self.d["merge_gap_seconds"]:
                w["b"] = max(w["b"], b)
                w["events"].append(e)
            else:
                w = {"a": a, "b": b, "events": [e], "actor": e.actor}
                wins.append(w)
                open_by_actor[e.actor] = w
        return wins

    def _camera_for(self, win, tracks, media):
        actors = Counter({win["actor"]: 1})
        peak = max(win["events"], key=lambda e: e.score)
        for actor, _ in actors.most_common():
            for tr in tracks:
                m = tr.media_at(win["a"]) or tr.media_at(peak.t)
                if tr.following_at(peak.t) == actor and m and m[1] in media:
                    return tr, actor, m, peak
        if not self.d["require_camera_on_actor"]:
            for tr in tracks:
                m = tr.media_at(peak.t)
                if m and m[1] in media:
                    return tr, tr.following_at(peak.t) or "?", m, peak
        return None

    def plan(self, events, tracks, media, rerank=None):
        """media: id -> (path, duration, has_audio). Returns shots in match order.
        rerank(shots) may rescore the candidates (e.g. an AI look at their frames) before selection."""
        shots = self.candidates(events, tracks, media)
        if rerank:
            rerank(shots)
        return self.select(shots)

    def candidates(self, events, tracks, media):
        d = self.d
        shots = []
        for w in self.moments(events):
            pick = self._camera_for(w, tracks, media)
            if not pick:
                continue
            tr, actor, (mstart, mid), peak = pick
            path, dur, audio = media[mid]
            a, b = w["a"], w["b"]
            if b - a < d["min_shot_seconds"]:
                pad = (d["min_shot_seconds"] - (b - a)) / 2
                a, b = a - pad, b + pad
            if b - a > d["max_shot_seconds"]:
                a = max(a, peak.t - d["max_shot_seconds"] * 0.6)
                b = a + d["max_shot_seconds"]
            a, b = max(a, mstart), min(b, mstart + dur)
            if b - a < 2:
                continue
            bonus = d["weights"].get("camera_on_actor_bonus", 0) if tr.following_at(peak.t) == actor else 0
            shots.append(Shot(camera=tr.index, role=tr.role, following=actor, media_id=mid, video=path, has_audio=audio,
                              media_start=mstart, t_in=a, t_out=b, events=[e for e in events if a <= e.t <= b and actor in (e.actor, e.target) and e.text()],
                              peak=peak, score=sum(e.score for e in w["events"]) + bonus))
        return shots

    def select(self, shots):
        d = self.d
        chosen, total = [], 0.0
        for s in sorted(shots, key=lambda s: -s.score):
            if total >= d["target_seconds"]:
                break
            if any(min(s.t_out, c.t_out) - max(s.t_in, c.t_in) > 0.5 * min(s.duration, c.duration) for c in chosen):
                continue  # mostly the same seconds as a better shot
            chosen.append(s)
            total += s.duration
        chosen.sort(key=lambda s: s.t_in)
        for s in chosen:
            s.slowmo = self._slowmo(s)
        return chosen

    def _slowmo(self, s):
        sm = self.d["slowmo"]
        if not sm["enabled"] or s.peak.score < sm["min_score"] or self.rng.random() >= sm["chance"]:
            return None
        peak = s.peak.t - s.t_in
        a = max(0.3, peak - sm["seconds"] * 0.6)
        b = min(s.duration - 0.3, a + sm["seconds"])
        return (a, b, float(sm["factor"])) if b - a > 0.5 else None
