"""The contract between the engine and a game.

An adapter knows how to find a match, watch it with one or more cameras,
turn what it saw into events, and render each camera to video. Everything
after that (scoring, shot planning, editing, music, exports) is shared.

Adding a game: subclass GameAdapter in gamecine/adapters/<game>/, implement
the abstract methods, and register it in gamecine/adapters/__init__.py.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class Capabilities:
    offline_render: bool        # replays a recording frame by frame (smooth at any machine speed)
    multi_camera: bool          # several cameras can watch the same match
    max_cameras: int
    game_sound: bool
    public_spectating: bool     # can watch public servers without owning them
    needs: List[str] = field(default_factory=list)   # host requirements, e.g. ["gpu", "windows", "license"]


@dataclass
class Target:
    """A match to watch: server address, replay file, match id..."""
    address: str
    info: Dict = field(default_factory=dict)


@dataclass
class CameraTrack:
    """What one camera recorded: which player it followed when, and its media."""
    index: int
    role: str
    follows: List[Tuple[float, str]] = field(default_factory=list)   # (t, player) on the capture clock
    media: List[Tuple[float, str]] = field(default_factory=list)     # (t the recording started, media id)

    def following_at(self, t) -> Optional[str]:
        cur = None
        for st, p in self.follows:
            if st <= t:
                cur = p
        return cur

    def follow_span(self, t):
        """(start, end) of the stretch around t in which the camera stayed on the same player."""
        start, end, cur = float("-inf"), float("inf"), None
        for st, p in self.follows:
            if st <= t:
                if p != cur:
                    start, cur = st, p
            elif p != cur:
                end = st
                break
        return start, end

    def media_at(self, t) -> Optional[Tuple[float, str]]:
        cur = None
        for st, m in self.media:
            if st <= t:
                cur = (st, m)
        return cur


class GameAdapter(ABC):
    name = "base"

    def __init__(self, cfg, host):
        self.cfg = cfg
        self.host = host
        self.acfg = cfg["adapters"].get(self.name, {})

    @abstractmethod
    def capabilities(self) -> Capabilities:
        ...

    @abstractmethod
    def doctor(self) -> List[str]:
        """Problems that stop this adapter on this host, each with how to fix it. Empty = ready."""

    @abstractmethod
    def discover(self) -> List[Target]:
        """Candidate matches, best first."""

    @abstractmethod
    def capture(self, target: Target, session) -> None:
        """Watch the match and store raw material (logs, demos, video) in the session."""

    @abstractmethod
    def events(self, session) -> list:
        """Events (gamecine.events.Event) from the raw material."""

    @abstractmethod
    def cameras(self, session) -> List[CameraTrack]:
        ...

    @abstractmethod
    def render(self, session) -> Dict[str, str]:
        """Render every camera recording; returns media id -> video path (with game audio if enabled)."""

    def render_seconds(self, session) -> Dict[str, float]:
        """Optional: compute seconds spent rendering each recording (for comparing machines and settings)."""
        return {}

    def players(self, session) -> List[Dict]:
        """Optional: players seen in the match, for tagging and username mapping."""
        return []
