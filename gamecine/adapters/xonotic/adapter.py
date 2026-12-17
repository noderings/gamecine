"""Xonotic (DarkPlaces engine, GPL): watch public servers as spectators.

capture  N clients join as spectators (`replay-cam1..N`, they never play),
         record a demo each (cl_autodemo), print the kill feed with
         timestamps, and follow the player the live director picks: every
         second each client execs its director_camN.cfg, into which we write
         `spectate "<player>"`.
render   `-capturedemo` replays a demo and captures every frame at a fixed fps
         (smooth whatever the machine speed) with game sound, using the
         graphics preset; at 2x fps when slow motion is on.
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
from . import feed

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
        return Capabilities(offline_render=True, true_slowmo=False, multi_camera=True, max_cameras=4,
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
                    rec_at[i] = rec_at[i] or now
                if any(x in chunk for x in ("Connection timed out", "Quake Error", "Host_Error", "Server disconnected")) and rec_at[i] and not stopped[i]:
                    print(f"  cam{i + 1}: lost the server, reconnecting", flush=True)
                    rec_at[i], live_cam[i], connect_at[i] = None, False, None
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
        return best

    def cameras(self, session):
        tracks = []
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
                m = re.match(r"DIRECTOR_\S* following (.+?)\s*$", s)
                if m:
                    tr.follows.append((t, m.group(1)))
                m = re.match(r"Can't spectate (.+?)\s*$", s)
                if m:
                    failed.append((t, m.group(1)))
            tr.follows = [(t, p) for t, p in tr.follows if not any(p == fp and 0 <= ft - t <= 3 for ft, fp in failed)]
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
        r, au, sm = self.cfg["render"], self.cfg["audio"], self.cfg["director"]["slowmo"]
        fps = int(r["fps"]) * (2 if sm["enabled"] else 1)
        lines = ["vid_fullscreen 0", f"vid_width {r['width']}", f"vid_height {r['height']}", f"cl_capturevideo_fps {fps}",
                 "cl_capturevideo_ogg 1", "cl_capturevideo_ogg_theora_quality 63", "cl_capturevideo_ogg_vorbis_quality 6",
                 "cl_autodemo 0", "cl_allow_uid2name 0", "showfps 0", "bgmvolume 0",
                 f"volume {1 if au['game_sound'] else 0}", "snd_speed 48000", "snd_channels 2",
                 # wall-clock stamps in the render log: render_seconds() measures each render from them
                 "timestamps 1", 'timeformat "[%H:%M:%S] "']
        lines += PRESETS[self.host.graphics(r["graphics"])]
        lines += [f"r_motionblur {r['motion_blur']}"]
        lines += ["chase_active 1", f"chase_back {r['chase_distance']}", f"chase_up {r['chase_height']}"] if r["camera"] == "chase" else ["chase_active 0"]
        if r["hide_hud"]:
            lines += ["viewsize 120", "crosshair 0"]
        return "// gamecine render settings\n" + "\n".join(lines) + "\n", fps

    def render(self, session):
        text, fps = self._render_cfg()
        open(os.path.join(self.data, "gamecine_render.cfg"), "w").write(text)
        r = self.cfg["render"]
        parallel = r["parallel"] if r["parallel"] != "auto" else (3 if self.host.software_render else 1)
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
                running.append((demo, self._start(["+set", "sys_usenoclockbutbenchmark", "1", "+exec", "gamecine_render.cfg", "+set", "cl_capturevideo_nameformat", demo + "_",
                                                   "-capturedemo", demo], session.path("render", demo + ".log"),
                                                  r["width"], r["height"], sound=self.cfg["audio"]["game_sound"], instance=f"r{len(running)}{demo[-12:]}")))
            time.sleep(2)
            for item in list(running):
                if item[1].poll() is not None:
                    running.remove(item)
                    self._finish_render(session, item[0], vdir)
        out = {}
        for f in glob.glob(session.path("render", "*.mp4")):
            out[os.path.splitext(os.path.basename(f))[0]] = f
        return out

    def render_seconds(self, session):
        """Compute time of each recording's render, from the first and last timestamp in its render log."""
        out = {}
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
