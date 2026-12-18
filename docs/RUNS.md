# Run log

Timings from real runs on an Apple M5 MacBook (16 GB). All AI runs locally (Ollama, Real-ESRGAN on the GPU).

## 1-hour capture to 3-minute cut (2026-12-18)

Server: Jeff & Julius Resurrection Server (`37.59.57.60:26015`, DM), 4 cameras, one server for the whole hour.
Result: 560 events, 386 kills. Top fraggers: Blackie 135, Denjoyzer 109, para 68.

| Stage | Time | Notes |
|---|---|---|
| Capture | 60 min | 4 demo cameras, 12,708 s of recorded footage |
| Plan + render | 11 min | 24 windows, 876 s of the 12,708 s (7%) at 720p30 |
| Edit (AI director) | 4–5 min | qwen3-vl:8b checks each candidate shot |
| Real-ESRGAN upscale, 720p30 → 1440p | 38 min | 214–218 s cut, about 0.37 s per frame |
| Real-ESRGAN upscale, 1080p60 → 4K | 4 h 40 min | 174 s cut; edit-only rerun used the 1080p60 defaults |

End to end at 720p30: about 1 h 55 min for 3 minutes of finished 1440p video.

Fixed since: the edit stage now probes the rendered clips and edits at their size and
frame rate, whatever the config says (it logs when the two differ). A rerun of
`--stage edit` on this session now edits at 720p30 and upscales to 1440p in about 38 min.

## 2026-12-18: rocket cam + slow-mo multi-kills, 4K (Apple M5)

10 min capture on 37.59.57.60:26015 (4 cameras, 5 players), render 1920x1080 30 fps, local AI on, Real-ESRGAN x2.

| step | time |
|---|---|
| capture | 10 min |
| sync + rocket scans (3 of 7 rocket kills had a flight) | 4.5 min |
| render 16 windows | 6.5 min |
| edit (AI tag checks, 5 shots, 2 slow-mo double kills, 1 rocket cam) | 3 min |
| Real-ESRGAN 1080p to 4K, 122 s of video (3660 frames, ~75 frames/min) | 49 min |
| total | ~73 min |
