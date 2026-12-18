"""Shot planning: from events and camera tracks to an ordered list of shots.

1. score every event with the configured weights
2. moments = windows [t - pre, t + post] around scored events, merged when close
3. each moment gets the camera that was following the player who made it
   (cameras that were on someone else do not show the moment)
4. a shot runs on to the followed player's death when it comes soon, so it
   ends on the death instead of cutting away a few seconds after a kill
5. players are ranked by kills over the whole session; the top ones weigh more
   (`director.rank_weights`), and with `director.order` "rank" the cut shows the
   top fragger first, then the next, each in match order
6. shots are kept between min and max length, best first up to the target
   length
"""
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional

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


def kill_ranking(events):
    """Players by kills over the whole session, most first (suicides and world kills not counted)."""
    k = Counter(e.actor for e in events if e.type == ev.KILL and e.actor and e.target and e.actor != e.target)
    return [p for p, _ in k.most_common()], k


class Director:
    def __init__(self, cfg, recording_start=None):
        self.d = cfg["director"]
        # media id -> when its recording (its map) started; a rendered window starts later than that
        self.recording_start = recording_start or {}
        self.rng = random.Random(self.d["seed"])
        self.rank = {}

    def _rank_factor(self, player):
        w = self.d.get("rank_weights") or []
        r = self.rank.get(player)
        return float(w[r]) if r is not None and r < len(w) else 1.0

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
                m = tr.media_at(peak.t) or tr.media_at(win["a"])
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
        ranked, _ = kill_ranking(events)
        self.rank = {p: i for i, p in enumerate(ranked)}
        deaths = {}
        for e in events:
            if e.type in (ev.KILL, ev.SUICIDE) and (e.target or e.actor):
                deaths.setdefault(e.target or e.actor, []).append(e.t)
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
            last = max(e.t for e in w["events"])
            death = next((t for t in sorted(deaths.get(actor, [])) if t >= last), None)
            if death is not None and death - last <= d["merge_gap_seconds"]:
                nb = max(b, death + d.get("death_tail_seconds", 1.5))  # stay with them until they go down
                if nb - d["max_shot_seconds"] <= peak.t - 3:          # ... unless that would cut the best moment
                    b = nb
            if b - a > d["max_shot_seconds"]:
                a = max(a, b - d["max_shot_seconds"])  # keep the ending, trim the lead-in
            fs, fe = tr.follow_span(peak.t)  # never across a switch to another player
            # each recording starts with a new map: skip its first seconds, before players have spawned
            map_start = self.recording_start.get(mid, mstart)
            a, b = max(a, map_start + d.get("map_start_skip_seconds", 15.0), fs), min(b, mstart + dur, fe)
            if b - a < 2:
                continue
            bonus = d["weights"].get("camera_on_actor_bonus", 0) if tr.following_at(peak.t) == actor else 0
            shots.append(Shot(camera=tr.index, role=tr.role, following=actor, media_id=mid, video=path, has_audio=audio,
                              media_start=mstart, t_in=a, t_out=b, events=[e for e in events if a <= e.t <= b and actor in (e.actor, e.target) and e.text()],
                              peak=peak, score=(sum(e.score for e in w["events"]) + bonus) * self._rank_factor(actor)))
        return shots

    def select(self, shots):
        d = self.d
        chosen, total = [], 0.0
        by_score = sorted(shots, key=lambda s: -s.score)

        def overlaps(s):  # mostly the same seconds as a shot already in
            return any(min(s.t_out, c.t_out) - max(s.t_in, c.t_in) > 0.5 * min(s.duration, c.duration) for c in chosen)

        # first each ranked player's share of the cut (`rank_shares`), so the top fragger leads
        # without crowding out the next ones; then the rest of the time goes to the best shots left
        for r, share in enumerate(d.get("rank_shares") or []):
            budget, used = share * d["target_seconds"], 0.0
            for s in by_score:
                if used >= budget or total >= d["target_seconds"]:
                    break
                if self.rank.get(s.following) != r or s in chosen or overlaps(s):
                    continue
                chosen.append(s)
                used += s.duration
                total += s.duration
        for s in by_score:
            if total >= d["target_seconds"]:
                break
            if s in chosen or overlaps(s):
                continue
            chosen.append(s)
            total += s.duration
        if d.get("order") == "rank":
            chosen.sort(key=lambda s: (self.rank.get(s.following, len(self.rank)), s.t_in))
        else:
            chosen.sort(key=lambda s: s.t_in)
        return chosen
