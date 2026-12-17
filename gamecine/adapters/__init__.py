"""Game adapters. Register a new game here; everything else is shared."""
import importlib

REGISTRY = {
    "xonotic": "gamecine.adapters.xonotic:XonoticAdapter",
}


def get(name, cfg, host):
    if name not in REGISTRY:
        raise SystemExit(f"unknown game '{name}'; known: {', '.join(REGISTRY)}")
    mod, cls = REGISTRY[name].split(":")
    return getattr(importlib.import_module(mod), cls)(cfg, host)
