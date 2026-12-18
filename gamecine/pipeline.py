"""The stages, in order. Each can run alone on an existing session.

  discover -> capture -> render -> direct -> edit -> export
"""
import copy
from dataclasses import replace
import json
import os
import shutil
import time

from . import adapters, events as ev, exports, highlights, music
from .director import Director
from .editor import Editor, duration, has_audio, video_format
from .host import Host
from .session import Session

STAGES = ["capture", "render", "edit"]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Pipeline:
    def __init__(self, cfg):
        self.cfg = cfg
        self.host = Host()
        self.adapter = adapters.get(cfg["game"], cfg, self.host)

    def doctor(self):
        problems = self.adapter.doctor()
        if not self.host.ffmpeg:
            problems.append("ffmpeg not found: install it (brew install ffmpeg-full / apt install ffmpeg / winget install ffmpeg)")
        elif not self.host.drawtext:
            problems.append("ffmpeg has no drawtext filter (needed for cards and overlays): on a Mac, brew install ffmpeg-full")
        return problems

    def run(self, stages, session=None):
        problems = self.doctor()
        if problems and ("capture" in stages or "render" in stages):
            raise SystemExit("cannot run:\n  - " + "\n  - ".join(problems))
        if session is None:
            session = Session.new(self.cfg["paths"]["out_dir"], self.cfg["game"])
        session.meta["host"] = self.host.report()
        session.save()
        log(f"session {session.dir}")
        result = None
        for stage in ("capture", "render", "edit"):
            if stage in stages:
                t = time.time()
                result = getattr(self, stage)(session)
                session.meta.setdefault("timings", {})[stage] = round(time.time() - t, 1)
                if stage in ("render", "edit"):
                    per = self.adapter.render_seconds(session)
                    if per:
                        session.meta["timings"]["render_compute"] = round(sum(per.values()), 1)
                        session.meta["timings"]["render_per_recording"] = per
                session.save()
        return result

    # ------------------------------------------------------------ stages

    def capture(self, session):
        targets = self.adapter.discover()
        if not targets:
            raise SystemExit("no match to watch")
        t = targets[0]
        session.meta["target"] = {"address": t.address, **t.info}
        session.save()
        log(f"capture {t.address} {t.info} for {self.cfg['capture']['seconds']} s with {self.cfg['capture']['cameras']} cameras")
        self.adapter.capture(t, session)

    def render(self, session):
        log("render")
        if hasattr(self.adapter, "sync"):  # line each demo's clock up with the kill feed before planning
            self.adapter.sync(session)
        if self.cfg["render"]["mode"] == "shots" and hasattr(self.adapter, "media_spans"):
            media = self.adapter.render(session, self.plan_windows(session))
            log(f"rendered {len(media)} shot windows")
        else:
            media = self.adapter.render(session)
            log(f"rendered {len(media)} recordings")

    def plan_windows(self, session):
        """Which seconds of which recording to render: the director picks candidate shots from the
        kill feed and camera logs alone, and only the best `render.window_candidates` of them (plus
        `render.window_pad` seconds each side) are rendered. The edit then chooses among those."""
        r, ai = self.cfg["render"], self.cfg["director"]["ai"]
        spans = self.adapter.media_spans(session)
        media = {mid: (None, dur, True) for mid, (st, dur) in spans.items()}
        director = Director(self.cfg)
        cands = director.candidates(self.adapter.events(session), self.adapter.cameras(session), media)
        k = max(int(r["window_candidates"]), int(ai["max_candidates"]) if ai["enabled"] else 0)
        by_score = sorted(cands, key=lambda s: -s.score)
        top = []
        for rank, share in enumerate(self.cfg["director"].get("rank_shares") or []):  # the edit keeps these shares, so render for them
            top += [s for s in by_score if director.rank.get(s.following) == rank][:max(1, round(k * share))]
        top += [s for s in by_score if s not in top][:max(0, k - len(top))]
        pad, wins = float(r["window_pad"]), {}
        for s in top:
            wins.setdefault(s.media_id, []).append((max(0.0, s.src_in - pad), min(spans[s.media_id][1], s.src_out + pad)))
        merged = {}
        for mid, ws in wins.items():
            out = []
            for a, b in sorted(ws):
                if out and a <= out[-1][1] + 1.0:
                    out[-1] = (out[-1][0], max(out[-1][1], b))
                else:
                    out.append((a, b))
            merged[mid] = out
        rp = self.cfg["director"].get("replays") or {}
        if rp.get("enabled"):  # the big plays again, slowed down, from a third-person angle (another pass of the demo)
            styles = rp["styles"]
            peaks = sorted((s for s in top if s.peak), key=lambda s: -s.score)[:int(rp["render_count"])]
            for i, s in enumerate(peaks):
                t = s.peak.t - s.media_start
                a, b = max(0.0, t - float(rp["before_seconds"])), min(spans[s.media_id][1], t + float(rp["after_seconds"]))
                merged.setdefault(s.media_id, []).append((a, b, styles[i % len(styles)]))
        events = self.adapter.events(session)
        self.plan_slowmo(top, events, merged, spans)
        if hasattr(self.adapter, "scan_projectiles"):
            self.plan_rocketcam(session, top, events, merged, spans)
        total = sum(dur for _, dur in spans.values())
        chosen = sum(w[1] - w[0] for ws in merged.values() for w in ws if len(w) == 2)
        log(f"plan: {len(cands)} candidate shots; rendering the best {len(top)}: {chosen:.0f} s of {total:.0f} s recorded "
            f"({100 * chosen / max(total, 1):.0f}%) in {sum(len(w) for w in merged.values())} windows (replays included)")
        return merged

    @staticmethod
    def match_render(cfg, media):
        """Edit at the size and frame rate the clips were rendered at, not whatever the config says now:
        an edit-only rerun with other settings would otherwise scale every clip up (no new detail) and
        hand the upscaler several times the pixels. Making it bigger is the AI upscale's job."""
        clip = next((p for p, _, _ in media.values()), None)
        if not clip:
            return cfg
        w, h, fps = video_format(clip)
        R = cfg["render"]
        if (int(R["width"]), int(R["height"]), float(R["fps"])) == (w, h, fps):
            return cfg
        log(f"edit at the rendered {w}x{h} {fps:g} fps (config says {R['width']}x{R['height']} {R['fps']} fps)")
        cfg = copy.deepcopy(cfg)
        cfg["render"].update(width=w, height=h, fps=int(fps) if fps == int(fps) else fps)
        return cfg

    @staticmethod
    def special_shots(shots, specials, tracks, media, events, cfg):
        """A shot for each slow-motion multi-kill or rocket cam that no candidate shows from the eyes of
        the player who made it: the director gives each moment one camera, which may follow someone else."""
        from .director import Shot
        d = cfg["director"]
        gap = float((d.get("tags") or {}).get("chain_gap_seconds", 3.0))
        chains = highlights.multikills(events, gap)
        by_cam = {tr.index: tr for tr in tracks}
        out = []
        for r in specials:
            tr = by_cam.get(r["camera"])
            if not tr:
                continue
            if r["style"] == "rocket":
                actor, first, last = r["meta"].get("actor"), r["meta"].get("kill"), r["meta"].get("kill")
            else:
                c = next((c for c in chains if r["t_in"] <= c[0].t and c[-1].t <= r["t_out"]), None)
                if not c:
                    continue
                actor, first, last = c[0].actor, c[0].t, c[-1].t
            if not actor or first is None:
                continue
            if any(s.camera == r["camera"] and s.following == actor and s.t_in <= first - 0.5 and last + 0.3 <= s.t_out
                   for s in shots + out):
                continue
            clip = next(((st, mid) for st, mid in tr.media if mid in media and st <= first - 1 and last + 1 <= st + media[mid][1]), None)
            if not clip or tr.following_at(first) != actor:
                continue
            st, mid = clip
            fs, fe = tr.follow_span(first)
            a = max(st, fs, first - float(d.get("special_lead_seconds", 6.0)))
            b = min(st + media[mid][1], fe, last + float(d.get("special_tail_seconds", 3.0)))
            if b - a < 4:
                continue
            evs = [e for e in events if a <= e.t <= b and actor in (e.actor, e.target) and e.text()]
            path, _, audio = media[mid]
            peak = max((e for e in evs if e.actor == actor), key=lambda e: e.score, default=None)
            if not peak:
                continue
            out.append(Shot(camera=tr.index, role=tr.role, following=actor, media_id=mid, video=path, has_audio=audio,
                            media_start=st, t_in=a, t_out=b, events=evs, peak=peak,
                            score=sum(e.score for e in evs if e.actor == actor)))
        return out

    @staticmethod
    def boost_specials(shots, specials, cfg):
        """Raise candidate shots that hold a rendered slow-motion multi-kill or rocket cam of the player
        they follow, so the moments rendered for them reach the cut."""
        d = cfg["director"]
        bonus = {"eyes_slow": float((d.get("slowmo") or {}).get("shot_bonus", 0)),
                 "rocket": float((d.get("rocketcam") or {}).get("shot_bonus", 0))}
        for s in shots:
            add = 0.0
            for st in ("eyes_slow", "rocket"):
                for r in specials:
                    if r["style"] != st or r["camera"] != s.camera:
                        continue
                    if st == "rocket":
                        k = r["meta"].get("kill")
                        ok = k and s.t_in <= k <= s.t_out and r["meta"].get("actor") == s.following
                    else:
                        ok = s.t_in <= r["t_in"] and r["t_out"] <= s.t_out + 0.5
                    if ok:
                        add += bonus[st]
                        break
            s.score += add

    @staticmethod
    def pick_slowmo(shots, slows, tags):
        """shot index -> the slow-motion clip to put inside it: a rendered slow window holding all the
        kills of a confirmed multi-kill made by the player the shot follows."""
        out = {}
        for tg in tags:
            n = tg.get("shot")
            if n is None or not tg.get("confirmed") or n in out:
                continue
            s = shots[n]
            for r in slows:
                if r["camera"] == s.camera and r["t_in"] <= tg["kills"][0] and tg["kills"][-1] <= r["t_out"] \
                        and s.t_in <= r["t_in"] and r["t_out"] <= s.t_out + 0.5:
                    out[n] = {**r, "t_out": min(r["t_out"], s.t_out), "tag": tg}
                    break
        return out

    @staticmethod
    def pick_rocketcam(shots, rockets, cfg):
        """shot index -> the rocket cam clip to show right after it (a kill the shot shows), best shots first."""
        rc = cfg["director"].get("rocketcam") or {}
        found = {}
        for n, s in enumerate(shots):
            for r in rockets:
                k = r["meta"].get("kill")
                if r["camera"] == s.camera and k and s.t_in <= k <= s.t_out + 0.5 and r["meta"].get("actor") == s.following:
                    if n not in found or r["meta"].get("flight", 0) > found[n]["meta"].get("flight", 0):
                        found[n] = r
        best = sorted(found, key=lambda n: -shots[n].score)[:int(rc.get("count", 3))]
        return {n: found[n] for n in best}

    @staticmethod
    def pick_replays(shots, replays, cfg):
        """shot index -> the replay to show right after it: a replay of the shot's own big play,
        for the best `director.replays.count` shots."""
        rp = cfg["director"].get("replays") or {}
        if not rp.get("enabled") or not replays:
            return {}
        found = {}
        for n, s in enumerate(shots):
            if not s.peak:
                continue
            for r in replays:
                if r["camera"] == s.camera and r["t_in"] <= s.peak.t <= r["t_out"] and s.t_in - 1 <= r["t_in"]:
                    found[n] = r
                    break
        best = sorted(found, key=lambda n: -shots[n].score)[:int(rp["count"])]
        return {n: found[n] for n in best}

    def plan_slowmo(self, top, events, merged, spans):
        """Slow-motion windows, first person: from a little before the first kill of a double or triple
        kill to just after the last, for the player the shot follows. The edit uses only the ones the
        AI confirms (highlights.confirm)."""
        sm = self.cfg["director"].get("slowmo") or {}
        if not sm.get("enabled"):
            return
        gap = float((self.cfg["director"].get("tags") or {}).get("chain_gap_seconds", 3.0))
        done = set()
        for s in top:
            for c in highlights.multikills(events, gap):
                if c[0].actor != s.following or not (s.t_in <= c[0].t and c[-1].t <= s.t_out):
                    continue
                key = (s.media_id, round(c[0].t, 1))
                if key in done:
                    continue
                done.add(key)
                a = max(0.0, c[0].t - float(sm["before_seconds"]) - s.media_start)
                b = min(spans[s.media_id][1], c[-1].t + float(sm["after_seconds"]) - s.media_start)
                merged.setdefault(s.media_id, []).append((a, b, "eyes_slow"))

    def plan_rocketcam(self, session, top, events, merged, spans):
        """Rocket cam windows: for rocket kills by the player a top shot follows, find the rocket in the
        demo (adapter.scan_projectiles) and steer the camera behind it, slowed, to the impact."""
        rc = self.cfg["director"].get("rocketcam") or {}
        if not rc.get("enabled"):
            return
        from .adapters.xonotic import rocketcam
        gap = float((self.cfg["director"].get("tags") or {}).get("chain_gap_seconds", 3.0))
        in_multi = {id(e) for c in highlights.multikills(events, gap) for e in c}
        want, seen = [], set()
        for s in sorted(top, key=lambda s: -s.score):
            for e in events:
                if e.type == ev.KILL and e.weapon in rc["weapons"] and e.actor == s.following and s.t_in <= e.t <= s.t_out \
                        and (s.media_id, round(e.t, 1)) not in seen:
                    seen.add((s.media_id, round(e.t, 1)))
                    want.append((0 if id(e) in in_multi else 1, -s.score, e, s))
        want = sorted(want, key=lambda w: w[:2])[:int(rc["scan_max"])]
        by_demo = {}
        for _, _, e, s in want:
            by_demo.setdefault(s.media_id, []).append((e, s))
        fps, made = int(self.cfg["render"]["fps"]), 0
        for demo, items in by_demo.items():
            rel = [e.t - s.media_start for e, s in items]
            log(f"rocket cam: looking for {len(rel)} rocket(s) in {demo}")
            samples = self.adapter.scan_projectiles(session, demo, rel)
            for (e, s), k in zip(items, rel):
                tr = rocketcam.pick(samples, k, min_flight=float(rc["min_flight_seconds"]))
                if not tr:
                    continue
                flight = tr["end"] - tr["spawn"]
                slow = max(float(rc["min_speed"]), min(float(rc["max_speed"]), flight / float(rc["flight_video_seconds"])))
                kf = rocketcam.keyframes(tr, fps, slow, back=float(rc["behind"]), up=float(rc["above"]),
                                         hold=float(rc["hold_video_seconds"]) * slow)
                merged.setdefault(demo, []).append((round(tr["spawn"] - 0.02, 3), round(kf[-1][0] + 0.02, 3), "rocket",
                                                    {"keyframes": kf, "slowmo": round(slow, 3), "kill": round(e.t, 2),
                                                     "actor": e.actor, "target": e.target, "flight": round(flight, 2)}))
                made += 1
                log(f"rocket cam: {e.actor} -> {e.target}, rocket flew {flight:.2f} s, shown at {slow:.2f}x")
        log(f"rocket cam: {made} of {len(want)} rocket kills have a flight to follow")

    def edit(self, session):
        cfg, E = self.cfg, self.cfg["edit"]
        events = self.adapter.events(session)
        tracks = self.adapter.cameras(session)
        media = {}
        for f in os.listdir(session.path("render")):
            if f.endswith(".mp4"):
                p = session.path("render", f)
                media[f[:-4]] = (p, duration(p), has_audio(p))
        segp = session.path("render", "segments.json")
        replays, recording_start = [], {}
        if os.path.exists(segp):  # rendered as shot windows: each window is its own clip on the camera's timeline
            segs = json.load(open(segp))
            for tr in tracks:
                new = []
                for st, mid in tr.media:
                    if mid in segs:
                        new += [(st + sg["a"], sg["id"]) for sg in segs[mid] if sg["id"] in media and not sg.get("style")]
                        recording_start.update({sg["id"]: st for sg in segs[mid]})
                        replays += [{"camera": tr.index, "t_in": st + sg["a"], "t_out": st + sg["b"], "style": sg["style"],
                                     "video": media[sg["id"]][0], "meta": sg.get("meta") or {}}
                                    for sg in segs[mid] if sg["id"] in media and sg.get("style")]
                    else:
                        new.append((st, mid))
                tr.media = sorted(new)
        log(f"edit: {len(events)} events, {len(tracks)} cameras, {len(media)} clips")
        cfg = self.match_render(cfg, media)
        ai_rerank = None
        if cfg["director"]["ai"]["enabled"]:
            from . import ai_director
            ai_rerank = lambda shots: ai_director.rerank(shots, cfg, session.path("work"))
        specials = [r for r in replays if r["style"] in ("eyes_slow", "rocket")]

        def rerank(shots):
            shots += self.special_shots(shots, specials, tracks, media, events, cfg)
            self.boost_specials(shots, specials, cfg)
            if ai_rerank:
                ai_rerank(shots)
        shots = Director(cfg, recording_start).plan(events, tracks, media, rerank)
        if not shots:
            raise SystemExit("no shots: no camera was on a scoring player (try director.require_camera_on_actor=false)")
        log(f"{len(shots)} shots, {sum(s.duration for s in shots):.0f} s of match")
        slows = [r for r in replays if r["style"] == "eyes_slow"]
        rockets = [r for r in replays if r["style"] == "rocket"]
        replays = [r for r in replays if r["style"] not in ("eyes_slow", "rocket")]
        replay_after = self.pick_replays(shots, replays, cfg)
        # tag every kill and multi-kill; the local AI checks each multi-kill can be seen before it is slowed down
        moment_tags = highlights.confirm(highlights.tag(events, cfg), shots, cfg, session.path("work", "tags"), log=log)
        json.dump(moment_tags, open(session.path("tags.json"), "w"), indent=1, ensure_ascii=False)
        slow_in = self.pick_slowmo(shots, slows, moment_tags)
        rocket_after = self.pick_rocketcam(shots, rockets, cfg)

        track = music.pick(cfg, cfg["director"]["seed"])
        ed = Editor(cfg, self.host, session.path("work"))
        target = session.meta.get("target", {})
        title = f"{target.get('name', session.id)}"
        parts, tags = [], []
        if E["intro_card"]:
            sub = " · ".join(str(x) for x in (target.get("mode"), target.get("map"), session.meta.get("created", "")[:10]) if x)
            parts.append(ed.card("intro", f"{title}\n{sub}\nDIRECTOR'S CUT", E["intro_seconds"]))
        shot_part = []
        for n, s in enumerate(shots):
            tag = exports.shot_tag(n, s, session, cfg["game"])
            meta = exports.mp4_metadata(tag) if cfg["export"]["mp4_metadata"] else None
            shot_part.append(len(parts))
            sl, rk = slow_in.get(n), rocket_after.get(n)
            # the shot as pieces at normal speed, with the multi-kill slowed down inside it; a rocket cam goes
            # right after the kill it shows, so the kill is seen first person and then again behind the rocket
            pieces = [("shot", s.t_in, s.t_out)]
            if sl:
                pieces = [("shot", s.t_in, sl["t_in"]), ("slow", sl["t_in"], sl["t_out"]), ("shot", sl["t_out"], s.t_out)]
            if rk:
                k = rk["meta"]["kill"]
                cut = min(s.t_out, k + float((cfg["director"].get("rocketcam") or {}).get("after_kill_seconds", 1.0)))
                i = next((i for i, (kind, a, b) in enumerate(pieces) if a <= k <= b + 0.01), len(pieces) - 1)
                kind, a, b = pieces[i]
                if kind == "shot" and b - cut > 0.5:
                    pieces[i:i + 1] = [("shot", a, cut), ("rocket", k, k), ("shot", cut, b)]
                else:
                    pieces.insert(i + 1, ("rocket", k, k))
            pieces = [p for p in pieces if p[0] == "rocket" or p[2] - p[1] > 0.5]
            d, letters, first = 0.0, "abcdefgh", True
            for j, (kind, a, b) in enumerate(pieces):
                name = f"shot{n:02d}" if len(pieces) == 1 else f"shot{n:02d}{letters[j]}"
                if kind == "shot":
                    path, dd = ed.shot(n, replace(s, t_in=a, t_out=b), meta if first else None, name=name)
                    d += dd
                elif kind == "slow":
                    tg = sl["tag"]
                    path, dd = ed.replay(n, sl, s, label="SLOW MOTION", text=f"{s.following}: {tg['type'].replace('_', ' ').upper()}",
                                         name=name, fade=False)
                    d += dd
                else:
                    m = rk["meta"]
                    path, dd = ed.replay(n, rk, s, label="ROCKET CAM", text=f"{m.get('actor')} > {m.get('target')}", skip=0.1, name=name)
                    log(f"  rocket{n:02d} {m.get('actor')} > {m.get('target')}  rocket flew {m.get('flight')} s  {dd:4.1f}s, "
                        f"right after the kill at {m['kill'] - s.t_in:.1f} s")
                parts.append(path)
                first = False
            extra = f"  (slow motion {sl['t_in'] - s.t_in:.1f}-{sl['t_out'] - s.t_in:.1f} s: {sl['tag']['type']})" if sl else ""
            log(f"  shot{n:02d} cam{s.camera} {s.following:<20} {d:5.1f}s score {s.score:4.1f}{extra}")
            tag["output"] = {"file": os.path.basename(path), "duration": round(d, 2)}
            tags.append(tag)
            r = replay_after.get(n)
            if r:
                path, rd = ed.replay(n, r, s)
                parts.append(path)
                log(f"  replay{n:02d} {r['style']:<6} {s.peak.text() if s.peak else ''}  {rd:4.1f}s")
        board = exports.scoreboard(events)
        if E["outro_scoreboard"]:
            lines = ["FINAL STANDINGS", ""] + [f"{i + 1}.  {p['player']}   {p.get('kills', 0)} / {p.get('deaths', 0)}" for i, p in enumerate(board[:6])]
            if track and E["music_credit"]:
                lines += ["", f'Music: "{track["title"]}" by {track["artist"]}', f'{track["source"]} · {track["license"]}']
            parts.append(ed.card("outro", "\n".join(lines), E["outro_seconds"]))

        joined = session.path("work", "joined.mp4")
        starts = ed.join(parts, joined)
        for i, tag in enumerate(tags):
            tag["output"]["start"] = round(starts[shot_part[i]], 2)
        chap = session.path("work", "chapters.txt") if cfg["export"]["chapters"] else None
        if chap:
            exports.chapters(chap, title, tags)
        final = session.path("directors_cut.mp4")
        ed.finish(joined, final, track, chap)
        for step in ("upscale", "interpolate"):  # AI post-processing of the finished cut, on the local GPU
            o = E[step]
            if o["enabled"]:
                from . import ai_video
                if not ai_video.tool("realesrgan" if step == "upscale" else "rife"):
                    log(f"AI {step} skipped: tool not installed (python3 -m gamecine setup --ai)")
                    continue
                if step == "upscale" and o.get("keep_original"):
                    shutil.copy2(final, session.path("directors_cut_original.mp4"))
                t = time.time()
                log(f"AI {step} ({o['model']}): {duration(final):.0f} s of video, frame by frame on the GPU")
                tmp = session.path(f"directors_cut.{step}.mp4")
                args = {"scale": o["scale"]} if step == "upscale" else {"factor": o["factor"]}
                try:
                    getattr(ai_video, step)(final, tmp, session.path("work", step), ed.venc, model=o["model"], **args)
                except Exception as e:  # keep the plain cut rather than fail the whole run
                    log(f"AI {step} failed ({type(e).__name__}: {e}); keeping the cut without it")
                    continue
                os.replace(tmp, final)
                session.meta.setdefault("timings", {})[f"ai_{step}"] = round(time.time() - t, 1)
                log(f"AI {step} done in {time.time() - t:.0f} s")

        cut = {"session": session.id, "game": cfg["game"], "match": target, "created": session.meta.get("created"),
               "video": "directors_cut.mp4", "duration": round(duration(final), 2),
               "music": {k: track[k] for k in ("title", "artist", "license", "source")} if track else None,
               "players": [{**p, "handle": exports.handle(p["name"])} for p in self.adapter.players(session)],
               "scoreboard": board, "shots": tags, "tags": moment_tags, "config": cfg}
        json.dump(cut, open(session.path("cut.json"), "w"), indent=2, ensure_ascii=False)
        X = cfg["export"]
        if X["events_jsonl"]:
            exports.events_jsonl(session.path("events.jsonl"), events, session, cfg["game"])
        if X["otio"]:
            exports.otio(session.path("directors_cut.otio"), tags, session, int(cfg["render"]["fps"]))
        if X["shot_sidecar_json"] or X["keep_shot_files"]:
            for tag in tags:
                if X["shot_sidecar_json"]:
                    json.dump(tag, open(session.path("cut", tag["id"] + ".json"), "w"), indent=2, ensure_ascii=False)
                if X["keep_shot_files"]:
                    shutil.copy2(session.path("work", tag["output"]["file"]), session.path("cut", tag["output"]["file"]))
        shutil.rmtree(session.path("work"), ignore_errors=True)
        from . import ui
        ui.write(session.dir)
        log(f"done: {final} ({cut['duration']:.0f} s)")
        return final
