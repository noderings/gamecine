"""Configuration: packaged defaults, then a user file, then --set overrides.

Keys are documented in docs/CONFIG.md. Values given with --set are parsed as
JSON when possible ("false", "3", "[1,2]"), else kept as strings.
"""
import copy
import json
import os

DEFAULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "defaults.json")


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def set_path(cfg, dotted, raw):
    node = cfg
    parts = dotted.split(".")
    for p in parts[:-1]:
        if p not in node or not isinstance(node[p], dict):
            raise KeyError(f"unknown config section '{p}' in '{dotted}'")
        node = node[p]
    if parts[-1] not in node:
        raise KeyError(f"unknown config key '{dotted}'")
    try:
        node[parts[-1]] = json.loads(raw)
    except ValueError:
        node[parts[-1]] = raw


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load(path=None, sets=()):
    cfg = _read(DEFAULTS)
    if path:
        cfg = deep_merge(cfg, _read(path))
    for s in sets:
        key, sep, val = s.partition("=")
        if not sep:
            raise ValueError(f"--set needs KEY=VALUE, got '{s}'")
        set_path(cfg, key.strip(), val.strip())
    cfg["paths"]["out_dir"] = os.path.expanduser(cfg["paths"]["out_dir"])
    if cfg["paths"]["music_dir"] == "auto":
        cfg["paths"]["music_dir"] = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "music")
    return cfg
