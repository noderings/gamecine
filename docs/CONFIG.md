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
| `hold_seconds` | 12 | a camera stays on its player at least this long |

## render

| Key | Default | Meaning |
|---|---|---|
| `graphics` | `auto` | `low` `high` `ultra` `max`; auto = max with a GPU, high without |
| `width` `height` `fps` | 1920 1080 60 | output size and frame rate |
| `camera` | `chase` | `chase` (third person behind the player) or `eyes` (first person) |
| `chase_distance` `chase_height` | 110 36 | chase camera position |
| `motion_blur` | 0.3 | 0 turns it off |
| `hide_hud` | false | hide HUD and crosshair |
| `parallel` | `auto` | renders at once (auto: 3 in software, 1 on GPU) |

The `max` preset adds bounced light (global illumination), real-time
shadow maps, 4x MSAA, FXAA, HDR eye adaptation and post-processing.
DarkPlaces has no ray tracing; this is its closest equivalent.

## audio

| Key | Default | Meaning |
|---|---|---|
| `game_sound` | true | keep the game's sound |
| `game_volume` | 1.0 | |
| `music` | true | add a music bed |
| `music_track` | `random` | `random`, a title, a file name or a genre from music/tracks.json |
| `music_volume` | 0.45 | music volume without game sound |
| `music_volume_with_game` | 0.28 | music volume under game sound |
| `duck_music_under_game` | true | lower the music when the game is loud |

## director

| Key | Default | Meaning |
|---|---|---|
| `target_seconds` | 90 | length of the cut, without intro and outro |
| `pre_seconds` `post_seconds` | 4 3 | shown before and after each event |
| `merge_gap_seconds` | 2.5 | one player's events closer than this are one moment |
| `min_shot_seconds` `max_shot_seconds` | 5 10 | shot length limits (calm pacing) |
| `require_camera_on_actor` | true | only show a moment if a camera was on the player who made it |
| `weights.<event type>` | see defaults | score per event type |
| `weights.multikill_level` | 1 | extra per level (TRIPLE, RAGE, MASSACRE, ...) |
| `weights.ended_spree_per_frag` | 0.5 | extra per frag of the spree the kill ended |
| `weights.camera_on_actor_bonus` | 1 | extra for a shot whose camera is on the actor |
| `slowmo.enabled` | true | random slow motion on strong moments |
| `slowmo.chance` | 0.35 | chance per eligible shot |
| `slowmo.min_score` | 3 | eligible if the shot's best event scores at least this |
| `slowmo.factor` | 0.5 | speed (0.5 = half speed) |
| `slowmo.seconds` | 1.6 | length of the slowed part, around the peak |
| `slowmo.audio_pitch` | `keep` | `keep` (same pitch, slower) or `drop` (deeper, like tape) |
| `slowmo.seed` | 7 | same seed, same choices |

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
