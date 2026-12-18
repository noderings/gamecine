"""Xonotic (DarkPlaces engine, GPL): watch public servers as spectators.

capture  N clients join as spectators (`replay-cam1..N`, they never play),
         record a demo each (cl_autodemo), print the kill feed with
         timestamps, and follow the player the live director picks: every
         second each client execs its director_camN.cfg, into which we write
         `spectate "<player>"`.
render   `-capturedemo` replays a demo and captures every frame at a fixed fps
         (smooth whatever the machine speed) with game sound, using the
         graphics preset.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

from ..base import Capabilities, CameraTrack, GameAdapter, Target
from ... import live
from . import camera_styles, feed, rocketcam

DOWNLOAD = "https://dl.xonotic.org/xonotic-0.8.6.zip"
HOME = os.path.expanduser("~/gamecine")
PRESETS = {
    "low": ["exec effects-normal.cfg"],
    "high": ["exec effects-high.cfg"],
    "ultra": ["exec effects-ultra.cfg"],
    "max": ["exec effects-ultimate.cfg",
            "r_shadow_bouncegrid 1", "r_shadow_bouncegrid_static 1",  # bounced light (global illumination)
            "r_shadow_shadowmapping_maxsize 2048", "r_shadow_shadowmapping_filterquality 3",
            "vid_samples 4", "r_fxaa 1", "r_viewfbo 2", "r_hdr_irisadaptation 1", "r_glsl_postprocess 1"],
}


def _valid_pk3(path):
    try:
        with zipfile.ZipFile(path) as z:
            return z.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False


class XonoticAdapter(GameAdapter):
    name = "xonotic"

    def __init__(self, cfg, host):
        super().__init__(cfg, host)
        self.game_dir = self._game_dir()
        self.userdir = os.path.expanduser(self.acfg["userdir"]) if self.acfg["userdir"] != "auto" else os.path.join(HOME, "xonotic-userdir")
        self.data = os.path.join(self.userdir, "data")
        os.makedirs(self.data, exist_ok=True)

    # ------------------------------------------------------------ host

    def _game_dir(self):
        if self.acfg["game_dir"] != "auto":
            return os.path.expanduser(self.acfg["game_dir"])
        for d in (os.environ.get("GAMECINE_XONOTIC_DIR", ""), os.path.join(HOME, "games", "Xonotic"),
                  "/Applications/Xonotic", os.path.join(os.path.dirname(__file__), *[".."] * 4, "xonotic", "game", "Xonotic")):
            if d and os.path.isdir(d):
                return os.path.normpath(d)
        return os.path.join(HOME, "games", "Xonotic")

    @property
    def binary(self):
        if self.host.os == "macos":
            return os.path.join(self.game_dir, "Xonotic.app", "Contents", "MacOS", "xonotic-osx-sdl")
        if self.host.os == "windows":
            return os.path.join(self.game_dir, "xonotic.exe")
        return os.path.join(self.game_dir, "xonotic-linux64-sdl")

    def capabilities(self):
        return Capabilities(offline_render=True, multi_camera=True, max_cameras=4,
                            game_sound=True, public_spectating=True, needs=["opengl"])

    def doctor(self):
        p = []
        if not os.path.exists(self.binary):
            p.append(f"Xonotic not found in {self.game_dir}: run `gamecine setup` (downloads 1.2 GB) or set adapters.xonotic.game_dir")
        if self.host.os == "linux" and not self.host.has_display and not shutil.which("xvfb-run"):
            p.append("no display and no xvfb-run: install xvfb (apt install xvfb)")
        if self.host.os == "macos" and self.host.arch == "arm64" and subprocess.run(["/usr/bin/pgrep", "-q", "oahd"]).returncode != 0:
            p.append("Xonotic 0.8.6 is an Intel app: softwareupdate --install-rosetta --agree-to-license")
        return p

    def setup(self):
        if os.path.exists(self.binary):
            return
        root = os.path.dirname(self.game_dir)
        os.makedirs(root, exist_ok=True)
        zpath = os.path.join(root, "xonotic-0.8.6.zip")
        print(f"downloading {DOWNLOAD} (1.2 GB) ...", flush=True)
        urllib.request.urlretrieve(DOWNLOAD, zpath)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(root)
        os.remove(zpath)
        for f in glob.glob(os.path.join(self.game_dir, "xonotic-*")) + glob.glob(os.path.join(self.game_dir, "Xonotic.app", "Contents", "MacOS", "*")):
            os.chmod(f, 0o755)
        if self.host.os == "macos":
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", os.path.join(self.game_dir, "Xonotic.app")])

    def _start(self, args, logfile, w, h, sound=True, instance="main", userdir=None):
        # each running instance needs its own session id, or DarkPlaces refuses the shared userdir lock
        cmd = [self.binary, "-userdir", userdir or self.userdir, "-sessionid", "." + re.sub(r"[^A-Za-z0-9_-]", "", instance)] + args
        env = os.environ.copy()
        if self.host.os == "linux":
            if self.host.software_render:
                env["LIBGL_ALWAYS_SOFTWARE"] = "1"
            if not self.host.has_display:
                cmd = ["xvfb-run", "-a", "-s", f"-screen 0 {w}x{h}x24"] + cmd
            env.setdefault("SDL_AUDIODRIVER", "dummy" if not self.host.has_display else env.get("SDL_AUDIODRIVER", ""))
        if not sound:
            cmd.append("-nosound")
        return subprocess.Popen(cmd, cwd=self.game_dir, stdout=open(logfile, "w"), stderr=subprocess.STDOUT, env=env)

    # ------------------------------------------------------------ discover

    def discover(self):
        want = self.cfg["capture"]["target"]
        if want != "auto":
            return [Target(want, {})]
        data = json.load(urllib.request.urlopen(self.acfg["server_list_url"], timeout=20))
        servers = data["server"].values() if isinstance(data["server"], dict) else data["server"]
        ok = [s for s in servers if s["mode"] not in self.acfg["excluded_modes"] and s["numplayers"] - s["numbots"] > 0]
        ok.sort(key=lambda s: -(s["numplayers"] - s["numbots"]))
        return [Target(s["address"], {"name": s["realname"], "mode": s["mode"], "map": s["map"], "humans": s["numplayers"] - s["numbots"],
                                      "country": s.get("geo")}) for s in ok]

    # ------------------------------------------------------------ capture

    def _camera_cfg(self, i, role, session):
        a = self.acfg
        return f'''// gamecine camera {i} ({role}): spectator, never plays.
// It only records the match (demo + timestamped kill feed); r_render 0 skips drawing,
// the replay is rendered later with full graphics.
name "{a["name_prefix"]}{i}"
cl_allow_uid2name 0
cl_allow_uidtracking 0
cl_curl_enabled 1
vid_fullscreen 0
vid_width {a["capture_width"]}
vid_height {a["capture_height"]}
cl_maxfps 20
r_render 0
volume 0
cl_autodemo 1
cl_autodemo_nameformat "{session.id}_cam{i}_%H%M%S"
timestamps 1
timeformat "[%H:%M:%S] "
alias dirloop "exec director_cam{i}.cfg; defer 1 dirloop"
alias capstart "spectate; echo CAPTURE_STARTED"
alias capstop "stop; echo CAPTURE_STOPPED; disconnect; defer 2 quit"
'''

    def capture(self, target, session):
        c, a = self.cfg["capture"], self.acfg
        n = max(1, min(self.capabilities().max_cameras, int(c["cameras"])))
        roles = c["roles"][:n]
        logs, procs = [], []
        for i in range(1, n + 1):
            # each camera gets its own game folder: on a map change all cameras download the new map,
            # and downloads into one shared cache resume each other's partial files and corrupt them
            cdata = self._camera_data(i)
            open(os.path.join(cdata, f"cam{i}.cfg"), "w").write(self._camera_cfg(i, roles[i - 1], session))
            open(os.path.join(cdata, f"director_cam{i}.cfg"), "w").write("")
            lf = session.path("raw", f"cam{i}.log")
            logs.append(lf)
            procs.append(self._start(["+exec", f"cam{i}.cfg", "+dirloop"],
                                     lf, a["capture_width"], a["capture_height"], sound=False, instance=f"cam{i}",
                                     userdir=os.path.dirname(cdata)))
            time.sleep(3)  # separate virtual displays and connects
        session.meta["cameras"] = [{"index": i + 1, "role": r, "name": f"{a['name_prefix']}{i + 1}", "log": f"raw/cam{i + 1}.log"} for i, r in enumerate(roles)]
        session.save()
        try:
            self._direct(session, procs, logs, roles, target.address)
        finally:
            self._collect(n)

    def _camera_data(self, i):
        cdata = os.path.join(self.userdir, "cams", f"cam{i}", "data")
        cache = os.path.join(cdata, "dlcache")
        os.makedirs(cache, exist_ok=True)
        main_cache = os.path.join(self.data, "dlcache")
        for f in glob.glob(os.path.join(main_cache, "*.pk3")):  # seed with known-good packages
            dst = os.path.join(cache, os.path.basename(f))
            if not os.path.exists(dst) and _valid_pk3(f):
                try:
                    os.link(f, dst)
                except OSError:
                    shutil.copy2(f, dst)
        return cdata

    def _collect(self, n):
        """Move each camera's replays to the main folder and keep one intact copy of every downloaded package."""
        main_cache = os.path.join(self.data, "dlcache")
        os.makedirs(main_cache, exist_ok=True)
        for i in range(1, n + 1):
            cdata = os.path.join(self.userdir, "cams", f"cam{i}", "data")
            for f in glob.glob(os.path.join(cdata, "*.dem")):
                shutil.move(f, os.path.join(self.data, os.path.basename(f)))
            for f in glob.glob(os.path.join(cdata, "dlcache", "*.pk3")):
                dst = os.path.join(main_cache, os.path.basename(f))
                if (not os.path.exists(dst) or not _valid_pk3(dst)) and _valid_pk3(f):
                    shutil.copy2(f, dst)

    def _direct(self, session, procs, logs, roles, address):
        """Drive the cameras through their command files (each client execs its file every second).
        Timing is done here, not with the game's `defer`, which stretches when the machine is busy."""
        c, a = self.cfg["capture"], self.acfg
        n = len(procs)
        director = live.LiveDirector(roles, c["hold_seconds"])
        rec_at = [None] * n          # when each camera started recording (seen in its log)
        live_cam = [False] * n       # capstart sent
        stopped = [False] * n
        pending = {}                 # camera -> (command text, clear at)
        pos = [0] * n
        feed_cam = None              # the camera whose log feeds the director
        t0 = time.time()
        connect_at = [None] * n      # last connect attempt; servers limit connects per address, so one camera at a time
        end_at = None                # the capture ends `seconds` after the first camera starts watching
        last_map = 0.0               # when the last map change was seen

        def send(i, text):
            open(os.path.join(self.userdir, "cams", f"cam{i + 1}", "data", f"director_cam{i + 1}.cfg"), "w").write(text)
            pending[i] = time.time() + 1.6

        while any(p.poll() is None for p in procs):
            now = time.time()
            for i in range(n):
                if rec_at[i] or stopped[i]:
                    continue
                earlier_ready = all(rec_at[j] or stopped[j] for j in range(i))
                if connect_at[i] is None and earlier_ready and now - t0 > 8 and i not in pending:
                    send(i, f"connect {address}\n")
                    connect_at[i] = now
                elif connect_at[i] and now - connect_at[i] > 45:  # no answer: try again
                    send(i, f"disconnect; connect {address}\n")
                    connect_at[i] = now
                    print(f"  cam{i + 1}: retrying connect", flush=True)
                break  # only the first camera not yet in the match gets to connect
            for i, lf in enumerate(logs):
                text = open(lf, encoding="utf-8", errors="replace").read()
                chunk, pos[i] = text[pos[i]:], len(text)
                if "Auto-recording to" in chunk and not stopped[i]:
                    if rec_at[i] and live_cam[i]:
                        # a new recording while watching = the server changed map: every spectator is back in
                        # free observer mode and the scores start again
                        if now - last_map > 5:
                            director.new_map()
                            last_map = now
                            print(f"  map change: cameras pick their players again", flush=True)
                        director.reset(i)
                    rec_at[i] = rec_at[i] or now
                if any(x in chunk for x in ("Connection timed out", "Quake Error", "Host_Error", "Server disconnected")) and rec_at[i] and not stopped[i]:
                    print(f"  cam{i + 1}: lost the server, reconnecting", flush=True)
                    rec_at[i], live_cam[i], connect_at[i] = None, False, None
                    director.reset(i)
                director.unwatchable[i] |= {m.strip() for m in re.findall(r"Can't spectate (.+)", feed.ANSI.sub("", chunk))}
                if rec_at[i] and not live_cam[i] and not stopped[i] and now - rec_at[i] >= (a["join_delay_seconds"] if end_at is None else 8):
                    send(i, "capstart\n")
                    live_cam[i] = True
                    print(f"  cam{i + 1} {roles[i]}: watching", flush=True)
                    if end_at is None:
                        end_at = now + int(c["seconds"])
                    if feed_cam is None or not live_cam[feed_cam]:
                        feed_cam = i
                if end_at and now >= end_at and not stopped[i]:
                    if live_cam[i] or rec_at[i]:
                        send(i, "capstop\n")
                    else:
                        send(i, "quit\n")
                    stopped[i] = True
                if i == feed_cam:
                    director.feed(feed.parse(chunk.splitlines()))
            if feed_cam is not None:
                for i, player in director.step():
                    if not live_cam[i] or stopped[i] or i in pending:
                        director.current[i], director.since[i] = None, 0.0  # retry next tick
                        continue
                    safe = re.sub(r'["\\;]', "", player)
                    send(i, f'spectate "{safe}"\necho DIRECTOR_ following {safe}\n')
                    print(f"  cam{i + 1} {roles[i]:<7} -> {player}", flush=True)
            for i, t in list(pending.items()):
                if now > t:
                    open(os.path.join(self.userdir, "cams", f"cam{i + 1}", "data", f"director_cam{i + 1}.cfg"), "w").write("")
                    del pending[i]
            if now - t0 > int(c["seconds"]) + a["join_delay_seconds"] + 300:
                print("  capture overran; stopping cameras", flush=True)
                break
            time.sleep(0.5)
        for p in procs:
            if p.poll() is None:
                p.terminate()

    # ------------------------------------------------------------ results

    def _log(self, session, cam):
        return session.path(cam["log"])

    def events(self, session):
        best = []
        for cam in session.meta["cameras"]:  # every camera sees the same feed; use the most complete log
            evs = feed.parse(open(self._log(session, cam), encoding="utf-8", errors="replace").read().splitlines())
            if len(evs) > len(best):
                best = evs
        return self._refine_times(session, best)

    def _refine_times(self, session, events):
        """The kill feed has whole seconds; the sync pass saw each kill message on a demo's own clock to a
        fraction of a second. Use that (median over the demos that saw it) when it is within 1.5 s."""
        path = session.path("render", "sync.json")
        if not os.path.exists(path):
            return events
        sync, off = json.load(open(path)), self._offsets(session)
        starts = {}
        for cam in session.meta["cameras"]:
            for line in open(self._log(session, cam), encoding="utf-8", errors="replace"):
                line = feed.ANSI.sub("", line).rstrip()
                t = feed.clock(line)
                m = re.match(r"Auto-recording to (.+)\.dem\.", feed.TS.sub("", line)) if t is not None else None
                if m and m.group(1) in sync:
                    starts[m.group(1)] = t + off.get(m.group(1), 0.0)
        seen = {}
        for demo, v in sync.items():
            if demo in starts:
                for rel, text in v["kills"]:
                    seen.setdefault(text, []).append(starts[demo] + rel)
        for e in events:
            ts = sorted(x for x in seen.get(e.raw.get("line"), []) if abs(x - e.t) <= 1.5)
            if ts:
                e.t = ts[len(ts) // 2]
        return events

    def cameras(self, session):
        tracks, off = [], self._offsets(session)
        for cam in session.meta["cameras"]:
            tr = CameraTrack(cam["index"], cam["role"])
            failed = []
            for line in open(self._log(session, cam), encoding="utf-8", errors="replace"):
                line = feed.ANSI.sub("", line).rstrip()
                t = feed.clock(line)
                if t is None:
                    continue
                s = feed.TS.sub("", line)
                m = re.match(r"Auto-recording to (.+)\.dem\.", s)
                if m:
                    tr.media.append((t, m.group(1)))
                    tr.follows.append((t, None))  # new map: the game put the camera back in free observer mode
                m = re.match(r"DIRECTOR_\S* following (.+?)\s*$", s)
                if m:
                    tr.follows.append((t, m.group(1)))
                m = re.match(r"Can't spectate (.+?)\s*$", s)
                if m:
                    failed.append((t, m.group(1)))
            tr.follows = [(t, p) for t, p in tr.follows if p is None or not any(p == fp and 0 <= ft - t <= 3 for ft, fp in failed)]
            tr.media = [(t + off.get(m, 0.0), m) for t, m in tr.media]  # when the demo's clock really starts
            tracks.append(tr)
        return tracks

    def players(self, session):
        seen = {}
        for e in self.events(session):
            for p in (e.actor, e.target):
                if p:
                    seen.setdefault(p, {"name": p})
        return list(seen.values())

    # ------------------------------------------------------------ render

    def _render_cfg(self):
        r, au = self.cfg["render"], self.cfg["audio"]
        fps = int(r["fps"])
        lines = ["vid_fullscreen 0", f"vid_width {r['width']}", f"vid_height {r['height']}", f"cl_capturevideo_fps {fps}",
                 "cl_capturevideo_ogg 1", "cl_capturevideo_ogg_theora_quality 63", "cl_capturevideo_ogg_vorbis_quality 6",
                 "cl_autodemo 0", "cl_allow_uid2name 0", "showfps 0", "bgmvolume 0",
                 f"volume {1 if au['game_sound'] else 0}", "snd_speed 48000", "snd_channels 2",
                 "timestamps 0",  # console stamps would show on screen with the render machine's clock
                 "cl_deathscoreboard 0",  # the game shows the full scoreboard while the followed player is dead
                 # spectator-only HUD: "Spectating X, press MOUSE2 to observe" and the followed player's pressed keys
                 "hud_panel_infomessages 0", "hud_panel_pressedkeys 0"]
        lines += PRESETS[self.host.graphics(r["graphics"])]
        lines += [f"r_motionblur {r['motion_blur']}"]
        lines += ["chase_active 1", f"chase_back {r['chase_distance']}", f"chase_up {r['chase_height']}"] if r["camera"] == "chase" else ["chase_active 0"]
        if r["hide_hud"]:
            lines += ["viewsize 120", "crosshair 0"]
        return "// gamecine render settings\n" + "\n".join(lines) + "\n", fps

    def media_spans(self, session):
        """Each recording's (start, length) on the capture clock, from the camera logs alone (before any render):
        a recording runs until the camera's next recording, its CAPTURE_STOPPED or the last line of its log."""
        spans, off = {}, self._offsets(session)
        for cam in session.meta["cameras"]:
            starts, last, stop, ends = [], None, None, []
            for line in open(self._log(session, cam), encoding="utf-8", errors="replace"):
                line = feed.ANSI.sub("", line).rstrip()
                t = feed.clock(line)
                if t is None:
                    continue
                last = t
                s = feed.TS.sub("", line)
                m = re.match(r"Auto-recording to (.+)\.dem\.", s)
                if m:
                    starts.append((t, m.group(1)))
                if s.startswith("CAPTURE_STOPPED"):
                    stop = t
                if "cl_hook_gameintermission" in s:  # the match is over: from here the screen shows the final scoreboard
                    ends.append(t)
            for k, (t, demo) in enumerate(starts):
                end = starts[k + 1][0] if k + 1 < len(starts) else (stop or last or t)
                over = [e for e in ends if t < e < end]
                # until the match ends; else the demo stops a few seconds before the log shows
                length = (over[0] - t - 1.0) if over else (end - t - 6.0)
                if os.path.exists(os.path.join(self.data, demo + ".dem")):
                    o = off.get(demo, 0.0)
                    spans[demo] = (t + o, max(0.0, float(length) - o))
        return spans

    def render(self, session, windows=None):
        """Render the recordings. windows=None: every recording in full (Theora, slow).
        windows={demo: [(a, b), ...]} (seconds from the recording's start): only those windows, each
        captured as raw video and encoded with the host's encoder while the game goes on. The demo is
        fast-forwarded between windows with drawing off. Writes render/<demo>__wN.mp4 and render/segments.json."""
        text, fps = self._render_cfg()
        open(os.path.join(self.data, "gamecine_render.cfg"), "w").write(text)
        r = self.cfg["render"]
        parallel = r["parallel"] if r["parallel"] != "auto" else (3 if self.host.software_render else 1)
        if windows is not None:
            return self._render_windows(session, windows, fps, parallel)
        jobs = []
        for tr in self.cameras(session):
            for _, demo in tr.media:
                if demo not in jobs and os.path.exists(os.path.join(self.data, demo + ".dem")) and not os.path.exists(session.path("render", demo + ".mp4")):
                    jobs.append(demo)
        vdir = os.path.join(self.data, "video")
        running = []
        while jobs or running:
            while jobs and len(running) < parallel:
                demo = jobs.pop(0)
                for old in glob.glob(os.path.join(vdir, demo + "_*.ogv")):
                    os.remove(old)
                print(f"  render {demo}: {self.host.graphics(r['graphics'])} {r['width']}x{r['height']} @ {fps} fps", flush=True)
                # sys_usenoclockbutbenchmark: run on a simulated clock, as fast as the machine can draw.
                # Without it -capturedemo is paced to wall-clock time: a fast GPU renders no faster than real time.
                running.append((demo, time.time(), self._start(["+set", "sys_usenoclockbutbenchmark", "1", "+exec", "gamecine_render.cfg", "+set", "cl_capturevideo_nameformat", demo + "_",
                                                               "-capturedemo", demo], session.path("render", demo + ".log"),
                                                              r["width"], r["height"], sound=self.cfg["audio"]["game_sound"], instance=f"r{len(running)}{demo[-12:]}")))
            time.sleep(2)
            for item in list(running):
                if item[2].poll() is not None:
                    running.remove(item)
                    self._write_seconds(session, item[0], time.time() - item[1])
                    self._finish_render(session, item[0], vdir)
        out = {}
        for f in glob.glob(session.path("render", "*.mp4")):
            out[os.path.splitext(os.path.basename(f))[0]] = f
        return out

    def _seek_script(self, wins, prefix):
        """Console script: wait for the demo to load, then for each window fast-forward to 3 s before it
        (slowmo 40, nothing drawn, no sound), play the last 3 s normally so effects settle, capture the
        window, and quit after the last one. Timing uses the demo clock (`time` in rpn)."""
        L = ["// gamecine: render only these windows of the demo",
             "set gc_loaded 0", "set gc_s 0",
             'alias gc_w "set gc_loaded 0; cl_cmd rpn /gc_loaded 1 def; gc_w2"', 'alias gc_w2 "gc_w_$gc_loaded"',
             'alias gc_w_0 "defer 0.02 gc_w"', 'alias gc_w_1 "cl_cmd rpn /gc_t0 time def; echo GC_LOADED; gc_start_1"',
             'alias gc_fast "set gc_s 2; cl_cmd rpn /gc_s time gc_pre ge def; gc_fast2"', 'alias gc_fast2 "gc_fast_$gc_s"',
             'alias gc_fast_0 "defer 0 gc_fast"', 'alias gc_fast_1 "slowmo 1; r_render 1; snd_startnonloopingsounds 1; gc_slow"',
             'alias gc_slow "set gc_s 2; cl_cmd rpn /gc_s time gc_a ge def; gc_slow2"', 'alias gc_slow2 "gc_slow_$gc_s"',
             'alias gc_slow_0 "defer 0 gc_slow"',
             'alias gc_slow_1 "gc_style; cl_capturevideo_nameformat $gc_name; cl_capturevideo 1; echo GC_REC $gc_k; gc_rec"',
             'alias gc_rec "set gc_s 2; cl_cmd rpn /gc_s time gc_b ge def; gc_rec2"', 'alias gc_rec2 "gc_rec_$gc_s"',
             'alias gc_rec_0 "defer 0 gc_rec"', 'alias gc_rec_1 "cl_capturevideo 0; gc_unstyle; echo GC_DONE $gc_k; gc_next"',
             'alias gc_end "echo GC_ALL_DONE; defer 1 quit"',
             # gc_s stays 2 when the demo clock cannot be read: the demo has ended
             'alias gc_fast_2 "echo GC_DEMO_ENDED; gc_end"', 'alias gc_slow_2 "echo GC_DEMO_ENDED; gc_end"',
             'alias gc_rec_2 "cl_capturevideo 0; echo GC_DEMO_ENDED; gc_end"']
        reset = {**camera_styles.RESET, "viewsize": 120 if self.cfg["render"]["hide_hud"] else 100}
        L.append('alias gc_unstyle "' + "; ".join(f"{k} {v}" for k, v in reset.items()) + '"')
        kfdir = os.path.join(self.data, "gc_kf")
        os.makedirs(kfdir, exist_ok=True)
        for k, w in enumerate(wins, 1):
            a, b = w[0], w[1]
            extra = w[3] if len(w) > 3 else None
            if extra and extra.get("keyframes"):
                # a camera we steer: one console file per rendered frame, run when the demo clock reaches it
                kfs = extra["keyframes"]
                files = re.sub(r"[^A-Za-z0-9_]", "", prefix) + f"{k}"   # unique across parallel renders
                tag = f"k{k}"   # console alias names are limited to 32 characters
                for i, (t, pos, ang) in enumerate(kfs):
                    open(os.path.join(kfdir, f"{files}_{i}.cfg"), "w").write(rocketcam.keyframe_cfg(pos, ang))
                    nxt = f"gc_{tag}_{i + 1}" if i + 1 < len(kfs) else ""
                    L += [f'alias gc_{tag}_{i} "set gc_ks 2; cl_cmd rpn /gc_ks time gc_t0 {t:.4f} add ge def; gc_{tag}_{i}b"',
                          f'alias gc_{tag}_{i}b "gc_{tag}_{i}_$gc_ks"', f'alias gc_{tag}_{i}_0 "defer 0 gc_{tag}_{i}"',
                          f'alias gc_{tag}_{i}_1 "exec gc_kf/{files}_{i}.cfg; {nxt}"', f'alias gc_{tag}_{i}_2 ""']
                style = (f"slowmo {extra['slowmo']:.3f}; viewsize 120; crosshair 0; camera_enable 1; camera_free 1; "
                         f"camera_look_player 0; camera_mouse_threshold 100000; camera_speed_attenuation 1; exec gc_kf/{files}_0.cfg; gc_{tag}_0")
            else:
                style = camera_styles.commands(w[2] if len(w) > 2 else None)
            L.append(f'alias gc_style_{k} "{style}"' if style else f'alias gc_style_{k} ""')
            nxt = f"gc_start_{k + 1}" if k < len(wins) else "gc_end"
            L.append(f'alias gc_start_{k} "set gc_k {k}; alias gc_style gc_style_{k}; cl_cmd rpn /gc_pre gc_t0 {max(0.0, a - 3):.2f} add def; '
                     f'cl_cmd rpn /gc_a gc_t0 {a:.2f} add def; cl_cmd rpn /gc_b gc_t0 {b:.2f} add def; '
                     f'set gc_name {prefix}{k}_; alias gc_next {nxt}; slowmo 40; r_render 0; snd_startnonloopingsounds 0; gc_fast"')
        return "\n".join(L) + "\n"

    def _render_windows(self, session, windows, fps, parallel):
        import threading
        r = self.cfg["render"]
        vdir = os.path.join(self.data, "video")
        os.makedirs(vdir, exist_ok=True)
        segs_path = session.path("render", "segments.json")
        segments = json.load(open(segs_path)) if os.path.exists(segs_path) else {}
        q = self.host.video_encoder(self.cfg["edit"]["encoder"], "high")
        encoders = []

        def encode(raw, out):
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", raw] + q +
                           ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", out], check=True)
            os.remove(raw)

        jobs = []
        for demo, wins in windows.items():
            wins = sorted(wins, key=lambda w: (w[0], w[1]))
            done = {s["id"] for s in segments.get(demo, []) if os.path.exists(session.path("render", s["id"] + ".mp4"))}
            if not wins or len(done) >= len(wins):
                continue
            # a demo only plays forwards: windows that overlap (a replay of seconds a live window already
            # showed) go to another pass, i.e. another playthrough of the same demo
            passes = []
            for w in wins:
                for ps in passes:
                    if w[0] >= ps[-1][1]:
                        ps.append(w)
                        break
                else:
                    passes.append([w])
            segments[demo] = []
            for n, ps in enumerate(passes):
                prefix = demo + ("__w" if n == 0 else f"__p{n}w")
                segs = [{"id": f"{prefix}{k}", "a": round(w[0], 2), "b": round(w[1], 2),
                         **({"style": w[2]} if len(w) > 2 and w[2] else {}),
                         **({"meta": {x: y for x, y in w[3].items() if x != "keyframes"}} if len(w) > 3 and w[3] else {})}
                        for k, w in enumerate(ps, 1)]
                segments[demo] += segs
                jobs.append((demo, n, ps, prefix, segs))
        running = []
        while jobs or running:
            while jobs and len(running) < parallel:
                demo, n, wins, prefix, segs, *retried = jobs.pop(0)
                for old in glob.glob(os.path.join(vdir, prefix + "*")):
                    os.remove(old)
                script = f"gc_seek_{re.sub(r'[^A-Za-z0-9_]', '', demo[-40:])}_{n}.cfg"
                open(os.path.join(self.data, script), "w").write(self._seek_script(wins, prefix))
                secs = sum(w[1] - w[0] for w in wins)
                print(f"  render {demo}{f' pass {n + 1}' if n else ''}: {len(wins)} windows, {secs:.0f} s, {self.host.graphics(r['graphics'])} "
                      f"{r['width']}x{r['height']} @ {fps} fps", flush=True)
                lf = session.path("render", demo + (f".p{n}" if n else "") + ".log")
                p = self._start(["+set", "sys_usenoclockbutbenchmark", "1", "+exec", "gamecine_render.cfg",
                                 "+set", "cl_capturevideo_ogg", "0", "+exec", script, "+playdemo", demo, "+gc_w"],
                                lf, r["width"], r["height"], sound=self.cfg["audio"]["game_sound"], instance=f"w{len(running)}{n}{demo[-12:]}")
                running.append({"demo": demo, "n": n, "retried": bool(retried), "wins": wins, "segs": segs, "prefix": prefix, "p": p, "t0": time.time(), "log": lf, "pos": 0, "seen": time.time()})
            time.sleep(1)
            for job in list(running):
                text = open(job["log"], encoding="utf-8", errors="replace").read()
                marks = text.count("GC_") + text.count("Finishing capture")
                if marks != job["pos"]:
                    job["pos"], job["seen"] = marks, time.time()
                finished = job["p"].poll() is not None
                # no window started or finished for 5 minutes: stuck (a long window at 4K takes about 2)
                if not finished and time.time() - job["seen"] > 300:
                    print(f"  render {job['demo']}: no progress for 5 minutes, stopping", flush=True)
                    job["p"].terminate()
                    job["p"].wait()
                    finished = True
                # encode every window whose capture is closed (the game prints "Finishing capture" for it)
                for m in re.finditer(r"Finishing capture of video/(\S+?)\.avi", text):
                    name = m.group(1)
                    raw = os.path.join(vdir, name + ".avi")
                    seg = re.sub(r"_\d+$", "", name)
                    out = session.path("render", seg + ".mp4")
                    if os.path.exists(raw) and not any(e[0] == raw for e in encoders):
                        th = threading.Thread(target=encode, args=(raw, out), daemon=True)
                        th.start()
                        encoders.append((raw, th))
                if finished:
                    running.remove(job)
                    for e in encoders:
                        e[1].join()
                    self._write_seconds(session, job["demo"], time.time() - job["t0"])
                    got = [s for s in job["segs"] if os.path.exists(session.path("render", s["id"] + ".mp4"))]
                    if not got and not job.get("retried") and "GC_LOADED" not in text:  # the game quit before the demo loaded
                        print(f"  render {job['demo']}: the game quit before loading the demo; trying once more", flush=True)
                        jobs.append((job["demo"], job["n"], job["wins"], job["prefix"], job["segs"], True))
                    print(f"  render {job['demo']}: {len(got)}/{len(job['wins'])} windows in {time.time() - job['t0']:.0f} s", flush=True)
                    if os.path.exists(os.path.join(self.data, job["demo"] + ".dem")):
                        shutil.copy2(os.path.join(self.data, job["demo"] + ".dem"), session.path("raw", job["demo"] + ".dem"))
            json.dump(segments, open(segs_path, "w"), indent=2)
        for e in encoders:
            e[1].join()
        json.dump(segments, open(segs_path, "w"), indent=2)
        return {s["id"]: session.path("render", s["id"] + ".mp4") for v in segments.values() for s in v
                if os.path.exists(session.path("render", s["id"] + ".mp4"))}

    def _write_seconds(self, session, demo, seconds):
        json.dump({"seconds": round(seconds, 1)}, open(session.path("render", demo + ".time.json"), "w"))

    def render_seconds(self, session):
        """Wall time of each recording's render: measured by render() (render/<demo>.time.json), or for
        older sessions from the first and last timestamp in its render log."""
        out = {}
        for f in glob.glob(session.path("render", "*.time.json")):
            out[os.path.basename(f)[:-len(".time.json")]] = json.load(open(f))["seconds"]
        if out:
            return out
        for lf in glob.glob(session.path("render", "*.log")):
            stamps = [feed.clock(feed.ANSI.sub("", l)) for l in open(lf, encoding="utf-8", errors="replace")]
            stamps = [t for t in stamps if t is not None]
            if len(stamps) > 1 and os.path.exists(lf[:-4] + ".mp4"):
                out[os.path.basename(lf)[:-4]] = (stamps[-1] - stamps[0]) % 86400
        return out

    def _finish_render(self, session, demo, vdir):
        vids = sorted(glob.glob(os.path.join(vdir, demo + "_*.ogv")))
        if not vids:
            print(f"  render {demo}: no video produced (see render/{demo}.log)", file=sys.stderr)
            return
        q = self.host.video_encoder(self.cfg["edit"]["encoder"], "high")
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", vids[-1]] + q +
                       ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", session.path("render", demo + ".mp4")], check=True)
        shutil.copy2(os.path.join(self.data, demo + ".dem"), session.path("raw", demo + ".dem"))

    # ------------------------------------------------------------ demo clock sync and entity scans

    @staticmethod
    def _timed_script(steps):
        """Console script: after the demo loads, run each step's commands when the demo clock reaches
        load time + its seconds (steps in order), then quit. Fast-forwards with drawing off before the first."""
        L = ["// gamecine: timed console steps on the demo clock", "set gc_loaded 0", "set gc_s 0",
             'alias gc_w "set gc_loaded 0; cl_cmd rpn /gc_loaded 1 def; gc_w2"', 'alias gc_w2 "gc_w_$gc_loaded"',
             'alias gc_w_0 "defer 0.02 gc_w"',
             'alias gc_w_1 "cl_cmd rpn /gc_t0 time def; echo GC_LOADED; cl_cmd rpn gc_t0; slowmo 40; r_render 0; gc_at1"',
             'alias gc_wait "set gc_s 2; cl_cmd rpn /gc_s time gc_T ge def; gc_wait2"', 'alias gc_wait2 "gc_wait_$gc_s"',
             'alias gc_wait_0 "defer 0 gc_wait"', 'alias gc_wait_1 "gc_then"', 'alias gc_wait_2 "echo GC_DEMO_ENDED; defer 0.5 quit"']
        for i, (t, cmd) in enumerate(steps, 1):
            L.append(f'alias gc_do{i} "{cmd}; gc_at{i + 1}"')
            L.append(f'alias gc_at{i} "cl_cmd rpn /gc_T gc_t0 {t:.3f} add def; alias gc_then gc_do{i}; gc_wait"')
        L.append(f'alias gc_at{len(steps) + 1} "echo GC_ALL_DONE; defer 0.5 quit"')
        return "\n".join(L) + "\n"

    def _run_script(self, session, demo, steps, name, timeout=1800):
        """Play `demo` with timed console steps (no sound, small window); returns the console log text."""
        script = f"gc_{name}_{re.sub(r'[^A-Za-z0-9_]', '', demo[-40:])}.cfg"
        open(os.path.join(self.data, script), "w").write(self._timed_script(steps))
        lf = session.path("render", f"{demo}.{name}.log")
        p = self._start(["+set", "sys_usenoclockbutbenchmark", "1", "+exec", "gamecine_render.cfg", "+vid_width", "640",
                         "+vid_height", "360", "+exec", script, "+playdemo", demo, "+gc_w"],
                        lf, 640, 360, sound=False, instance=f"{name}{demo[-12:]}")
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.terminate()
            p.wait()
        return open(lf, encoding="utf-8", errors="replace").read()

    def sync(self, session):
        """Line up each demo's own clock with the capture clock. A camera's log says when it started
        recording, but the demo's clock starts only once the map has downloaded and loaded, often 20 s
        later. Play each demo fast with drawing off, note the demo time of every kill message, match the
        messages to the kill feed, and keep the offset (and the exact kill times) in render/sync.json."""
        path = session.path("render", "sync.json")
        sync = json.load(open(path)) if os.path.exists(path) else {}
        spans = self.media_spans(session)
        events = [e for e in self.events(session) if e.raw.get("line")]
        todo = [(d, st, length) for d, (st, length) in spans.items() if d not in sync]

        def one(item):
            demo, st, length = item
            t, steps = 0.5, [(0.3, "slowmo 1")]  # faster game steps blur the kill times to whole seconds
            while t < length + 40:
                steps.append((round(t, 2), "cl_cmd rpn time"))
                t += 0.2
            text = self._run_script(session, demo, steps, "sync")
            t0, now, kills = None, None, []
            for line in text.split("\n"):
                line = feed.ANSI.sub("", line).rstrip()
                m = re.search(r"still on stack: ([-\d.e]+)", line)
                if m:
                    t0 = float(m.group(1)) if t0 is None else t0
                    now = float(m.group(1))
                    continue
                if now is None:
                    continue
                s = feed.SPREE_END.sub("", line).strip()
                if any(k.match(s) for k in feed.KILL) or feed.MULTI.match(s):
                    kills.append((round(now - t0, 2), s))
            offset, n_match = self._match_offset(kills, events, st)
            print(f"  sync {demo}: demo clock starts {offset if offset is not None else '?'} s after the log "
                  f"({n_match} of {len(kills)} kill messages matched)", flush=True)
            return demo, {"offset": offset, "matched": n_match, "kills": kills}

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as pool:
            for demo, res in pool.map(one, todo):
                sync[demo] = res
                json.dump(sync, open(path, "w"), indent=1, ensure_ascii=False)
        return sync

    @staticmethod
    def _match_offset(kills, events, st):
        """The offset most kill messages agree on (the feed has whole seconds, and the same message
        can repeat, so each message votes for every offset it could mean)."""
        cands = [[e.t - st - rel for e in events if e.raw["line"] == s and -5 <= e.t - st - rel <= 90] for rel, s in kills]
        best, support = None, []
        for c in {round(x, 1) for cs in cands for x in cs}:
            near = [min(cs, key=lambda x: abs(x - c)) for cs in cands if cs and min(abs(x - c) for x in cs) <= 1.0]
            if len(near) > len(support):
                best, support = c, near
        if not support:
            return None, 0
        support.sort()
        return round(support[len(support) // 2], 2), len(support)

    def _offsets(self, session):
        path = session.path("render", "sync.json")
        if not os.path.exists(path):
            return {}
        sync = json.load(open(path))
        known = sorted(v["offset"] for v in sync.values() if v.get("offset") is not None)
        fallback = known[len(known) // 2] if known else 0.0
        return {d: (v["offset"] if v.get("offset") is not None else fallback) for d, v in sync.items()}

    def scan_projectiles(self, session, demo, kills):
        """kills: demo seconds (from load) of kills. Returns rocketcam samples with times from load."""
        from . import rocketcam
        text = self._run_script(session, demo, rocketcam.scan_steps(kills), "scan")
        m = re.search(r"GC_LOADED.*?still on stack: ([-\d.e]+)", text, re.S)
        t0 = float(m.group(1)) if m else 0.0
        out = [(t - t0, vo, pl, pr) for t, vo, pl, pr in rocketcam.parse(text)]
        for _, _, _, pr in out:
            for p in pr:
                p["spawn"] -= t0
        try:
            os.remove(session.path("render", f"{demo}.scan.log"))  # 100+ MB of entity dumps
        except OSError:
            pass
        return out
