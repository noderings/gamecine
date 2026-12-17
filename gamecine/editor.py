"""Turns planned shots into the final video with ffmpeg.

Per shot: scale to the output size, overlay the followed player and the
events as they happen, slow motion around the peak with audio slowed by the
same factor (kept in sync), game audio or silence. Then intro card, shots
and outro scoreboard are joined with transitions (video and audio crossfade),
a music bed is mixed under the game sound, and chapters are written.
"""
import os
import random
import subprocess

from . import events as ev

XFADES = ["fade", "smoothleft", "smoothright", "circleopen", "wipeleft", "slideright", "fadeblack", "radial", "hblur"]
FONTS = ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf",
         "C:/Windows/Fonts/seguisym.ttf", "C:/Windows/Fonts/arialbd.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def ff(args):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"] + args, check=True)


def duration(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    return float(out.strip() or 0)


def has_audio(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path])
    return bool(out.strip())


def _font():
    return next((f for f in FONTS if os.path.exists(f)), None)


def _esc(path):
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def drawtext(textfile, x, y, size, enable=None, box=True, color="white"):
    s = f"drawtext=textfile='{_esc(textfile)}':x={x}:y={y}:fontsize={size}:fontcolor={color}:line_spacing=8"
    f = _font()
    if f:
        s += f":fontfile='{_esc(f)}'"
    if box:
        s += ":box=1:boxcolor=black@0.55:boxborderw=12"
    if enable:
        s += f":enable='{enable}'"
    return s


class Editor:
    def __init__(self, cfg, host, workdir):
        self.cfg, self.host, self.work = cfg, host, workdir
        self.E, self.A, self.R = cfg["edit"], cfg["audio"], cfg["render"]
        self.W, self.H, self.fps = int(self.R["width"]), int(self.R["height"]), int(self.R["fps"])
        self.venc = host.video_encoder(self.E["encoder"], self.E["quality"])
        self.aenc = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        self.rng = random.Random(cfg["director"]["slowmo"]["seed"] + 1)
        os.makedirs(workdir, exist_ok=True)

    def _txt(self, name, text):
        p = os.path.join(self.work, name)
        open(p, "w", encoding="utf-8").write(text)
        return p

    # ------------------------------------------------------------ shots

    def shot(self, n, s, metadata=None):
        """Render one shot; returns (path, duration)."""
        dur = s.duration
        slow = s.slowmo

        def out_t(x):  # shot time after slow motion
            if not slow or x <= slow[0]:
                return x
            a, b, f = slow
            return a + (min(x, b) - a) / f + max(0.0, x - b)

        overlays = []
        if self.E["camera_label"]:
            overlays.append(drawtext(self._txt(f"s{n}_label.txt", f"{s.following}   ·   cam {s.camera} {s.role}"), 28, "h-th-28", int(self.H / 45)))
        if self.E["kill_overlay"]:
            for k, e in enumerate(s.events):
                t0 = out_t(max(0.0, e.t - s.t_in))
                overlays.append(drawtext(self._txt(f"s{n}_e{k}.txt", e.text()), "w-tw-28", 28 + int(self.H / 21) * (k % 4),
                                         int(self.H / 36), enable=f"between(t,{t0:.2f},{t0 + 3:.2f})"))
        if slow:
            overlays.append(drawtext(self._txt(f"s{n}_slow.txt", "SLOW MOTION"), 28, 28, int(self.H / 50),
                                     enable=f"between(t,{slow[0]:.2f},{out_t(slow[1]):.2f})", color="0xffd24a"))

        total = out_t(dur)
        audio = self.A["game_sound"] and s.has_audio
        inputs = ["-ss", f"{s.src_in:.3f}", "-t", f"{dur:.3f}", "-i", s.video]
        if not audio:
            inputs += ["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        scale = f"scale={self.W}:{self.H}:flags=lanczos,setsar=1"
        if slow:
            a, b, f = slow
            fc = (f"[0:v]{scale},split=3[v0][v1][v2];[v0]trim=0:{a:.3f},setpts=PTS-STARTPTS[va];"
                  f"[v1]trim={a:.3f}:{b:.3f},setpts=(PTS-STARTPTS)/{f}[vb];[v2]trim={b:.3f},setpts=PTS-STARTPTS[vc];"
                  f"[va][vb][vc]concat=n=3:v=1:a=0,fps={self.fps}[v];")
            if audio:
                stretch = f"atempo={f}" if self.cfg["director"]["slowmo"]["audio_pitch"] == "keep" else f"asetrate={int(48000 * f)},aresample=48000"
                fc += (f"[0:a]aresample=48000,asplit=3[a0][a1][a2];[a0]atrim=0:{a:.3f},asetpts=PTS-STARTPTS[aa];"
                       f"[a1]atrim={a:.3f}:{b:.3f},asetpts=PTS-STARTPTS,{stretch}[ab];[a2]atrim={b:.3f},asetpts=PTS-STARTPTS[ac];"
                       f"[aa][ab][ac]concat=n=3:v=0:a=1[a];")
                ain = "[a]"
            else:
                ain = "[1:a]"
        else:
            fc = f"[0:v]{scale},fps={self.fps}[v];"
            ain = "[0:a]" if audio else "[1:a]"
        dip = self.E["transition"] == "dip"
        d = self.E["transition_seconds"]
        vf = overlays + ([f"fade=t=in:st=0:d={d}", f"fade=t=out:st={max(0, total - d):.3f}:d={d}"] if dip else [])
        af = f",afade=t=in:st=0:d={d},afade=t=out:st={max(0, total - d):.3f}:d={d}" if dip else ""
        fc += f"[v]{','.join(vf) or 'null'}[vout];{ain}volume={self.A['game_volume']}{af}[aout]"
        out = os.path.join(self.work, f"shot{n:02d}.mp4")
        meta = []
        for k, v in (metadata or {}).items():
            meta += ["-metadata", f"{k}={v}"]
        ff(inputs + ["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]"] + self.venc +
           ["-pix_fmt", "yuv420p", "-r", str(self.fps)] + self.aenc + meta + [out])
        for f in os.listdir(self.work):
            if f.startswith(f"s{n}_") and f.endswith(".txt"):
                os.remove(os.path.join(self.work, f))
        return out, duration(out)

    # ------------------------------------------------------------ cards

    def card(self, name, text, secs):
        tf = self._txt(f"{name}.txt", text)
        out = os.path.join(self.work, f"{name}.mp4")
        f = _font()
        fa = f":fontfile='{_esc(f)}'" if f else ""
        vf = (f"drawtext=textfile='{_esc(tf)}':x=(w-tw)/2:y=(h-th)/2:fontsize={int(self.H / 24)}:fontcolor=white:line_spacing=14{fa},"
              f"fade=t=in:st=0:d=0.6,fade=t=out:st={secs - 0.6}:d=0.6")
        ff(["-f", "lavfi", "-t", str(secs), "-i", f"color=c=0x0d1117:s={self.W}x{self.H}:r={self.fps}",
            "-f", "lavfi", "-t", str(secs), "-i", "anullsrc=r=48000:cl=stereo", "-vf", vf] + self.venc +
           ["-pix_fmt", "yuv420p", "-r", str(self.fps)] + self.aenc + ["-shortest", out])
        os.remove(tf)
        return out

    # ------------------------------------------------------------ join + music

    def join(self, parts, out):
        """Join parts with transitions; returns each part's start time in the result."""
        mode, d = self.E["transition"], float(self.E["transition_seconds"])
        durs = [duration(p) for p in parts]
        if mode in ("cut", "dip") or len(parts) < 2:
            lst = out + ".txt"
            open(lst, "w").write("".join(f"file '{os.path.abspath(p)}'\n" for p in parts))
            ff(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out])
            os.remove(lst)
            starts, t = [], 0.0
            for x in durs:
                starts.append(t)
                t += x
            return starts
        inputs, fc, starts = [], [], [0.0]
        for p in parts:
            inputs += ["-i", p]
        v, a, t = "[0:v]", "[0:a]", durs[0]
        for k in range(1, len(parts)):
            kind = self.rng.choice(XFADES) if mode == "mixed" else "fade"
            off = t - d
            starts.append(off)
            fc.append(f"{v}[{k}:v]xfade=transition={kind}:duration={d}:offset={off:.3f}[v{k}]")
            fc.append(f"{a}[{k}:a]acrossfade=d={d}:c1=tri:c2=tri[a{k}]")
            v, a, t = f"[v{k}]", f"[a{k}]", off + durs[k]
        ff(inputs + ["-filter_complex", ";".join(fc), "-map", v, "-map", a] + self.venc + ["-pix_fmt", "yuv420p"] + self.aenc + [out])
        return starts

    def finish(self, src, out, track, chapters_file=None):
        """Music bed under the game sound (ducked), chapters and title metadata."""
        dur = duration(src)
        inputs = ["-i", src]
        maps = []
        if chapters_file:
            inputs += ["-i", chapters_file]
            maps = ["-map_metadata", "1", "-map_chapters", "1"]
        if not track:
            ff(inputs + ["-map", "0:v", "-map", "0:a"] + maps + ["-c", "copy", out])
            return
        mi = len(inputs) // 2
        vol = self.A["music_volume_with_game"] if self.A["game_sound"] else self.A["music_volume"]
        music = f"[{mi}:a]volume={vol},afade=t=in:st=0:d=1.5,afade=t=out:st={max(0, dur - 4):.2f}:d=4,atrim=0:{dur:.2f}[m]"
        if self.A["game_sound"] and self.A["duck_music_under_game"]:
            fc = (f"{music};[0:a]asplit=2[g][side];[m][side]sidechaincompress=threshold=0.04:ratio=5:attack=15:release=350[md];"
                  f"[g][md]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        elif self.A["game_sound"]:
            fc = f"{music};[0:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
        else:
            fc = f"{music};[m]anull[a]"
        ff(inputs + ["-stream_loop", "-1", "-i", track["file"], "-filter_complex", fc, "-map", "0:v", "-map", "[a]"] + maps +
           ["-c:v", "copy"] + self.aenc + [out])
