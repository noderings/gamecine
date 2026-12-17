"""Live camera direction while a match is being watched.

Game-agnostic: it reads events as they come and decides which player each
camera should follow, by role. The adapter turns the decisions into game
commands (for Xonotic, a `spectate <name>` per camera).

Roles:
  action  the player who scored last
  leader  the top fragger
  streak  the player on the longest active streak (2+), else the runner-up
  second  the runner-up
"""
import time
from collections import Counter

from . import events as ev


class LiveDirector:
    def __init__(self, roles, hold_seconds, refresh_seconds=20):
        self.roles = list(roles)
        self.hold = float(hold_seconds)
        self.refresh = float(refresh_seconds)  # repeat the current choice this often: a missed command must not leave a camera loose
        self.kills, self.streak = Counter(), Counter()
        self.active = Counter()   # anyone seen in a fight recently, so spare cameras have someone else to watch
        self.last_scorer = None
        self.current = [None] * len(self.roles)
        self.since = [0.0] * len(self.roles)
        self.sent = [0.0] * len(self.roles)
        self.unwatchable = [set() for _ in self.roles]

    def feed(self, events):
        for e in events:
            if e.actor:
                self.active[e.actor] += 1
            if e.target:
                self.active[e.target] += 1
            if e.type == ev.KILL:
                self.kills[e.actor] += 1
                self.streak[e.actor] += 1
                self.streak[e.target] = 0
                self.last_scorer = e.actor
            elif e.type in (ev.FLAG_CAPTURED, ev.FIRST_BLOOD):
                self.last_scorer = e.actor
            elif e.type == ev.SUICIDE:
                self.streak[e.actor] = 0
            elif e.type == ev.LEAVE:
                self.kills.pop(e.actor, None)
                self.streak.pop(e.actor, None)
                self.active.pop(e.actor, None)
                for i, c in enumerate(self.current):
                    if c == e.actor:
                        self.since[i] = 0.0  # free the camera now

    def candidates(self, i):
        ranked = [p for p, _ in self.kills.most_common()]
        role = self.roles[i]
        if role == "action":
            c = [self.last_scorer] + ranked
        elif role == "leader":
            c = ranked
        elif role == "streak":
            c = [p for p, s in self.streak.most_common() if s >= 2] + ranked[1:] + ranked
        else:
            c = ranked[1:] + ranked
        c += [p for p, _ in self.active.most_common()]
        return [p for p in c if p and p not in self.unwatchable[i]]

    def reset(self, i):
        """Camera i lost its player (map change, reconnect): the game put it back in free observer mode."""
        self.current[i], self.since[i], self.sent[i] = None, 0.0, 0.0

    def new_map(self):
        """A new match starts: scores and streaks start from zero."""
        self.kills.clear()
        self.streak.clear()
        self.last_scorer = None
        for i in range(len(self.roles)):
            self.reset(i)

    def step(self, now=None):
        """Returns [(camera index, player)] for cameras that should switch now."""
        now = time.time() if now is None else now
        moves = []
        for i in range(len(self.roles)):
            if now - self.since[i] < self.hold:
                if self.current[i] and now - self.sent[i] >= self.refresh:
                    self.sent[i] = now
                    moves.append((i, self.current[i]))
                continue
            taken = {c for j, c in enumerate(self.current) if j != i and c}
            cands = self.candidates(i)
            want = next((c for c in cands if c not in taken), cands[0] if cands else None)
            if want and want != self.current[i]:
                self.current[i], self.since[i], self.sent[i] = want, now, now
                moves.append((i, want))
            elif want and now - self.sent[i] >= self.refresh:
                self.sent[i] = now
                moves.append((i, want))
        return moves
