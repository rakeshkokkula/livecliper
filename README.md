# livecliper

Record streams, detect chat spikes, and automatically cut viral clips — all running locally.

## What it does

1. **Watcher** — records the stream with streamlink/yt-dlp until you stop it
2. **Chat monitor** — connects to Twitch IRC or YouTube chat, counts messages per 10-second window, detects spikes (3x rolling average by default)
3. **Cutter** — cuts clips at spike times, crops to 9:16, runs Whisper for captions, burns subtitles, normalizes audio to -14 LUFS
4. **Hooks** — writes a first-line hook (<8 words), title, caption, hashtags per clip into `clips.csv`

## Install

You need **Python 3.10+** and **ffmpeg** (a full build with `loudnorm`) on your PATH. Or point to it with `FFMPEG_BIN` / `FFPROBE_BIN` (full paths) or `LIVECLIPER_FFMPEG_DIR` (a folder containing both).

```bash
git clone https://github.com/rakeshkokkula/livecliper.git
cd livecliper
pip install -r requirements.txt
```

This installs:
- `streamlink` for Twitch video
- `yt-dlp` for YouTube video and chat
- `openai-whisper` for local speech-to-text captions (runs on CPU; if it isn't installed, clips are cut without captions)

Everything runs on your own machine. No API keys needed.

## Usage

### Twitch

```bash
python livecliper.py CHANNEL_NAME
python livecliper.py CHANNEL_NAME --test 120   # record for 2 min, then stop
```

### YouTube VOD (a finished stream with chat replay)

```bash
python livecliper.py "https://www.youtube.com/watch?v=VIDEO_ID" --vod --max-clips 3
```

Downloads the chat replay, finds the moments where chat jumped (3x the recent average by default), downloads only those
minutes of video and cuts a clip for each. Needs [Node.js](https://nodejs.org) installed, which yt-dlp uses for YouTube.

### YouTube live

```bash
python livecliper.py https://youtube.com/watch?v=STREAM_ID --youtube
python livecliper.py https://youtube.com/watch?v=STREAM_ID --youtube --test 120
```

## Output

- `clips/stream.ts` — raw stream recording
- `clips/clip_001_final_norm.mp4` — each clip (9:16, captions burned in, loudness normalized)
- `clips/clips.csv` — hooks, titles, captions and hashtags per clip

## Config (`config.json`)

```json
{
  "spike_multiplier": 3,
  "window_seconds": 10,
  "clip_before_seconds": 20,
  "clip_after_seconds": 10,
  "whisper_model": "small",
  "whisper_language": "auto",
  "output_dir": "clips"
}
```

Whisper models: `tiny` (fastest), `base`, `small` (default), `medium`.

`whisper_language`: `auto` (default) detects the stream's language. Set it (e.g. `te`, `hi`, `en`) if detection picks the wrong one.

If a clip has no speech, its title is `Clip N` and the hook is left empty.

## Important

Only clip streamers who allow clipping. Always credit them and check their rules and platform terms before reposting.

## License

MIT, see [LICENSE](LICENSE).
