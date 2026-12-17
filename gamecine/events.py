"""Game-agnostic events.

Every adapter turns its raw source (console log, demo parser, API, OCR) into
these. Types are actor-action-target names, so scoring and editing never need
to know which game produced them.
"""
from dataclasses import asdict, dataclass, field
from typing import Optional

# canonical types (extend as adapters need them)
KILL = "player-killed-player"
SUICIDE = "player-killed-self"
MULTIKILL = "player-made-multikill"
FIRST_BLOOD = "player-drew-first-blood"
FLAG_TAKEN = "player-took-flag"
FLAG_CAPTURED = "player-captured-flag"
FLAG_RETURNED = "player-returned-flag"
FLAG_LOST = "player-lost-flag"
JOIN = "player-joined"
LEAVE = "player-left"
UNLOCK = "player-unlocked"


@dataclass
class Event:
    t: float                      # seconds on the capture clock (wall clock of the capture machine)
    type: str                     # canonical actor-action-target type
    actor: Optional[str] = None   # player name as shown in game
    target: Optional[str] = None
    weapon: Optional[str] = None
    tags: list = field(default_factory=list)   # e.g. ["multikill:TRIPLE FRAG", "ended_spree:4", "team:RED"]
    source: str = "unknown"       # console | demo | api | ocr | audio
    confidence: float = 1.0
    raw: dict = field(default_factory=dict)
    score: float = 0.0            # filled by the director

    def tag(self, key):
        for t in self.tags:
            k, _, v = t.partition(":")
            if k == key:
                return v
        return None

    def text(self):
        """Short human line for overlays and chapters."""
        if self.type == KILL:
            s = f"{self.actor}  >  {self.target}"
            if self.weapon:
                s += f"   [{self.weapon}]"
            if self.tag("ended_spree"):
                s += f"   ends {self.tag('ended_spree')}-spree"
            return s
        if self.type == MULTIKILL:
            return f"{self.actor}: {self.tag('multikill')}!"
        if self.type == FIRST_BLOOD:
            return f"{self.actor} drew FIRST BLOOD"
        if self.type in (FLAG_TAKEN, FLAG_CAPTURED, FLAG_RETURNED, FLAG_LOST):
            verb = {FLAG_TAKEN: "took", FLAG_CAPTURED: "captured", FLAG_RETURNED: "returned", FLAG_LOST: "lost"}[self.type]
            secs = f" ({self.tag('seconds')} s)" if self.tag("seconds") else ""
            return f"{self.actor} {verb} the {self.tag('team') or ''} flag{secs}"
        return ""

    def to_dict(self):
        return asdict(self)
