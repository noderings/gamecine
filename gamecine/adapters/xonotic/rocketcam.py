"""Rocket cam: a camera that rides behind the rocket that made a kill.

There is no free camera in Xonotic's demo player that a script can steer, but the
game's own client code (CSQC) keeps its demo camera in globals the console can
set every frame (`prvm_globalset client current_position ...`), and the console
can read every entity the client knows (`prvm_edicts client`). So:

1. scan: play the demo around each kill and dump the client's entities every
   0.1 s of game time. Projectiles carry origin, velocity and spawn time, and
   rockets fly straight, so a few samples give the whole flight.
2. pick: the rocket that left the followed player (the killer) and ended next
   to another player just before the kill.
3. keyframes: one camera position and angle per rendered frame, behind the
   rocket and looking along its flight, then a short hold on the impact.
   The render executes one keyframe file per frame while the game runs slowed.
"""
import math
import re

# projectiles worth riding: the rocket can be steered in flight, so its path comes from sampled
# positions (every STEP of game time), not from a velocity
FOLLOW = {"models/rocket.md3": "rocket", "models/hagarmissile.mdl": "hagar"}

STEP = 0.05         # seconds of game time between entity dumps
BEFORE, AFTER = 1.6, 0.15   # dump window around the kill (exact demo times from the sync pass)


def scan_steps(kills):
    """Console steps for the scan pass: (demo seconds from load, commands)."""
    steps = []
    for k in sorted(kills):
        t = max(0.5, k - BEFORE)
        if steps and steps[-1][0] >= t - 0.3:  # windows overlap: keep going at this speed
            steps.pop()  # the fast-forward between them
            t = steps[-1][0] + STEP
        else:
            steps.append((round(t - 0.3, 2), "slowmo 0.5"))  # small game steps per frame, so dumps land on time
        while t <= k + AFTER:
            steps.append((round(t, 2), "echo GC_DUMP; cl_cmd rpn time; prvm_globalget client view_origin; "
                                       "prvm_edicts client; echo GC_DUMPEND"))
            t += STEP
        steps.append((round(t, 2), "slowmo 40"))  # fast to the next kill
    return steps


def _vec(s):
    return tuple(float(x) for x in s.strip("'").split())


def parse(text):
    """Samples from a scan log: [(time, view_origin, players {entnum: origin}, projectiles [dict])]."""
    out = []
    for blk in text.split("GC_DUMP \n")[1:]:
        blk = blk.split("GC_DUMPEND")[0]
        m = re.search(r"still on stack: ([-\d.e]+)", blk)
        if not m:
            continue
        t = float(m.group(1))
        vo = re.search(r"\n([-\d.e]+ [-\d.e]+ [-\d.e]+)\n", blk)
        players, proj = {}, []
        for em in re.finditer(r"client EDICT (\d+):\n(.*?)(?=\nclient EDICT|\Z)", blk, re.S):
            f = dict(re.findall(r"^(\w[\w\[\]]*)\s+(.*)$", em.group(2), re.M))
            if f.get("classname") == "ENT_CLIENT_MODEL" and f.get("isplayermodel") and f.get("origin") and \
                    (f.get("model") or "").startswith("models/player/"):
                players[int(f.get("entnum", 0))] = _vec(f["origin"])
            elif f.get("classname") == "ENT_CLIENT_PROJECTILE" and f.get("model") in FOLLOW and f.get("origin"):
                proj.append({"edict": int(em.group(1)), "kind": FOLLOW[f["model"]], "origin": _vec(f["origin"]),
                             "spawn": float(f.get("spawntime", t))})
        out.append((t, _vec(vo.group(1)) if vo else None, players, proj))
    return out


def pick(samples, kill_t, kind="rocket", min_flight=0.25):
    """The followed player's projectile that ended next to another player at the kill.
    Returns {"kind", "spawn", "end", "path": [(t, origin)], "impact"} (demo clock) or None."""
    tracks = {}
    for t, vo, players, proj in samples:
        for p in proj:
            tr = tracks.setdefault((p["edict"], round(p["spawn"], 2)), {"kind": p["kind"], "spawn": p["spawn"], "path": [], "players": []})
            if not tr["path"] or tr["path"][-1][1] != p["origin"]:
                tr["path"].append((t, p["origin"]))
            tr["players"].append((t, players, vo))
    best = None
    for tr in tracks.values():
        if kind and tr["kind"] != kind or len(tr["path"]) < 3:
            continue
        (t1, o1), (tl, ol) = tr["path"][0], tr["path"][-1]
        if not (kill_t - 0.35 <= tl <= kill_t + 0.2) or tl - tr["spawn"] < min_flight:
            continue
        # the caller only asks about kills the followed player made; the rocket must not start or end on them
        vo = tr["players"][-1][2]
        others = [p for p in tr["players"][-1][1].values() if vo is None or math.dist(p, vo) > 100]
        near = min((math.dist(ol, p) for p in others), default=1e9)
        if near > 300:
            continue
        score = abs(tl - kill_t) + near / 600 - min(tl - tr["spawn"], 1.5) / 3  # longer flights look better
        if best is None or score < best[0]:
            best = (score, {"kind": tr["kind"], "spawn": tr["spawn"], "end": tl + STEP / 2, "path": tr["path"], "impact": ol})
    return best[1] if best else None


def _at(path, t):
    """Position on the sampled path at time t (linear between samples, held at the ends)."""
    if t <= path[0][0]:
        return path[0][1]
    for (ta, a), (tb, b) in zip(path, path[1:]):
        if ta <= t <= tb:
            f = (t - ta) / (tb - ta) if tb > ta else 0
            return tuple(a[i] + (b[i] - a[i]) * f for i in range(3))
    return path[-1][1]


def _angles(d):
    yaw = math.degrees(math.atan2(d[1], d[0]))
    pitch = -math.degrees(math.atan2(d[2], math.hypot(d[0], d[1])))  # the demo camera's pitch is positive downwards
    return pitch, yaw


def _unit(d):
    n = math.sqrt(sum(x * x for x in d)) or 1.0
    return tuple(x / n for x in d)


def keyframes(track, fps, slowmo, back=120.0, up=22.0, hold=1.0, look=0.12):
    """[(demo time, position, (pitch, yaw))] one per rendered frame: behind the rocket, looking along
    its flight (direction over the next `look` seconds, so steering turns are smooth), then held
    where it was, looking at the impact."""
    path = track["path"]
    dt = slowmo / fps
    out, t = [], track["spawn"]
    end = path[-1][0]
    while t <= end:
        p = _at(path, t)
        d = _unit(tuple(b - a for a, b in zip(_at(path, t - look), _at(path, t + look))))
        cam = tuple(p[i] - d[i] * back + (up if i == 2 else 0) for i in range(3))
        out.append((round(t, 4), cam, _angles(d)))
        t += dt
    last = out[-1][1] if out else path[-1][1]
    aim = _angles(tuple(track["impact"][i] - last[i] for i in range(3)))
    while t <= end + hold:
        out.append((round(t, 4), last, aim))
        t += dt
    return out


def keyframe_cfg(pos, ang):
    p = " ".join(f"{x:.1f}" for x in pos)
    a = f"{ang[0]:.2f} {ang[1]:.2f} 0"
    # Xonotic's demo camera in free mode draws from current_camera_offset, which eases toward
    # camera_offset (both absolute positions in that mode): set both, and the angles it draws with
    return (f'prvm_globalset client camera_offset "{p}"\n'
            f'prvm_globalset client current_camera_offset "{p}"\n'
            f'prvm_globalset client current_position "{p}"\n'
            f'prvm_globalset client current_angles "{a}"\n'
            f'prvm_globalset client mouse_angles "{a}"\n')
