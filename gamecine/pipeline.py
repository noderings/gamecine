"""The stages, in order. Each can run alone on an existing session.

  discover -> capture -> render -> direct -> edit -> export
"""
import copy
import json
import os
import shutil
import time

from . import adapters, exports, music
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
                                     "video": media[sg["id"]][0]} for sg in segs[mid] if sg["id"] in media and sg.get("style")]
                    else:
                        new.append((st, mid))
                tr.media = sorted(new)
        log(f"edit: {len(events)} events, {len(tracks)} cameras, {len(media)} clips")
        cfg = self.match_render(cfg, media)
        rerank = None
        if cfg["director"]["ai"]["enabled"]:
            from . import ai_director
            rerank = lambda shots: ai_director.rerank(shots, cfg, session.path("work"))
        shots = Director(cfg, recording_start).plan(events, tracks, media, rerank)
        if not shots:
            raise SystemExit("no shots: no camera was on a scoring player (try director.require_camera_on_actor=false)")
        log(f"{len(shots)} shots, {sum(s.duration for s in shots):.0f} s of match")
        replay_after = self.pick_replays(shots, replays, cfg)

        track = music.pick(cfg, cfg["director"]["seed"])
        ed = Editor(cfg, self.host, session.path("work"))
        target = session.meta.get("target", {})
        title = f"{target.get('name', session.id)}"
        parts, tags = [], []
        if E["intro_card"]:
            sub = " · ".join(str(x) for x in (target.get("mode"), target.get("map"), session.meta.get("created", "")[:10]) if x)
            parts.append(ed.card("intro", f"{title}\n{sub}\nDIRECTOR'S CUT", E["intro_seconds"]))
        for n, s in enumerate(shots):
            tag = exports.shot_tag(n, s, session, cfg["game"])
            path, d = ed.shot(n, s, exports.mp4_metadata(tag) if cfg["export"]["mp4_metadata"] else None)
            tag["output"] = {"file": os.path.basename(path), "duration": round(d, 2)}
            parts.append(path)
            tags.append(tag)
            log(f"  shot{n:02d} cam{s.camera} {s.following:<20} {d:5.1f}s score {s.score:4.1f}")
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
        offset = 1 if E["intro_card"] else 0
        for i, tag in enumerate(tags):
            tag["output"]["start"] = round(starts[i + offset], 2)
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
               "scoreboard": board, "shots": tags, "config": cfg}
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
