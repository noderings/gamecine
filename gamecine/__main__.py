"""gamecine command line.

  python -m gamecine doctor                 what this machine can do, what is missing
  python -m gamecine setup                  download the game if needed
  python -m gamecine servers                matches it could watch now
  python -m gamecine run                    watch, render, edit: the full director's cut
  python -m gamecine run --stage edit --session DIR   redo one stage on an existing session
  python -m gamecine ui --session DIR       write DIR/report.html: the pipeline and the tagged shots
  python -m gamecine bundle --session DIR   pack a session (replays, maps, cut) to re-render elsewhere
  python -m gamecine compare --session DIR [--variants a,b]   render the match several ways, side by side
  python -m gamecine config                 print the effective configuration

Options for run: --config FILE (overrides defaults), --set KEY=VALUE (repeatable),
e.g. --set capture.seconds=600 --set audio.music=false --set edit.transition=cut
"""
import argparse
import json
import sys

from . import adapters, config
from .host import Host
from .pipeline import STAGES, Pipeline
from .session import Session


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gamecine", description="Cinematic director's cut of a game match.")
    ap.add_argument("command", choices=["doctor", "setup", "servers", "run", "ui", "bundle", "compare", "config"])
    ap.add_argument("--config", help="JSON file with overrides of gamecine/defaults.json")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override one setting")
    ap.add_argument("--stage", action="append", choices=STAGES + ["all"], help="stage(s) to run (default all)")
    ap.add_argument("--session", help="existing session directory (for render/edit)")
    ap.add_argument("--variants", help="compare: comma-separated variant names from gamecine/variants.json (default all)")
    ap.add_argument("--variants-file", help="compare: your own variants JSON instead of gamecine/variants.json")
    ap.add_argument("--ai", action="store_true", help="setup: also download the AI video tools (Real-ESRGAN, RIFE)")
    a = ap.parse_args(argv)
    cfg = config.load(a.config, a.set)

    if a.command == "config":
        json.dump(cfg, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return
    if a.command == "doctor":
        p = Pipeline(cfg)
        print(json.dumps({"host": p.host.report(), "game": cfg["game"],
                          "capabilities": p.adapter.capabilities().__dict__,
                          "graphics": p.host.graphics(cfg["render"]["graphics"]),
                          "encoder": p.host.video_encoder(cfg["edit"]["encoder"], cfg["edit"]["quality"])}, indent=2))
        problems = p.doctor()
        print("ready" if not problems else "missing:\n  - " + "\n  - ".join(problems))
        sys.exit(1 if problems else 0)
    if a.command == "setup":
        ad = adapters.get(cfg["game"], cfg, Host())
        ad.setup()
        if a.ai:
            from . import ai_video
            print(ai_video.setup())
            from . import ai_director
            a = cfg["director"]["ai"]
            try:
                ai_director.ensure_server(a["host"].rstrip("/"), a["model"])
                print(f"AI director model ready: {a['model']} (local)")
            except Exception as e:
                print(f"AI director model not installed ({e})")
        print("ready" if not ad.doctor() else "\n".join(ad.doctor()))
        return
    if a.command == "servers":
        for t in adapters.get(cfg["game"], cfg, Host()).discover()[:15]:
            print(f"{t.address:<24} {t.info.get('humans', '?'):>3} players  {t.info.get('mode', ''):<5} {t.info.get('map', ''):<20} {t.info.get('name', '')}")
        return
    if a.command == "ui":
        if not a.session:
            ap.error("ui needs --session")
        from . import ui
        print(ui.write(a.session))
        return
    if a.command in ("bundle", "compare"):
        if not a.session:
            ap.error(f"{a.command} needs --session")
        from . import compare
        if a.command == "bundle":
            print(compare.bundle(a.session, adapters.get(cfg["game"], cfg, Host())))
        else:
            compare.run(a.session, a.variants.split(",") if a.variants else None, a.set, a.config, a.variants_file)
        return
    stages = STAGES if not a.stage or "all" in a.stage else [s for s in STAGES if s in a.stage]
    session = Session(a.session) if a.session else None
    if session is None and stages[0] != "capture":
        ap.error("--session is needed when not starting with capture")
    Pipeline(cfg).run(stages, session)


if __name__ == "__main__":
    main()
