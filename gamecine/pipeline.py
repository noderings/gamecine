"""The stages, in order. Each can run alone on an existing session.

  discover -> capture -> render -> direct -> edit -> export
"""
import json
import os
import shutil
import time

from . import adapters, exports, music
from .director import Director
from .editor import Editor, duration, has_audio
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
        media = self.adapter.render(session)
        log(f"rendered {len(media)} recordings")

    def edit(self, session):
        cfg, E = self.cfg, self.cfg["edit"]
        events = self.adapter.events(session)
        tracks = self.adapter.cameras(session)
        media = {}
        for f in os.listdir(session.path("render")):
            if f.endswith(".mp4"):
                p = session.path("render", f)
                media[f[:-4]] = (p, duration(p), has_audio(p))
        log(f"edit: {len(events)} events, {len(tracks)} cameras, {len(media)} recordings")
        rerank = None
        if cfg["director"]["ai"]["enabled"]:
            from . import ai_director
            rerank = lambda shots: ai_director.rerank(shots, cfg, session.path("work"))
        shots = Director(cfg).plan(events, tracks, media, rerank)
        if not shots:
            raise SystemExit("no shots: no camera was on a scoring player (try director.require_camera_on_actor=false)")
        log(f"{len(shots)} shots, {sum(s.duration for s in shots):.0f} s of match")

        track = music.pick(cfg, cfg["director"]["slowmo"]["seed"])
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
            log(f"  shot{n:02d} cam{s.camera} {s.following:<20} {d:5.1f}s score {s.score:4.1f}" + ("  slow-mo" if s.slowmo else ""))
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
        for step in ("upscale", "interpolate"):  # optional AI post-processing of the finished cut
            o = E[step]
            if o["enabled"]:
                from . import ai_video
                log(f"AI {step} ({o['model']})")
                tmp = session.path(f"directors_cut.{step}.mp4")
                args = {"scale": o["scale"]} if step == "upscale" else {"factor": o["factor"]}
                getattr(ai_video, step)(final, tmp, session.path("work", step), ed.venc, model=o["model"], **args)
                os.replace(tmp, final)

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
