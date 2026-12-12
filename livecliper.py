#!/usr/bin/env python3
"""livecliper - Record streams, detect chat spikes, cut viral clips.

Usage:
    python livecliper.py CHANNEL [options]       # Twitch
    python livecliper.py --youtube URL [options]  # YouTube

Steps:
  1. Watcher records the stream until you stop it (Ctrl+C).
  2. Chat monitor reads chat anonymously and detects spike windows.
  3. Cutter cuts clips at spike times, crops to 9:16, runs Whisper
     for captions, burns subtitles, normalizes audio to -14 LUFS.
  4. Hooks writes a first-line hook (<8 words), title, caption,
     hashtags per clip into clips.csv.
"""
import argparse
import csv
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from watcher import record_stream
from hooks import process_clips


def load_config(path):
    defaults = {
        "spike_multiplier": 3,
        "window_seconds": 10,
        "clip_before_seconds": 20,
        "clip_after_seconds": 10,
        "aspect_ratio": "9:16",
        "whisper_model": "small",
        "whisper_language": "auto",
        "audio_sample_rate": 16000,
        "output_dir": "clips",
        "min_clip_duration": 15,
    }
    if os.path.exists(path):
        with open(path, "r") as f:
            defaults.update(json.load(f))
    return defaults


class TwitchMonitor:
    """Chat monitor for Twitch via IRC."""

    def __init__(self, channel, config):
        from chat_monitor import ChatMonitor
        self._mon = ChatMonitor(channel, config)
        self._thread = None

    def on_spike(self, cb):
        self._mon.on_spike(cb)

    def start(self):
        self._thread = self._mon.start()
        return self._thread

    def stop(self):
        self._mon.stop()


class YouTubeMonitor:
    """Chat monitor for YouTube livestreams.

    Tries yt-dlp to watch chat events. Falls back gracefully if unavailable.
    """

    def __init__(self, url, config):
        self.url = url
        self.config = config
        self.spike_callback = None
        self._messages = []
        self._running = False
        self._proc = None
        self._lock = threading.Lock()

    def on_spike(self, callback):
        self.spike_callback = callback

    def start(self):
        self._running = True
        cmd = [
            "yt-dlp", "--no-download", "--simulate",
            "--print", "chat.message",
            self.url,
        ]
        print(f"[yt-chat] Watching: {self.url}")
        try:
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1,
            )
        except Exception as e:
            print(f"[yt-chat] Cannot extract live chat ({e})", file=sys.stderr)
            print("[yt-chat] Will rely on stream activity detection instead.")
            self._running = False
            return None

        t = threading.Thread(target=self._reader, daemon=True)
        t.start()
        return t

    def _reader(self):
        buf = ""
        while self._running:
            line = self._proc.stdout.readline()
            if not line and self._proc.poll() is not None:
                break
            line = line.strip()
            if not line:
                continue
            ts = time.time()
            with self._lock:
                self._messages.append(ts)
            cutoff = ts - self.config["window_seconds"] * 4
            with self._lock:
                self._messages[:] = [t for t in self._messages if t > cutoff]
            if len(self._messages) >= 5:
                self._check_spikes()

    def _check_spikes(self):
        now = time.time()
        step = self.config["window_seconds"]
        with self._lock:
            recent = list(self._messages)
        if len(recent) < 5:
            return
        windows = []
        base = int(now // step) * step
        for offset in range(-6, 0):
            ws = base + offset * step
            count = sum(1 for t in recent if ws <= t < ws + step)
            windows.append(count)
        if not windows:
            return
        avg = sum(windows) / len(windows)
        cur = sum(1 for t in recent if base <= t < base + step)
        if avg > 0 and cur >= avg * self.config["spike_multiplier"] and cur > 5:
            print(f"[yt-chat] SPIKE: {cur} msgs/{step}s (avg={avg:.1f})")
            if self.spike_callback:
                self.spike_callback(base)

    def stop(self):
        self._running = False
        if self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(description="livecliper - stream clipper")
    parser.add_argument("target", help="Twitch channel name OR YouTube URL")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--test", type=int, default=0,
                        help="Run N seconds then exit (for testing)")
    parser.add_argument("--youtube", action="store_true",
                        help="Treat TARGET as a YouTube URL")
    args = parser.parse_args()

    config = load_config(args.config)
    out_dir = Path(config["output_dir"])
    out_dir.mkdir(exist_ok=True)

    clips = []
    seen = set()
    lock = threading.Lock()
    clip_count = 0

    def on_spike(stream_ts):
        nonlocal clip_count
        key = int(stream_ts)
        with lock:
            if key in seen:
                return
            seen.add(key)
            clip_count += 1
            idx = clip_count
            clip_path = out_dir / f"clip_{idx:03d}.mp4"
            print(f"\n[main] Spike at t={stream_ts:.0f}s -> clip #{idx}")
            from cutter import cut_clip
            result = cut_clip(
                str(out_dir / "stream.ts"),
                stream_ts,
                clip_before=config["clip_before_seconds"],
                clip_after=config["clip_after_seconds"],
                output=str(clip_path),
                whisper_model=config["whisper_model"],
                whisper_language=config.get("whisper_language", "auto"),
                loudnorm=True,
            )
            if result:
                with lock:
                    clips.append(result)
                print(f"[main] Clip saved: {result['file']}")

    if args.youtube:
        # YouTube mode
        url = args.target
        monitor = YouTubeMonitor(url, config)
        monitor.on_spike(on_spike)
        chat_thread = monitor.start()

        print(f"[main] Recording YouTube stream: {url}")
        stream_file = out_dir / "stream.ts"

        # Use yt-dlp to pipe stream to file
        proc = subprocess.Popen([
            "yt-dlp", "--allow-dynamic-mpd",
            "-f", "bestvideo+bestaudio/best",
            "--hls-use-mpegts",
            "-o", str(stream_file),
            url,
        ])

        def wait_proc():
            proc.wait()

        rec_thread = threading.Thread(target=wait_proc, daemon=True)
        rec_thread.start()

        # Wait for stream file to grow
        print("[main] Waiting for stream data...")
        retries = 0
        while not stream_file.exists() and retries < 30:
            time.sleep(1)
            retries += 1
        if stream_file.exists():
            size_kb = stream_file.stat().st_size // 1024
            print(f"[main] Stream started ({size_kb} KB)")
        else:
            print("[main] ERROR: Could not start recording.", file=sys.stderr)
            sys.exit(1)

        monitor_type = "YouTube"

    else:
        # Twitch mode (default)
        channel = args.target
        monitor = TwitchMonitor(channel, config)
        monitor.on_spike(on_spike)
        chat_thread = monitor.start()

        print(f"[main] Watching Twitch: {channel}")
        stream_file = out_dir / "stream.ts"

        def run_watch():
            record_stream(channel, str(stream_file))

        watch_thread = threading.Thread(target=run_watch, daemon=True)
        watch_thread.start()

        print("[main] Waiting for stream to go live...")
        retries = 0
        while not stream_file.exists() or stream_file.stat().st_size < 1_000_000:
            time.sleep(2)
            retries += 1
            if retries > 60:
                print("[main] Timeout waiting for stream.", file=sys.stderr)
                sys.exit(1)
        size_kb = stream_file.stat().st_size // 1024
        print(f"[main] Stream ready ({size_kb} KB)")
        monitor_type = "Twitch"

    print(f"[main] {monitor_type} monitor active. Clips dir: {out_dir.absolute()}")
    print("[main] Press Ctrl+C to stop.\n")

    def shutdown(signum=None, frame=None):
        print("\n[main] Shutting down...")
        if hasattr(monitor, 'stop'):
            monitor.stop()
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass
        if clips:
            json_path = out_dir / "clips.json"
            with open(json_path, "w") as f:
                json.dump(clips, f, indent=2)
            process_clips(str(json_path), str(out_dir / "clips.csv"), str(out_dir))
            print(f"[main] {len(clips)} clip(s) processed -> clips.csv")
        else:
            print("[main] No clips captured.")

    proc = None  # Only set in YouTube mode; Twitch uses record_stream directly

    def shutdown(signum=None, frame=None):
        print("\n[main] Shutting down...")
        if hasattr(monitor, 'stop'):
            monitor.stop()
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                pass
        if clips:
            json_path = out_dir / "clips.json"
            with open(json_path, "w") as f:
                json.dump(clips, f, indent=2)
            process_clips(str(json_path), str(out_dir / "clips.csv"), str(out_dir))
            print(f"[main] {len(clips)} clip(s) processed -> clips.csv")
        else:
            print("[main] No clips captured.")

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    try:
        deadline = time.time() + args.test if args.test else 0
        while True:
            status_parts = [f"[main] Running... {len(clips)} clip(s)"]
            if args.test:
                remaining = max(0, int(deadline - time.time()))
                status_parts.append(f"{remaining}s left")
            print(f"\r{' '.join(status_parts):60s}", end="", flush=True)
            time.sleep(1)
            if args.test and time.time() >= deadline:
                print(f"\n[main] Test done ({args.test}s). Stopping.")
                shutdown()
                break
    except KeyboardInterrupt:
        shutdown()


if __name__ == "__main__":
    main()
