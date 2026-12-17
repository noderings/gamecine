# Running on a Mac (Apple Silicon)

The Mac renders on its GPU with the `max` graphics preset and encodes with
VideoToolbox, so a full 1080p60 cut takes minutes, not hours.

If Xonotic 0.8.6 is already in `/Applications/Xonotic`, `setup` uses it and skips the download.

Steps:

1. Install Rosetta 2 (Xonotic 0.8.6 is an Intel app):

   ```bash
   softwareupdate --install-rosetta --agree-to-license
   ```

2. Install ffmpeg. Use `ffmpeg-full`: Homebrew's plain `ffmpeg` is built without the
   `drawtext` filter that the cards and overlays need. gamecine finds the keg-only
   `ffmpeg-full` by itself; `doctor` says if drawtext is missing.

   ```bash
   brew install ffmpeg-full
   ```

3. Unpack the kit and download the game (1.2 GB, into `~/gamecine/games`):

   ```bash
   tar xzf gamecine-kit.tar.gz && cd gamecine && python3 -m gamecine setup
   ```

4. Check the machine:

   ```bash
   python3 -m gamecine doctor
   ```

   It should report the GPU, `graphics: max` and `h264_videotoolbox`.

5. Make a cut:

   ```bash
   python3 -m gamecine run
   ```

The game windows open while it watches and renders. Leave them alone; the
watching clients are spectators and never play. The result is written to
`~/gamecine/sessions/<session>/directors_cut.mp4`, with `report.html` beside it.

To run it from Claude on the Mac, start Claude Code in the unpacked
`gamecine` folder on the Mac itself. A session on another machine cannot
reach the Mac's GPU.

## Comparing on the Mac: GPU, 4K, lighting, AI

To compare what the Mac's GPU adds, re-render a match captured elsewhere:

1. Unpack the session bundle into `~/gamecine/sessions/`:

   ```bash
   mkdir -p ~/gamecine/sessions && tar xf xonotic-20261217-211528.tar -C ~/gamecine/sessions
   ```

2. Install the AI tools: the upscaler, the interpolator and, for the AI director, a local
   vision model run by Ollama (all on the Mac's GPU, no cloud API):

   ```bash
   brew install ollama && python3 -m gamecine setup --ai
   ```

3. Run all variants (expect 30 to 90 minutes; native 4K and the AI upscale take longest):

   ```bash
   python3 -m gamecine compare --session ~/gamecine/sessions/xonotic-20261217-211528
   ```

4. Open the page:

   ```bash
   open ~/gamecine/sessions/xonotic-20261217-211528/compare/index.html
   ```
