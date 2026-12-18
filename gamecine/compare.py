"""Render one captured match several ways and put the results side by side.

  python3 -m gamecine compare --session DIR [--variants a,b,...] [--set KEY=VALUE ...]

Every variant re-renders the same recorded replays with its own settings (gamecine/variants.json),
so the only difference between the videos is the setting being tested. Variants with the same
render settings share one render. Each step is timed. Results go to DIR/compare/:

  compare/<variant>/directors_cut.mp4 (+ cut.json, report.html)
  compare/_render/<hash>/             shared renders
  compare/results.json                timings, sizes, resolution, frame rate per variant
  compare/index.html                  the comparison page
"""
import glob
import hashlib
import json
import os
import shutil
import time

from . import config
from .editor import duration
from .pipeline import Pipeline, log
from .session import Session

VARIANTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "variants.json")
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "compare.html")


def _render_key(cfg):
    keyed = {"render": cfg["render"], "game_sound": cfg["audio"]["game_sound"]}
    if cfg["render"]["mode"] == "shots":  # which windows get rendered depends on the director's settings too
        keyed["director"] = {k: v for k, v in cfg["director"].items() if k != "ai"}
    return hashlib.sha1(json.dumps(keyed, sort_keys=True).encode()).hexdigest()[:10]


def _probe(path):
    import subprocess
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                   "stream=width,height,r_frame_rate", "-of", "json", path])
    st = json.loads(out)["streams"][0]
    n, _, d = st["r_frame_rate"].partition("/")
    return {"width": st["width"], "height": st["height"], "fps": round(float(n) / float(d or 1), 2),
            "seconds": round(duration(path), 1), "mb": round(os.path.getsize(path) / 1e6, 1)}


def import_assets(session, adapter):
    """Put the session's replays and map packages where the game looks for them (for a session from another machine)."""
    for f in glob.glob(session.path("raw", "*.dem")):
        dst = os.path.join(adapter.data, os.path.basename(f))
        if not os.path.exists(dst):
            shutil.copy2(f, dst)
    cache = os.path.join(adapter.data, "dlcache")
    os.makedirs(cache, exist_ok=True)
    for f in glob.glob(session.path("raw", "dlcache", "*")):
        dst = os.path.join(cache, os.path.basename(f))
        if not os.path.exists(dst):
            shutil.copy2(f, dst)


def bundle(session_dir, adapter):
    """One archive with everything needed to re-render this match on another machine:
    replays, logs, the map and content packages the server sent, and the cut made here."""
    import tarfile
    from .adapters.xonotic.adapter import _valid_pk3
    base = Session(session_dir)
    dl = base.path("raw", "dlcache")
    os.makedirs(dl, exist_ok=True)
    for f in glob.glob(os.path.join(adapter.data, "dlcache", "*")):
        if (f.endswith(".pk3") and _valid_pk3(f)) or ".dat" in os.path.basename(f):
            dst = os.path.join(dl, os.path.basename(f))
            if not os.path.exists(dst):
                shutil.copy2(f, dst)
    for f in glob.glob(os.path.join(adapter.data, base.id + "_*.dem")):
        dst = base.path("raw", os.path.basename(f))
        if not os.path.exists(dst):
            shutil.copy2(f, dst)
    out = base.dir + ".tar"
    skip = {"render", "compare", "work"}
    with tarfile.open(out, "w") as t:
        for item in sorted(os.listdir(base.dir)):
            if item not in skip:
                t.add(base.path(item), arcname=os.path.join(base.id, item))
    return out


def _variant_session(base, name, render_dir):
    vdir = base.path("compare", name)
    os.makedirs(vdir, exist_ok=True)
    meta = dict(base.meta)
    meta.pop("timings", None)
    json.dump(meta, open(os.path.join(vdir, "session.json"), "w"), indent=2, ensure_ascii=False)
    for link, target in (("raw", base.path("raw")), ("render", render_dir)):
        p = os.path.join(vdir, link)
        if os.path.islink(p) or os.path.exists(p):
            if os.path.islink(p):
                os.remove(p)
            else:
                shutil.rmtree(p)
        os.symlink(os.path.relpath(target, vdir), p)
    return Session(vdir)


def run(session_dir, names=None, sets=(), config_path=None, variants_file=None):
    base = Session(session_dir)
    variants = json.load(open(variants_file or VARIANTS))
    if names:
        variants = [v for v in variants if v["name"] in names]
    results_path = base.path("compare", "results.json")
    os.makedirs(base.path("compare"), exist_ok=True)
    results = json.load(open(results_path)) if os.path.exists(results_path) else {}
    first = Pipeline(config.load(config_path, sets))
    import_assets(base, first.adapter)

    for v in variants:
        name = v["name"]
        log(f"=== {name}: {v['label']}")
        r = {"name": name, "label": v["label"], "what": v["what"], "host": first.host.report()}
        try:
            if v.get("baseline"):
                src = base.path("directors_cut.mp4")
                if not os.path.exists(src):
                    log("  no baseline cut in this session; skipped")
                    continue
                os.makedirs(base.path("compare", name), exist_ok=True)
                shutil.copy2(src, base.path("compare", name, "directors_cut.mp4"))
                t = dict(base.meta.get("timings", {}))
                per = first.adapter.render_seconds(base)
                if per and not t.get("render_compute"):
                    t["render_compute"] = round(sum(per.values()), 1)
                r.update(timings=t, host=base.meta.get("host", {}))
            elif v.get("from"):
                src = base.path("compare", v["from"], "directors_cut.mp4")
                if not os.path.exists(src):
                    raise RuntimeError(f"needs variant {v['from']} first")
                cfg = config.load(config_path, list(sets) + [f"{k}={json.dumps(x)}" for k, x in v.get("set", {}).items()])
                p = Pipeline(cfg)
                out = base.path("compare", name, "directors_cut.mp4")
                os.makedirs(os.path.dirname(out), exist_ok=True)
                from . import ai_video
                t = time.time()
                up, ip = cfg["edit"]["upscale"], cfg["edit"]["interpolate"]
                work = base.path("compare", name, "work")
                if up["enabled"]:
                    ai_video.upscale(src, out, work, p.host.video_encoder(cfg["edit"]["encoder"], cfg["edit"]["quality"]),
                                     scale=up["scale"], model=up["model"])
                elif ip["enabled"]:
                    ai_video.interpolate(src, out, work, p.host.video_encoder(cfg["edit"]["encoder"], cfg["edit"]["quality"]),
                                         factor=ip["factor"], model=ip["model"])
                r["timings"] = {"ai_post": round(time.time() - t, 1)}
                r["from"] = v["from"]
            else:
                # the render variants are compared without the AI upscale; ai_upscale_4k adds it on top
                cfg = config.load(config_path, ["edit.upscale.enabled=false"] + list(sets) +
                                  [f"{k}={json.dumps(x)}" for k, x in v.get("set", {}).items()])
                key = _render_key(cfg)
                render_dir = base.path("compare", "_render", key)
                os.makedirs(render_dir, exist_ok=True)
                vs = _variant_session(base, name, render_dir)
                p = Pipeline(cfg)
                fresh = not glob.glob(os.path.join(render_dir, "*.mp4"))
                p.run(["render", "edit"], vs)
                r["timings"] = dict(vs.meta.get("timings", {}))
                if not fresh:
                    r["timings"]["render_shared"] = True
                r["render_key"] = key
                r["graphics"] = p.host.graphics(cfg["render"]["graphics"])
                cutj = vs.path("cut.json")
                if os.path.exists(cutj):
                    c = json.load(open(cutj))
                    r["shots"] = [{"following": s["camera"]["following"], "camera": s["camera"]["index"], "start": s["output"]["start"],
                                   "duration": s["output"]["duration"], "ai": s.get("ai")} for s in c["shots"]]
            out = base.path("compare", name, "directors_cut.mp4")
            if os.path.exists(out):
                r["video"] = os.path.relpath(out, base.path("compare"))
                r.update(_probe(out))
        except Exception as e:  # one failed variant does not stop the comparison
            r["error"] = f"{type(e).__name__}: {e}"
            log(f"  failed: {r['error']}")
        results[name] = r
        json.dump(results, open(results_path, "w"), indent=2, ensure_ascii=False)
    write_page(base, results, variants_file)
    log(f"comparison: {base.path('compare', 'index.html')}")
    return results


def write_page(base, results, variants_file=None):
    order = [v["name"] for v in json.load(open(variants_file or VARIANTS))]
    rows = [results[n] for n in order if n in results] + [r for n, r in results.items() if n not in order]
    data = json.dumps({"session": base.id, "match": base.meta.get("target", {}), "variants": rows}, ensure_ascii=False).replace("</", "<\\/")
    html = open(TEMPLATE, encoding="utf-8").read().replace("/*RESULTS_JSON*/null", data)
    open(base.path("compare", "index.html"), "w", encoding="utf-8").write(html)
