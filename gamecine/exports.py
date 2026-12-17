"""Everything written next to the video: tags per shot, the cut index,
events as JSONL, MP4 chapters and an OpenTimelineIO timeline."""
import json
import os
import re
from collections import Counter, defaultdict

from . import events as ev


def handle(name):
    """Plain handle for matching an in-game name to a username later."""
    return re.sub(r"[^0-9A-Za-z_.-]+", "", name or "").lower() or None


def shot_players(shot):
    roles = defaultdict(set)
    roles[shot.following].add("pov")
    for e in shot.events:
        if e.type == ev.KILL:
            roles[e.actor].add("killer")
            roles[e.target].add("victim")
        elif e.actor:
            roles[e.actor].add({ev.MULTIKILL: "killer", ev.FIRST_BLOOD: "killer"}.get(e.type, "objective"))
    return [{"name": n, "handle": handle(n), "roles": sorted(r)} for n, r in roles.items() if n]


def shot_tag(n, shot, session, game):
    players = shot_players(shot)
    return {
        "id": f"shot{n:02d}",
        "game": game,
        "match": session.meta.get("target", {}),
        "camera": {"index": shot.camera, "role": shot.role, "following": shot.following},
        "players": players,
        "source": {"media": shot.media_id, "video": os.path.relpath(shot.video, session.dir),
                   "in": round(shot.src_in, 2), "out": round(shot.src_out, 2)},
        "clock": {"in": round(shot.t_in, 2), "out": round(shot.t_out, 2)},
        "score": round(shot.score, 2),
        "events": [{"t": round(e.t, 2), "type": e.type, "actor": e.actor, "target": e.target, "weapon": e.weapon,
                    "tags": e.tags, "text": e.text(), "score": e.score} for e in shot.events],
        "slowmo": {"from": round(shot.slowmo[0], 2), "to": round(shot.slowmo[1], 2), "factor": shot.slowmo[2]} if shot.slowmo else None,
        "ai": shot.ai,
        "tags": sorted({e.type for e in shot.events} | ({"slowmo"} if shot.slowmo else set()) |
                       {f"player:{p['name']}" for p in players} | {f"pov:{shot.following}"}),
    }


def mp4_metadata(tag):
    title = f"{tag['id']} {tag['camera']['following']}: " + "; ".join(e["text"] for e in tag["events"] if e["text"])
    small = {k: tag[k] for k in ("camera", "players", "score", "tags", "slowmo")}
    return {"title": title[:240], "comment": json.dumps(small, ensure_ascii=False)}


def scoreboard(events):
    p = defaultdict(Counter)
    for e in events:
        if e.type == ev.KILL:
            p[e.actor]["kills"] += 1
            p[e.target]["deaths"] += 1
        elif e.type == ev.MULTIKILL:
            p[e.actor]["multikills"] += 1
        elif e.type == ev.FLAG_CAPTURED:
            p[e.actor]["captures"] += 1
    return [{"player": k, "handle": handle(k), **v} for k, v in sorted(p.items(), key=lambda x: (-x[1]["kills"], x[1]["deaths"]))]


def chapters(path, title, tags):
    rows = [";FFMETADATA1", f"title={title}"]
    for t in tags:
        a = int(t["output"]["start"] * 1000)
        b = int((t["output"]["start"] + t["output"]["duration"]) * 1000)
        text = (t.get("ai") or {}).get("title") or "; ".join(e["text"] for e in t["events"] if e["text"])[:120]
        text = re.sub(r"[=;#\\\n]", " ", text or t["camera"]["following"])
        rows += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={a}", f"END={b}", f"title={text}"]
    open(path, "w", encoding="utf-8").write("\n".join(rows) + "\n")


def events_jsonl(path, events, session, game):
    with open(path, "w", encoding="utf-8") as f:
        for i, e in enumerate(events):
            row = {"event_id": f"{session.id}-{i}", "game": game, "match_id": session.id, **e.to_dict()}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def otio(path, tags, session, fps):
    """OpenTimelineIO timeline: one clip per shot on the camera's source video, tags as metadata, events as markers."""
    rt = lambda v: {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": round(v * fps)}
    tr = lambda a, d: {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(a), "duration": rt(d)}
    clips = []
    for t in tags:
        src = t["source"]
        clips.append({
            "OTIO_SCHEMA": "Clip.2", "name": f"{t['id']} {t['camera']['following']}",
            "source_range": tr(src["in"], src["out"] - src["in"]),
            "media_references": {"DEFAULT_MEDIA": {"OTIO_SCHEMA": "ExternalReference.1", "target_url": src["video"],
                                                   "available_range": None, "metadata": {}, "name": src["media"]}},
            "active_media_reference_key": "DEFAULT_MEDIA",
            "markers": [{"OTIO_SCHEMA": "Marker.2", "name": e["text"], "color": "RED", "comment": e["type"],
                         "marked_range": tr(max(0.0, e["t"] - t["clock"]["in"]) + src["in"], 0), "metadata": {}}
                        for e in t["events"] if e["text"]],
            "metadata": {"gamecine": {k: t[k] for k in ("camera", "players", "score", "tags", "slowmo")}},
            "effects": [], "enabled": True})
    doc = {"OTIO_SCHEMA": "Timeline.1", "name": f"director's cut {session.id}", "global_start_time": None,
           "metadata": {"gamecine": {"session": session.id, "match": session.meta.get("target", {})}},
           "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "markers": [], "effects": [],
                      "enabled": True, "source_range": None,
                      "children": [{"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "metadata": {}, "markers": [],
                                    "effects": [], "enabled": True, "source_range": None, "children": clips}]}}
    json.dump(doc, open(path, "w"), indent=2, ensure_ascii=False)
