# Configuration

Settings are applied in this order, each overriding the one before:

1. [gamecine/defaults.json](../gamecine/defaults.json)
2. `--config file.json` (only the keys you want to change)
3. `--set section.key=value` (repeatable; the value is read as JSON when possible)

`python3 -m gamecine config` prints the effective settings. Unknown keys
are an error, so a typo is not silently ignored.

## capture

| Key | Default | Meaning |
|---|---|---|
| `target` | `auto` | `auto` = the busiest public match; or an address `host:port` |
| `seconds` | 300 | how long to watch |
| `cameras` | 3 | spectator cameras (each follows a different player) |
| `roles` | action, leader, streak, second | role of camera 1, 2, ... |
| `hold_seconds` | 30 | a camera stays on its player at least this long |

## render

| Key | Default | Meaning |
|---|---|---|
| `graphics` | `auto` | `low` `high` `ultra` `max`; auto = max with a GPU, high without |
| `width` `height` `fps` | 1920 1080 60 | output size and frame rate |
| `camera` | `eyes` | `eyes` (first person: what the player saw) or `chase` (third person behind the player) |
| `chase_distance` `chase_height` | 110 36 | chase camera position |
| `motion_blur` | 0.3 | 0 turns it off |
| `hide_hud` | false | hide HUD and crosshair |
| `parallel` | `auto` | renders at once (auto: 3 in software, 1 on GPU) |
| `mode` | `shots` | `shots`: render only the windows the director may use; `full`: render every recording whole |
| `window_candidates` | 30 | `shots` mode: how many of the best candidate shots get rendered |
| `window_pad` | 1.5 | `shots` mode: seconds rendered before and after each candidate |

In `shots` mode the director first picks candidate shots from the kill feed and
camera logs alone. Only the best `window_candidates` are rendered: the game
fast-forwards the replay to each window with drawing off, captures it as raw
video and the host's encoder (VideoToolbox, NVENC...) compresses it while the
game goes on. On a busy 10-minute match this is about 15% of what was recorded.
`full` mode encodes with Theora inside the game, which is the slow part on a Mac
(the game runs under Rosetta); use it only to keep complete camera recordings.

The `max` preset adds bounced light (global illumination), real-time
shadow maps, 4x MSAA, FXAA, HDR eye adaptation and post-processing.
DarkPlaces has no ray tracing; this is its closest equivalent.

## audio

| Key | Default | Meaning |
|---|---|---|
| `game_sound` | true | keep the game's sound |
| `game_volume` | 1.0 | |
| `music` | true | add a music bed |
| `music_track` | `metal` | `random`, a title, a file name or a genre from music/tracks.json (a random track of it) |
| `music_volume` | 0.45 | music volume without game sound |
| `music_volume_with_game` | 0.28 | music volume under game sound |
| `duck_music_under_game` | true | lower the music when the game is loud |
| `replay_volume` | 0.5 | game sound in replays, relative to `game_volume` |

## director

| Key | Default | Meaning |
|---|---|---|
| `target_seconds` | 180 | length of the cut, without intro and outro |
| `pre_seconds` `post_seconds` | 12 3 | shown before and after each event: a long lead-in, so a shot shows the fight before the kill |
| `merge_gap_seconds` | 12 | one player's events closer than this are one shot, so a run of action stays on that player |
| `min_shot_seconds` `max_shot_seconds` | 18 40 | shot length limits: long enough to follow what a player does |
| `map_start_skip_seconds` | 15 | no shot starts in the first seconds of a map, while players are still spawning |
| `replays.enabled` | false | after the best shots, show their big play again: slowed down by the game (`slowmo 0.35`, every frame rendered) and seen from a third-person angle |
| `replays.count` | 3 | replays in the cut |
| `replays.render_count` | 6 | replay windows rendered (the edit picks the best `count` of the shots it keeps) |
| `replays.before_seconds` / `after_seconds` | 3.5 / 1.0 | seconds of game before and after the play; at 0.35 speed, 4.5 s becomes about 13 s |
| `replays.styles` | ["wide"] | camera angles, used in turn: `wide` behind and above the player; also `eyes_slow`, first person (see `adapters/xonotic/camera_styles.py`). There is no angle in front of the player looking back at them |
| `tags.chain_gap_seconds` | 3.0 | kills by one player this close together make a double or triple kill; every kill and multi-kill is tagged in `tags.json` and `cut.json` |
| `slowmo.enabled` | true | show double and triple kills in slow motion, first person, inside their shot, once the local AI model confirms a kill can be seen in the frames |
| `slowmo.shot_bonus` / `rocketcam.shot_bonus` | 15 / 8 | added to a candidate shot's score when it holds a rendered slow-motion multi-kill or rocket cam, so those moments reach the cut |
| `slowmo.before_seconds` / `after_seconds` | 1.5 / 0.6 | slow motion starts this long before the first kill and ends this long after the last |
| `rocketcam.enabled` | true | show a rocket kill again from behind the rocket: the shot plays the kill first person, cuts `after_kill_seconds` (1.0) after it to the game's render of the camera riding behind the rocket from launch to impact, slowed down, then the shot carries on |
| `rocketcam.weapons` | ["rocket"] | weapons whose projectiles are followed |
| `rocketcam.count` | 3 | rocket cams in the cut |
| `rocketcam.scan_max` | 8 | rocket kills looked for in the demos (each demo is played once at speed to find them) |
| `rocketcam.min_flight_seconds` | 0.15 | shorter flights are skipped |
| `rocketcam.flight_video_seconds` | 3.0 | a flight is slowed to last about this long on screen, between `min_speed` 0.08 and `max_speed` 0.3 |
| `rocketcam.hold_video_seconds` | 2.0 | seconds the camera stays on the impact |
| `rocketcam.behind` / `above` | 120 / 22 | camera distance behind and above the rocket, in game units |
| `death_tail_seconds` | 1.5 | when the followed player dies within `merge_gap_seconds` of their last kill, the shot runs on to the death plus this |
| `rank_weights` | [3, 2, 1.5] | players are ranked by kills over the whole session; the shots of the 1st, 2nd and 3rd are scored this many times higher |
| `rank_shares` | [0.4, 0.3, 0.2] | the part of `target_seconds` kept for the 1st, 2nd and 3rd player's best shots before the rest goes to the best shots left, so the top fragger leads without being the only player in the cut |
| `order` | `"rank"` | `"rank"`: the top fragger's shots first, then the next player's, each in match order. `"match"`: match order |
| `require_camera_on_actor` | true | only show a moment if a camera was on the player who made it |
| `weights.<event type>` | see defaults | score per event type |
| `weights.multikill_level` | 1 | extra per level (TRIPLE, RAGE, MASSACRE, ...) |
| `weights.ended_spree_per_frag` | 0.5 | extra per frag of the spree the kill ended |
| `weights.camera_on_actor_bonus` | 1 | extra for a shot whose camera is on the actor |
| `seed` | 7 | same seed, same music and transitions |

AI director (all local, nothing sent to a cloud API):

| Key | Default | Meaning |
|---|---|---|
| `ai.enabled` | false | a local vision model looks at frames of each candidate shot and rescores it |
| `ai.host` | `http://127.0.0.1:11434` | the Ollama server; started with `ollama serve` if nothing answers |
| `ai.model` | `qwen3-vl:8b-instruct` | any Ollama vision model; pulled on first use |
| `ai.weight` | 1.0 | how much the visual score moves the rule score |
| `ai.max_candidates` | 24 | candidates shown to the model (the best by rule score) |
| `ai.frames_per_shot` | 3 | start, key moment, end |
| `ai.timeout_seconds` | 180 | per shot; a shot that times out keeps its rule score, halved |

## edit

| Key | Default | Meaning |
|---|---|---|
| `transition` | `mixed` | `mixed` (varied crossfades), `fade`, `dip` (to black), `cut` |
| `transition_seconds` | 0.6 | |
| `kill_overlay` | true | kill feed on screen as it happens |
| `camera_label` | true | followed player and camera in the corner |
| `intro_card` `intro_seconds` | true 3.5 | server, mode, map, date |
| `outro_scoreboard` `outro_seconds` | true 6 | top players and music credit |
| `music_credit` | true | |
| `encoder` | `auto` | auto = a working hardware encoder, else libx264; or name one |
| `quality` | `high` | `high` `medium` `draft` |
| `upscale.enabled` | true | sharpen the finished cut with Real-ESRGAN on the local GPU (~0.37 s per 720p frame on an M5) |
| `upscale.scale` `upscale.model` | 2 `realesr-animevideov3` | 2x/3x/4x; `realesrgan-x4plus` is sharper but ~40x slower |
| `upscale.keep_original` | true | also keep the cut as rendered, as `directors_cut_original.mp4` |
| `interpolate.enabled` `factor` `model` | false 2 `rife-v4.6` | RIFE invents in-between frames |

## export

| Key | Default | Meaning |
|---|---|---|
| `shot_sidecar_json` | true | `cut/shotNN.json` per shot |
| `mp4_metadata` | true | title and tags in the video's metadata |
| `chapters` | true | one chapter per shot |
| `events_jsonl` | true | |
| `otio` | true | OpenTimelineIO timeline |
| `keep_shot_files` | false | keep each shot as its own mp4 in `cut/` |

## adapters.xonotic

| Key | Default | Meaning |
|---|---|---|
| `game_dir` | `auto` | Xonotic folder; auto looks in ~/gamecine/games/Xonotic, /Applications/Xonotic, $GAMECINE_XONOTIC_DIR |
| `userdir` | `auto` | ~/gamecine/xonotic-userdir |
| `server_list_url` | xonotic.lifeisabug.com | public server list |
| `excluded_modes` | CTS RACE COOP | modes without fights |
| `name_prefix` | replay-cam | spectator names (replay-cam1, ...) |
| `capture_width` `capture_height` | 480 270 | window of the watching clients (they only record; the size does not affect the render) |
| `join_delay_seconds` | 30 | time to download the map and join before recording counts |
