"""What the machine can do: OS, GPU, ffmpeg and hardware video encoders.

The pipeline uses this to pick defaults: graphics "auto" becomes "max" with a
GPU and "high" with software rendering, and encoder "auto" picks a hardware
H.264 encoder when ffmpeg has one.
"""
import json
import os
import platform
import shutil
import subprocess


def _run(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


class Host:
    def __init__(self):
        self.os = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")
        self.arch = platform.machine().lower()
        self.gpus = self._gpus()
        self.has_display = self.os != "linux" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        self.ffmpeg = self._find_ffmpeg()
        self.drawtext = bool(self.ffmpeg) and " drawtext " in _run([self.ffmpeg, "-hide_banner", "-filters"])
        self.encoders = self._encoders()

    def _find_ffmpeg(self):
        """An ffmpeg with drawtext (cards and overlays need it). Homebrew's `ffmpeg` formula is built
        without it; the keg-only `ffmpeg-full` has it, so put that first on PATH for every ffmpeg/ffprobe call."""
        found = shutil.which("ffmpeg")
        if found and " drawtext " in _run([found, "-hide_banner", "-filters"]):
            return found
        for d in ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin"):
            if os.path.exists(os.path.join(d, "ffmpeg")):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                return os.path.join(d, "ffmpeg")
        return found

    def _gpus(self):
        if self.os == "macos":
            try:
                d = json.loads(_run(["system_profiler", "SPDisplaysDataType", "-json"]) or "{}")
                return [g.get("sppci_model", "GPU") for g in d.get("SPDisplaysDataType", [])]
            except ValueError:
                return []
        if self.os == "windows":
            out = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"])
            return [l.strip() for l in out.splitlines() if l.strip()]
        names = [l.strip() for l in _run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]).splitlines() if l.strip()]
        if not names and os.path.isdir("/dev/dri"):
            names = [f"DRM device {d}" for d in os.listdir("/dev/dri") if d.startswith("renderD")]
        return names

    def _encoders(self):
        if not self.ffmpeg:
            return []
        out = _run([self.ffmpeg, "-hide_banner", "-encoders"])
        listed = [e for e in ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf", "libx264") if f" {e} " in out]
        return [e for e in listed if e == "libx264" or self._encoder_works(e)]

    def _encoder_works(self, enc):
        """Compiled in is not enough: a hardware encoder needs its device. Try one frame."""
        try:
            r = subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=256x144:d=0.1",
                                "-frames:v", "1", "-c:v", enc, "-f", "null", "-"], capture_output=True, timeout=20)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @property
    def gpu(self):
        return bool(self.gpus)

    @property
    def software_render(self):
        """No GPU (or a headless Linux box): render with a software OpenGL driver."""
        return not self.gpu or (self.os == "linux" and not self.has_display)

    def graphics(self, wanted):
        if wanted != "auto":
            return wanted
        return "high" if self.software_render else "max"

    def video_encoder(self, wanted, quality):
        """ffmpeg args for H.264 at a quality level: high | medium | draft."""
        name = wanted
        if wanted == "auto":
            name = next((e for e in ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf") if e in self.encoders), "libx264")
        q = {"high": 0, "medium": 1, "draft": 2}[quality]
        if name == "libx264":
            return ["-c:v", "libx264", "-crf", str((17, 20, 24)[q]), "-preset", ("slow", "medium", "veryfast")[q]]
        if name == "h264_videotoolbox":
            return ["-c:v", name, "-b:v", ("24M", "14M", "8M")[q], "-allow_sw", "1"]
        if name == "h264_nvenc":
            return ["-c:v", name, "-preset", "p6", "-rc", "vbr", "-cq", str((18, 22, 26)[q])]
        return ["-c:v", name, "-b:v", ("24M", "14M", "8M")[q]]

    def report(self):
        return {"os": self.os, "arch": self.arch, "gpus": self.gpus, "display": self.has_display,
                "software_render": self.software_render, "ffmpeg": self.ffmpeg, "drawtext": self.drawtext, "encoders": self.encoders}
