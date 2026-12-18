"""Local AI video models, run on the GPU through Vulkan (Metal via MoltenVK on a Mac):

  upscale      Real-ESRGAN (realesr-animevideov3, made for rendered/animated footage): 2x to 4x resolution
  interpolate  RIFE v4.6: invents in-between frames, 2x the frame rate

Both are prebuilt ncnn binaries; `python3 -m gamecine setup --ai` downloads them into
~/gamecine/tools. They work frame by frame on high-quality JPEGs (PNGs of a 1440p cut would need ~15 GB of
scratch space). Measured on an Apple M5: Real-ESRGAN 2x takes ~0.37 s per 720p frame, so a
100 s cut at 30 fps (3000 frames) takes ~19 minutes; a 1080p source costs ~2.3x that per frame.
"""
import glob
import os
import platform
import shutil
import subprocess
import urllib.request
import zipfile

TOOLS = os.path.expanduser("~/gamecine/tools")
RELEASES = {
    "realesrgan": {
        "macos": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip",
        "linux": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
        "windows": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip",
        "binary": "realesrgan-ncnn-vulkan",
    },
    "rife": {
        "macos": "https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/rife-ncnn-vulkan-20221029-macos.zip",
        "linux": "https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/rife-ncnn-vulkan-20221029-ubuntu.zip",
        "windows": "https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/rife-ncnn-vulkan-20221029-windows.zip",
        "binary": "rife-ncnn-vulkan",
    },
}


def _os():
    return {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")


def tool(name):
    """Path of the tool binary, or None. Each tool sits in its own folder with its models."""
    exe = RELEASES[name]["binary"] + (".exe" if _os() == "windows" else "")
    hits = glob.glob(os.path.join(TOOLS, name, "**", exe), recursive=True)
    return hits[0] if hits else None


def setup():
    for name, rel in RELEASES.items():
        if tool(name):
            continue
        dest = os.path.join(TOOLS, name)
        os.makedirs(dest, exist_ok=True)
        z = os.path.join(dest, "download.zip")
        print(f"downloading {name} ...", flush=True)
        urllib.request.urlretrieve(rel[_os()], z)
        with zipfile.ZipFile(z) as f:
            f.extractall(dest)
        os.remove(z)
        exe = tool(name)
        if exe:
            os.chmod(exe, 0o755)
            if _os() == "macos":
                subprocess.run(["xattr", "-dr", "com.apple.quarantine", dest])
    return {n: tool(n) for n in RELEASES}


# the ncnn tools print a progress line per tile of every frame; errors still reach stderr
_QUIET = {"stdout": subprocess.DEVNULL}


def _ff(args):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"] + args, check=True)


def _fps(video):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=r_frame_rate",
                                   "-of", "csv=p=0", video]).decode().strip()
    n, _, d = out.partition("/")
    return float(n) / float(d or 1)


def _frames_pipeline(src, out, workdir, run, out_fps, venc):
    """Explode src to JPEG frames, run the model over the folder, rebuild the video with src's audio."""
    a, b = os.path.join(workdir, "in"), os.path.join(workdir, "out")
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(a)
    os.makedirs(b)
    _ff(["-i", src, "-q:v", "2", os.path.join(a, "%08d.jpg")])
    run(a, b)
    _ff(["-framerate", f"{out_fps:.6f}", "-i", os.path.join(b, "%08d.jpg"), "-i", src, "-map", "0:v", "-map", "1:a?", "-map_metadata", "1", "-map_chapters", "1"] + venc +
        ["-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest", out])
    shutil.rmtree(workdir, ignore_errors=True)


def upscale(src, out, workdir, venc, scale=2, model="realesr-animevideov3"):
    exe = tool("realesrgan")
    if not exe:
        raise RuntimeError("Real-ESRGAN not installed: python3 -m gamecine setup --ai")

    def run(a, b):
        subprocess.run([exe, "-i", a, "-o", b, "-n", model, "-s", str(scale), "-f", "jpg",
                        "-m", os.path.join(os.path.dirname(exe), "models")], check=True, **_QUIET)
    _frames_pipeline(src, out, workdir, run, _fps(src), venc)


def interpolate(src, out, workdir, venc, factor=2, model="rife-v4.6"):
    exe = tool("rife")
    if not exe:
        raise RuntimeError("RIFE not installed: python3 -m gamecine setup --ai")
    fps = _fps(src)

    def run(a, b):
        n = len(os.listdir(a)) * factor
        subprocess.run([exe, "-i", a, "-o", b, "-n", str(n), "-m", os.path.join(os.path.dirname(exe), model), "-f", "%08d.jpg"],
                       check=True, **_QUIET)
    _frames_pipeline(src, out, workdir, run, fps * factor, venc)
