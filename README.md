# gamecine

Watches a game match and makes a cinematic director's cut of it,
automatically. It joins as a spectator (or reads a replay), follows the
players who matter with several cameras, records what happens, and edits
the best moments into one video. The video has transitions, slow motion,
on-screen kill feed, game sound, a music bed, chapters, and per-shot tags
that say what happens in each shot and which players are in it.

Every setting has a default that gives a good video. Any setting can be
changed with a config file or `--set`.

The first game is **Xonotic** (free, open source, public servers). The engine
is built so that other games plug in as adapters.

## Quick start

Requirements:
- Python 3.9+ (no pip packages)
- ffmpeg
- a GPU is recommended. Without one, rendering uses software OpenGL, which
  is slow but works.

```bash
python3 -m gamecine doctor
```

```bash
python3 -m gamecine setup
```

```bash
python3 -m gamecine servers
```

```bash
python3 -m gamecine run
```

What each command does:
- `doctor`: shows what this machine can do and what is missing
- `setup`: downloads Xonotic (1.2 GB) if it is not installed
- `servers`: lists busy public matches it can watch
- `run`: watches the busiest match, renders it and edits it

The result is written to `~/gamecine/sessions/<game>-<date>-<time>/`. The
main file is `directors_cut.mp4`; the other files are listed below.

Common overrides:

```bash
python3 -m gamecine run --set capture.seconds=600 --set capture.cameras=4 --set audio.music=false
```

```bash
python3 -m gamecine run --set capture.target=37.59.57.60:26015
```

```bash
python3 -m gamecine run --config my-style.json
```

Redo one stage on an existing session (for example, re-edit with other settings):

```bash
python3 -m gamecine run --stage edit --session ~/gamecine/sessions/xonotic-20261217-201500 --set edit.transition=cut
```

All settings are described in [docs/CONFIG.md](docs/CONFIG.md).

## How it works

```
discover ─► capture ─► render ─► direct ─► edit ─► export
 (adapter)   (adapter)  (adapter)  (shared)  (shared)  (shared)
```

| Stage | What happens | Code |
|---|---|---|
| discover | Picks a match: the busiest public server, or `capture.target` | adapter `discover()` |
| capture | N spectator cameras join. A live director moves each camera to the player its role wants (action, leader, streak, second). Each camera records a replay and the timestamped kill feed. | adapter `capture()`, [live.py](gamecine/live.py) |
| render | The director picks candidate shots from the logs; only those windows of each replay are rendered, frame by frame at a fixed fps (smooth on any machine), with game sound and the graphics preset; at double fps when slow motion is on. `render.mode=full` renders every replay whole | adapter `render()`, `Pipeline.plan_windows()` |
| direct | Events are scored. Moments are built around them. Each moment gets the camera that was on the player who made it; shots are kept between a minimum and maximum length, picked best-first up to the target length, then put back in match order. Random slow motion is added on strong moments. | [director.py](gamecine/director.py) |
| edit | Each shot is scaled, gets player and kill overlays, and slow motion with audio slowed by the same factor (in sync). Intro card, shots and outro scoreboard are joined with crossfade transitions; the music bed is mixed under the game sound, ducked when the game is loud. | [editor.py](gamecine/editor.py) |
| export | Tags per shot, the cut index, events as JSONL, MP4 chapters and metadata, OpenTimelineIO timeline | [exports.py](gamecine/exports.py) |

### Outputs

| File | Contents |
|---|---|
| `directors_cut.mp4` | the video, with chapters (one per shot) and title metadata |
| `cut.json` | everything: match, players (with handles), scoreboard, music licence, each shot's tag, the config used |
| `cut/shotNN.json` | one tag per shot (see below) |
| `events.jsonl` | every event in the match, one JSON per line |
| `directors_cut.otio` | the edit as an OpenTimelineIO timeline (Resolve, Premiere, Final Cut via the OTIO adapters) |
| `render/*.mp4` | full recording of each camera |
| `raw/` | replays (.dem) and console logs |
| `session.json` | target, cameras, host |

A shot tag:

```json
{
  "id": "shot03",
  "camera": {"index": 2, "role": "leader", "following": "Zuul"},
  "players": [
    {"name": "Zuul", "handle": "zuul", "roles": ["killer", "pov"]},
    {"name": "Flapjack", "handle": "flapjack", "roles": ["victim"]}
  ],
  "events": [{"t": 72312.0, "type": "player-killed-player", "actor": "Zuul", "target": "Flapjack", "weapon": "Vortex", "text": "Zuul  >  Flapjack   [Vortex]"}],
  "slowmo": {"from": 2.1, "to": 3.7, "factor": 0.5},
  "tags": ["player-killed-player", "player:Flapjack", "player:Zuul", "pov:Zuul", "slowmo"],
  "source": {"media": "xonotic-…_cam2", "in": 141.0, "out": 149.0},
  "output": {"file": "shot03.mp4", "start": 21.4, "duration": 9.6}
}
```

`players[].handle` is the in-game name stripped of colours and symbols. It
is the key for mapping a player to a real username later.

## Machines

`doctor` detects the OS, GPU, display and the working hardware video
encoders, and the pipeline picks its defaults from them:

| Host | Rendering | Encoder | Notes |
|---|---|---|---|
| macOS (Apple Silicon) | GPU, preset `max` | h264_videotoolbox | Xonotic 0.8.6 is Intel-only: needs Rosetta 2 (doctor says so) |
| Windows + GPU | GPU, preset `max` | h264_nvenc / qsv / amf | |
| Linux + GPU and display | GPU, preset `max` | h264_nvenc / qsv | |
| Linux headless, no GPU | llvmpipe in xvfb, preset `high`, 3 renders in parallel | libx264 | works, about 3 to 10 fps render |

Each choice can be forced: `render.graphics`, `edit.encoder`, `render.parallel`.

## Adding a game

1. Create `gamecine/adapters/<game>/` with a class that subclasses
   `GameAdapter` ([adapters/base.py](gamecine/adapters/base.py)):
   - `capabilities()`: offline render? true slow motion? multi-camera? what the host needs
   - `doctor()`, `setup()`: what is missing on this machine, and installing it
   - `discover()`: matches to watch
   - `capture(target, session)`: watch and store raw material
   - `events(session)`: return `Event`s with the shared types from [events.py](gamecine/events.py), such as `player-killed-player` and `player-captured-flag`
   - `cameras(session)`: which player each camera followed when, and which recording covers which time
   - `render(session)`: one video per recording
2. Add it to `REGISTRY` in [adapters/__init__.py](gamecine/adapters/__init__.py).
3. Put its settings under `adapters.<game>` in [defaults.json](gamecine/defaults.json),
   and add weights for any new event types under `director.weights`.

Directing, editing, music, tags and exports work unchanged. Notes on how
other games could be watched (CS2 demos with HLAE, LoL Replay API,
Minecraft Replay Mod, OBS for games with no replay renderer) are in
[docs/RESEARCH.md](docs/RESEARCH.md).

## Comparing render options (GPU, resolution, lighting, AI)

`compare` re-renders one captured match several ways and builds a page with
the videos side by side, an A/B wipe and the measured render time of each:

```bash
python3 -m gamecine compare --session ~/gamecine/sessions/<session>
```

The variants are listed in [gamecine/variants.json](gamecine/variants.json):
- CPU baseline, GPU with the same settings
- 1080p60 ultra, 1080p60 max lighting, native 4K60
- cinematic look, first-person camera
- AI upscale to 4K (Real-ESRGAN), AI 30 to 60 fps (RIFE)
- AI director (a local vision model looks at frames of each candidate shot)

Variants with the same render settings share one render. Run only some of
them with `--variants gpu_1080p60_max,ai_director`.

The AI pieces are optional:
- `python3 -m gamecine setup --ai` downloads the upscaler and interpolator
  (prebuilt ncnn binaries; on a Mac they run on the GPU through Vulkan/Metal).
- The AI director runs a vision-language model locally with [Ollama](https://ollama.com)
  (`brew install ollama` on a Mac). The default model is `qwen3-vl:8b` (6 GB, fits a
  16 GB Mac next to the game); `setup --ai` pulls it, and a run starts `ollama serve`
  itself if needed. Nothing is sent to a cloud API. Change it with `director.ai.model`.

They can also be used in a normal run: `edit.upscale.enabled`,
`edit.interpolate.enabled`, `director.ai.enabled`.

To render a session on another machine, pack it with
`python3 -m gamecine bundle --session DIR`. The archive holds the replays,
logs, the map packages the server sent and the cut made here. Unpack it
there and run `compare` on it.

## Tests

```bash
python3 -m unittest discover -s tests
```

They cover the kill-feed parser, configuration, the live director and shot
planning, with no game or network needed.

## Music

Tracks and their licences are listed in [music/tracks.json](music/tracks.json).
The defaults are Kevin MacLeod tracks under CC BY 4.0. The credit is added
to the outro card and to `cut.json`. To add a track, put the file in
`music/` and add a line with its licence.

## Limits (Xonotic)

- The camera follows a player after the director picks them; a kill in
  the first second after a switch can be missed. Moments without a camera
  on their player are dropped (`director.require_camera_on_actor`).
- Slow motion renders at twice the fps and slows the frames down. It is
  smooth but not engine slow motion. Audio is slowed with the pitch kept
  (`director.slowmo.audio_pitch`).
- Spectator slots: each camera takes one. Public servers usually allow
  several spectators. Servers that block spectators are skipped.
- Cameras join one at a time (servers limit connects per address) and
  retry if the server does not answer. A camera that drops, for example
  on a map change, reconnects and records a second segment.
- The watching clients don't draw (`r_render 0`); they only record. All
  drawing happens in the render stage. On a machine without a GPU, map
  loads are still slow and a server can time a camera out; it reconnects.
- Player names are recorded only as the game shows them.
