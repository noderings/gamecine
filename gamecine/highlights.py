"""Tags: what happens in the footage and when, so the edit can treat each moment on purpose.

Every kill becomes a tag, and kills by one player in quick succession (each within
`director.tags.chain_gap_seconds` of the last) become a double kill or a triple kill
(three or more). The local vision model then looks at the frame of each kill in a
multi-kill and says whether the kill can actually be seen (a player hit, exploding or
going down near the centre of the picture). The edit slows down only confirmed
multi-kills, from a little before the first kill to just after the last.

Tags go to tags.json in the session and to cut.json.
"""
import base64
import os
import subprocess

from . import events as ev

KINDS = {1: "kill", 2: "double_kill"}


def kills(events):
    return sorted((e for e in events if e.type == ev.KILL and e.actor and e.target and e.actor != e.target), key=lambda e: e.t)


def multikills(events, gap):
    """Chains of kills by one player, each within `gap` seconds of the previous: lists of events."""
    chains, open_ = [], {}
    for e in kills(events):
        c = open_.get(e.actor)
        if c and e.t - c[-1].t <= gap:
            c.append(e)
        else:
            c = [e]
            chains.append(c)
            open_[e.actor] = c
    return [c for c in chains if len(c) >= 2]


def tag(events, cfg):
    """All tags: one per kill, one per double/triple kill."""
    t = cfg["director"].get("tags") or {}
    gap = float(t.get("chain_gap_seconds", 3.0))
    out = []
    for e in kills(events):
        out.append({"type": "kill", "t": round(e.t, 2), "actor": e.actor, "targets": [e.target], "weapon": e.weapon})
    for c in multikills(events, gap):
        out.append({"type": "triple_kill" if len(c) >= 3 else "double_kill", "t": round(c[0].t, 2), "t_end": round(c[-1].t, 2),
                    "actor": c[0].actor, "targets": [e.target for e in c], "weapons": sorted({e.weapon or "?" for e in c}),
                    "kills": [round(e.t, 2) for e in c]})
    return sorted(out, key=lambda x: (x["t"], x["type"]))


CONFIRM_PROMPT = (
    "This is one frame from a first-person shooter match video, at the moment the player kills an opponent. "
    "Answer about what is visible in the picture, not about any text on screen.\n"
    "kill_visible: is an opponent visibly being hit, exploding, bursting into pieces or falling, in the picture?\n"
    "enemy_visible: is another player character visible at all?"
)
CONFIRM_SCHEMA = {"type": "object", "properties": {"kill_visible": {"type": "boolean"}, "enemy_visible": {"type": "boolean"}},
                  "required": ["kill_visible", "enemy_visible"]}


def _b64_frame(video, t, out):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, t):.2f}", "-i", video,
                    "-frames:v", "1", "-vf", "scale=512:-2", "-q:v", "4", out], check=True)
    return base64.b64encode(open(out, "rb").read()).decode()


def confirm(tags, shots, cfg, workdir, log=print):
    """For each double/triple kill inside a shot (made by the player that shot follows), ask the local
    model about the frame of each kill. Sets tag["shot"], tag["ai"] and tag["confirmed"]."""
    a = cfg["director"]["ai"]
    use_ai = a["enabled"]
    if use_ai:
        from . import ai_director
        host, model = a["host"].rstrip("/"), a["model"]
        try:
            ai_director.ensure_server(host, model)
        except Exception as e:
            log(f"  tags: AI unavailable ({type(e).__name__}: {e}); multi-kills taken as they are")
            use_ai = False
    os.makedirs(workdir, exist_ok=True)
    for tg in tags:
        if tg["type"] not in ("double_kill", "triple_kill"):
            continue
        for n, s in enumerate(shots):
            if s.following == tg["actor"] and s.t_in <= tg["kills"][0] - 0.5 and tg["kills"][-1] + 0.3 <= s.t_out:
                tg["shot"] = n
                break
        if "shot" not in tg:
            continue
        s = shots[tg["shot"]]
        if not use_ai:
            tg["confirmed"] = True
            continue
        seen = []
        for k, kt in enumerate(tg["kills"]):
            try:
                img = _b64_frame(s.video, kt - s.media_start - 0.1, os.path.join(workdir, f"tag_{n}_{k}.jpg"))
                from . import ai_director
                v = ai_director.ask(host, model, CONFIRM_PROMPT, [img], int(a["timeout_seconds"]), schema=CONFIRM_SCHEMA)
            except Exception as e:
                log(f"  tags: frame check failed ({type(e).__name__}: {e})")
                continue
            seen.append(bool(v.get("kill_visible") or v.get("enemy_visible")))
        tg["ai"] = {"model": model, "kills_seen": sum(seen), "frames": len(seen)}
        # a multi-kill is worth slowing down when the model saw at least one of its kills on screen
        tg["confirmed"] = sum(seen) >= 1
        log(f"  tag {tg['type']:<11} {tg['actor']:<20} {len(tg['kills'])} kills, seen in {sum(seen)}/{len(seen)} frames"
            f" -> {'slow-mo' if tg['confirmed'] else 'no slow-mo'}")
    return tags
