"""AI director: a local vision-language model looks at frames from each candidate shot and
judges it as an editor would. Everything runs on this machine; no cloud API is called.

The rule-based director knows what happened (kills, streaks, flags) but not what it
looks like: a kill behind a wall, a camera stuck in a corner or a scoreboard covering
the screen all score the same as a clean, dramatic shot. This step shows a few frames
of every candidate to the local model, gets back a visual score and a short title per
shot, and blends that into the shot score before selection. Titles become the chapter names.

Runtime: Ollama (https://ollama.com) on the local GPU (Metal on a Mac, CUDA/ROCm elsewhere).
`python3 -m gamecine setup --ai` installs nothing by itself but pulls the model when Ollama
is present; at run time the server is started if it is not running and the model is pulled
if it is missing. If any of that fails the cut is made with the rule-based scores.

Settings: director.ai.{enabled, host, model, weight, max_candidates, frames_per_shot, timeout_seconds}.
"""
import base64
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request

# Concrete yes/no questions about the picture. Asked for a 0-10 "how good is it", a small model
# read the kill feed text and gave nearly every shot 8 ("Triple Frag Triumph"); checks it can see work.
PROMPT = (
    "These are {n} frames, in order, from one shot of a first-person shooter match video. "
    "Answer each question about what is visible in the frames, not about any text on screen.\n"
    "player_visible: is a player character clearly visible in the middle of the picture in most frames?\n"
    "action_visible: do the frames show fighting (shots, explosions, projectiles, an enemy nearby)?\n"
    "screen_covered: does a scoreboard, table, menu or large text panel cover much of the picture in any frame?\n"
    "camera_lost: does any frame look at empty sky, a wall up close or a black/void area instead of the arena?\n"
    "Then give a title of at most 5 words describing what happens."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "player_visible": {"type": "boolean"},
        "action_visible": {"type": "boolean"},
        "screen_covered": {"type": "boolean"},
        "camera_lost": {"type": "boolean"},
        "title": {"type": "string", "maxLength": 50},
    },
    "required": ["player_visible", "action_visible", "screen_covered", "camera_lost", "title"],
}


def visual_score(v):
    """0-10 from the checks: a covered screen or a lost camera makes the shot near-unusable."""
    if v.get("screen_covered") or v.get("camera_lost"):
        return 1.0
    return 4.0 + 3.0 * bool(v.get("player_visible")) + 3.0 * bool(v.get("action_visible"))


def _frame(video, t, out):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, t):.2f}", "-i", video,
                    "-frames:v", "1", "-vf", "scale=512:-2", "-q:v", "4", out], check=True)
    with open(out, "rb") as f:
        return base64.standard_b64encode(f.read()).decode()


def _http(host, path, body=None, timeout=10):
    req = urllib.request.Request(host + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def ensure_server(host, model, wait=30):
    """Start `ollama serve` if nothing answers, and pull the model if it is not there yet."""
    try:
        _http(host, "/api/version")
    except (urllib.error.URLError, OSError):
        exe = shutil.which("ollama")
        if not exe:
            raise RuntimeError("Ollama is not installed (macOS: brew install ollama; Linux: see ollama.com/download)")
        log = open(os.path.expanduser("~/gamecine/ollama.log"), "a")
        subprocess.Popen([exe, "serve"], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(wait):
            time.sleep(1)
            try:
                _http(host, "/api/version")
                break
            except (urllib.error.URLError, OSError):
                continue
        else:
            raise RuntimeError("ollama serve did not start")
    names = {m["name"] for m in _http(host, "/api/tags").get("models", [])}
    if model not in names and model + ":latest" not in names:
        print(f"  AI director: downloading {model} (one time) ...", flush=True)
        _http(host, "/api/pull", {"model": model, "stream": False}, timeout=3600)


def ask(host, model, prompt, images, timeout, schema=None):
    r = _http(host, "/api/chat", {
        "model": model,
        "messages": [{"role": "user", "content": prompt, "images": images}],
        "format": schema or SCHEMA,
        "stream": False,
        "think": False,
        "keep_alive": "5m",
        # a short JSON answer; the cap stops the rare answer that never ends (greedy decoding can loop)
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 200, "repeat_penalty": 1.1},
    }, timeout=timeout)
    return json.loads(r["message"]["content"])


def rerank(shots, cfg, workdir):
    a = cfg["director"]["ai"]
    pool = sorted(shots, key=lambda s: -s.score)[: int(a["max_candidates"])]
    if not pool:
        return
    host, model = a["host"].rstrip("/"), a["model"]
    print(f"  AI director: looking at {len(pool)} candidate shots with {model} (local, {host})", flush=True)
    try:
        ensure_server(host, model)
    except Exception as e:  # the cut still gets made with the rule-based scores
        print(f"  AI director unavailable ({type(e).__name__}: {e}); using rule-based scores", flush=True)
        return
    os.makedirs(workdir, exist_ok=True)
    n_frames = int(a["frames_per_shot"])
    t0 = time.time()
    looked = []
    for k, s in enumerate(pool):
        marks = [0.2, (s.peak.t - s.t_in) / max(s.duration, 0.1), 0.85][:n_frames]
        try:
            images = [_frame(s.video, s.src_in + max(0.05, min(0.95, m)) * s.duration, os.path.join(workdir, f"ai_c{k}_{j}.jpg"))
                      for j, m in enumerate(marks)]
            v = ask(host, model, PROMPT.format(n=len(images)), images, int(a["timeout_seconds"]))
        except Exception as e:
            print(f"  AI director: shot c{k} skipped ({type(e).__name__}: {e})", flush=True)
            continue
        visual = visual_score(v)
        checks = [k for k in ("player_visible", "action_visible", "screen_covered", "camera_lost") if v.get(k)]
        s.ai = {"score": visual, "title": str(v.get("title", ""))[:60], "reason": ", ".join(checks) or "nothing visible",
                "rule_score": s.score, "model": model}
        s.score = s.score * (1 - a["weight"] * 0.5) + s.score * a["weight"] * (visual / 10)
        looked.append(s)
        print(f"    c{k:02d} {visual:4.1f}  {s.ai['title']}  [{s.ai['reason']}]", flush=True)
    print(f"  AI director: {len(looked)}/{len(pool)} shots judged in {time.time() - t0:.0f} s", flush=True)
    for s in shots:
        if s not in looked:
            s.score *= 0.5  # not looked at: below everything that was
