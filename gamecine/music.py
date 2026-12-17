"""Licensed music library: music_dir/tracks.json lists every track with its licence."""
import json
import os
import random


def pick(cfg, seed):
    a = cfg["audio"]
    if not a["music"]:
        return None
    d = cfg["paths"]["music_dir"]
    lib = os.path.join(d, "tracks.json")
    if not os.path.exists(lib):
        return None
    tracks = [dict(t, file=os.path.join(d, t["file"])) for t in json.load(open(lib)) if os.path.exists(os.path.join(d, t["file"]))]
    if not tracks:
        return None
    want = a["music_track"]
    if want == "random":
        return random.Random(seed).choice(tracks)
    for t in tracks:
        if want.lower() in (t["title"].lower(), os.path.basename(t["file"]).lower(), t.get("genre", "").lower()):
            return t
    raise SystemExit(f"music_track '{want}' not in {lib}")


def credit(t):
    return f'"{t["title"]}" by {t["artist"]} ({t["source"]}), licensed under {t["license"]}'
