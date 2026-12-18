"""Camera styles for replay shots, set from the console while the demo plays.

Live shots stay in the player's eyes. A replay shows the same seconds again
from another place, slowed down by the game itself (`slowmo`): the engine
renders every frame, so it is smooth slow motion, not stretched video.

Each style is a set of console variables applied when the window's capture
starts; RESET puts everything back when it ends.
"""

# third person: the chase camera the game draws around the followed player
STYLES = {
    "eyes": {},
    "eyes_slow": {"slowmo": 0.35},
    # behind and a little above the player, HUD hidden
    "wide": {"slowmo": 0.35, "chase_active": 1, "chase_back": 220, "chase_up": 70, "viewsize": 120},
    # ahead of the player, looking back at them
    "front": {"slowmo": 0.35, "chase_active": 1, "chase_front": 1, "chase_back": 120, "chase_up": 16, "viewsize": 120},
}

# Tried and dropped: a high chase camera (it looks where the player looks, so the player leaves the
# frame), chase_overhead (the floor), and Xonotic's demo camera (camera_enable): it moves only with
# live mouse and key input, which a scripted render cannot give it.

RESET = {"slowmo": 1, "chase_active": 0, "chase_front": 0, "chase_overhead": 0, "chase_back": 110, "chase_up": 36,
         "camera_enable": 0, "camera_free": 0, "camera_look_player": 0, "viewsize": 100}


def commands(style):
    if not style:
        return ""
    return "; ".join(f"{k} {v}" for k, v in STYLES[style].items())


def slowmo(style):
    return float(STYLES.get(style or "eyes", {}).get("slowmo", 1))
