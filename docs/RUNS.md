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

Lesson: an `--stage edit` rerun does not inherit the resolution the render was done at.
Pass the same `--set render.width=1280 --set render.height=720 --set render.fps=30` (or check `defaults.json`) or the upscale
runs on 4.5× as many pixels per second of video.
