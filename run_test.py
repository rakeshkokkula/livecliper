"""Quick test: record a few seconds of stream and verify the pipeline."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, ".")
from watcher import record_stream
from chat_monitor import ChatMonitor
from cutter import cut_clip
from hooks import process_clips


def main():
    config = {
        "spike_multiplier": 3,
        "window_seconds": 10,
        "clip_before_seconds": 5,
        "clip_after_seconds": 5,
        "whisper_model": "tiny",
        "output_dir": "test_clips",
    }
    out = Path("test_clips")
    out.mkdir(exist_ok=True)

    clips = []

    def on_spike(ts):
        print(f"  [test] spike at {ts:.0f}s")
        r = cut_clip(str(out / "stream.ts"), ts, 3, 5, str(out / "test_clip.mp4"))
        if r:
            clips.append(r)
            print(f"  [test] clip saved: {r['file']}")

    # Record for 15 seconds as a test stream source
    print("[test] Recording 15s demo stream...")
    stream_file = out / "stream.ts"
    proc = subprocess.run([
        "streamlink", "https://twitch.tv/teststreams", "best",
        "-o", str(stream_file), "--retry-streams", "5",
        "--stream-segment-threads", "1",
    ], capture_output=True, timeout=30)
    print(f"[test] streamlink exited {proc.returncode}")
    if not stream_file.exists() or stream_file.stat().st_size < 100_000:
        print("[test] No stream file — skipping real pipeline test.")
        print("[test] All modules compiled OK. To use livecliper:")
        print("  python livecliper.py CHANNEL_NAME")
        return

    # Manually inject fake spikes
    duration = 15
    for t in [4, 9, 14]:
        time.sleep(0.5)
        on_spike(t)

    if clips:
        with open(out / "clips.json", "w") as f:
            json.dump(clips, f, indent=2)
        process_clips(str(out / "clips.json"), str(out / "clips.csv"), str(out))
        print(f"\n[test] Done! {len(clips)} clip(s) in {out}/")
    else:
        print("[test] No clips generated.")


if __name__ == "__main__":
    main()
