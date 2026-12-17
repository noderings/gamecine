# Research: an automated director's-cut pipeline across games

Summary of web research (2026-12-17). Claims marked *(unverified)* were not
checked against a source.

## Prior art

- **Commercial clippers.**
  - Allstar renders clips in the cloud from game data and demos (CS2,
    Dota 2, LoL, Fortnite). https://eklipse.gg/compare/allstar-alternatives/ ,
    https://help.allstar.gg/hc/en-us/articles/17552790931735-CS2-FAQ
  - Eklipse cuts a fixed window around each detected kill-feed entry.
    https://eklipse.gg/use-case/valorant-highlight-clipper
  - Overwolf's Game Events Provider gives live per-game events (CS2
    `kill_feed`). https://dev.overwolf.com/ow-native/live-game-data-gep/supported-games/counter-strike-2
- **Source HLTV/GOTV autodirector** (`hltvdirector.cpp`).
  https://swarm.workshop.perforce.com/files/guest/knut_wikstrom/ValveSDKCodedlls/hltvdirector.cpp
  - It uses the broadcast delay as lookahead and searches 2, 4, 6 and 8 s
    windows for the highest-priority event.
  - It has a minimum shot length, ranks players every 0.5 s, and uses
    chase, in-eye and fixed cameras.
- **Dota 2** has a "Directed Camera" that follows the action.
  https://pcgamer.com/dota-2s-replay-tools-detailed-commentaries-recommendations-and-player-cams-incoming
- **Papers.**
  - Song 2016, CNN esports highlights: https://arxiv.org/abs/1611.08780
  - Fu et al. 2017, highlights from audience chat: https://aclanthology.org/D17-1102/
  - Ringer et al. 2022, Autohighlight: https://eprints.whiterose.ac.uk/186731/1/Highlight_Journal_MLwA_2_.pdf
  - Joo et al. 2022, automatic spectating: https://techxplore.com/news/2022-11-intelligent-esports.html
  - Galvane et al. 2015, continuity editing as optimisation: https://ojs.aaai.org/index.php/AAAI/article/view/9288

## Event extraction per game

| Game | Source |
|---|---|
| CS2 | demoinfocs-golang https://github.com/markus-wa/demoinfocs-golang , awpy / demoparser2 https://github.com/pnxenopoulos/awpy |
| Dota 2 | clarity https://github.com/skadistats/clarity , manta https://github.com/dotabuff/manta |
| Rocket League | boxcars https://docs.rs/boxcars , subtr-actor https://github.com/blastorg/subtr-actor |
| LoL | Match-v5 timeline (CHAMPION_KILL, ELITE_MONSTER_KILL) https://gist.github.com/RiotTuxedo/758ee4d88693b768a880ece93cd78663 |
| Valorant | no personal API keys; production key + RSO opt-in https://support-developer.riotgames.com/hc/en-us/articles/22698769097107-VALORANT , otherwise kill-feed OCR |
| Xonotic / Quake | console log (this pipeline); demo format only in the DarkPlaces source https://github.com/DarkPlacesEngine/darkplaces |
| Minecraft | server plugin events, e.g. PlayerDeathEvent *(unverified)* |

When there is no parser, read the kill feed from the image:
- OCR, e.g. montage_maker https://github.com/rlmsinclair/montage_maker
- template matching, e.g. EZClips https://github.com/corp14x3/EZClips
- audio peaks can serve as a second signal.

## Rendering per game

- **CS2: HLAE / advancedfx.**
  - Camera paths (`mirv_campath`), separate streams with depth for depth of
    field, and frame sampling for motion blur.
  - True slow motion via `demo_timescale` plus fixed-fps capture.
  - https://github.com/advancedfx/advancedfx , https://wiki.sourceruns.org/wiki/HLAE
- **LoL:** Replay API (camera and time control), League Director.
  https://developer.riotgames.com/replay-apis.html
- **Valorant:** replays since patch 11.06 (0.1x to 8x speed, free camera),
  no API. https://www.thespike.gg/valorant/news/valorant-patch-11-06-replays-are-finally-here/6741
- **Minecraft:** Replay Mod renders offline with keyframes and true slow
  motion (https://www.replaymod.com/docs/); Flashback has entity tracking.
- **Games without a renderer:** OBS with obs-websocket `SaveReplayBuffer`.
- **True slow motion versus interpolation.**
  - Offline renderers (DarkPlaces capturedemo, HLAE, Replay Mod) give true
    slow motion.
  - Real-time capture needs a high fps (120 for 0.5x at 60) or frame
    interpolation (RIFE, minterpolate), which leaves artifacts on the HUD.

## Timeline and metadata standards

- **OpenTimelineIO** as the canonical edit decision list; only `.otio` is
  lossless. https://opentimelineio.readthedocs.io/en/latest/tutorials/feature-matrix.html
- **MP4 chapters** via ffmetadata with `TIMEBASE=1/1000` (done in this pipeline).
- **GRID esports data:** JSONL with actor-action-target names such as
  `player-killed-player`. https://grid.helpjuice.com/2341058
- **PandaScore:** separate events and frames feeds.
  https://developers.pandascore.co/docs/websockets-overview

## Recommended architecture

1. Discover/spectate
2. Ingest (demo, replay or video plus game time)
3. Extract (adapter: normalized events as JSONL)
4. Enrich (multikills, sprees, clutches, trades)
5. Score windows
6. Direct (camera per window)
7. Render (fixed fps per camera or speed segment)
8. Assemble (OTIO timeline, then ffmpeg)
9. Post (music, loudness, chapters, metadata)

**Adapter interface per game:**
- `capabilities()`: true slow motion, free camera, POV switch, offline render, parser
- `discover()`, `record()`
- `extract_events(source) -> Event[]`
- `list_cameras(t)`
- `render(segment, camera, speed, fps)`
- `clock_map()`: tick to demo time to video time

**Event fields:**
- `event_id`, `game`, `match_id`, `round`
- `t_game`, `t_media`, `tick`
- `type` (actor-action-target)
- `actor{id,name,team}`, `target`, `assisters[]`, `weapon`, `headshot`
- `position`, `tags[]`
- `confidence`, `source` (parser, api, ocr, audio), `raw`

**Director rules:**
- Offline lookahead: cut to the actor 2 to 4 s before the event.
- Shots of at least 2 to 3 s and at most about 8 s.
- Hysteresis: switch only when the new target is clearly better.
- No cuts in the middle of a fight.
- Slow motion only on the top events (0.25x to 0.5x, ramped).
- Pick the sequence with a cost-based optimiser (e.g. Viterbi), not greedily.

## Legal and terms-of-service notes

- **Valve:** videos are allowed, monetized ones included; third-party music
  needs its own licence. https://steamcommunity.com/discussions/forum/12/620713633855295080
- **Riot:** ad revenue is allowed; paywalled or commercial products are not.
  Use the Creator-Safe music list. https://www.riotgames.com/en/legal
- **Mojang:** monetized videos are allowed; brand promotion is not.
  https://www.minecraft.net/en-us/article/commercial-usage-guidelines-updated
- **Anti-cheat:** avoid memory-reading tools under anti-cheat (Vanguard etc.).
- **Public servers:** follow server rules, show names only as they appear in
  game, and honour removal requests.
- **Music:** keep licence records against Content ID claims. This pipeline
  uses Kevin MacLeod tracks under CC BY 4.0 and puts the credit in every
  video.
