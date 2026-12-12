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

from watcher import start_record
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


def stop_tree(proc):
    """Stop a process and its children (yt-dlp starts ffmpeg; on Windows terminate() leaves ffmpeg running)."""
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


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
    """Chat monitor for YouTube live streams: yt-dlp writes the live chat to a file and we follow it."""

    def __init__(self, url, config):
        self.url = url
        self.config = config
        self.spike_callback = None
        self._messages = []
        self._running = False
        self._proc = None
        self._lock = threading.Lock()
        self._start = 0.0
        self._last_spike = -1e9

    def on_spike(self, callback):
        self.spike_callback = callback

    def start(self):
        from ytchat import chat_download_cmd
        out_dir = Path(self.config["output_dir"])
        self._chat_file = out_dir / "livechat.live_chat.json"
        self._chat_file.unlink(missing_ok=True)
        self._chat_file.with_name(self._chat_file.name + ".part").unlink(missing_ok=True)
        self._running = True
        self._start = time.time()
        self._proc = subprocess.Popen(chat_download_cmd(self.url, str(out_dir / "livechat")),
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"[yt-chat] Watching chat: {self.url}")
        t = threading.Thread(target=self._reader, daemon=True)
        t.start()
        return t

    def _reader(self):
        from ytchat import parse_line
        # yt-dlp writes the chat to a .part file while the stream is live
        part = self._chat_file.with_name(self._chat_file.name + ".part")
        waited = 0.0
        while self._running and not (self._chat_file.exists() or part.exists()):
            if self._proc.poll() is not None or waited > 60:
                print("[yt-chat] No live chat found for this stream (chat may be off). No spikes can be detected.",
                      file=sys.stderr)
                return
            time.sleep(0.5)
            waited += 0.5
        if not self._running:
            return
        path = part if part.exists() else self._chat_file
        with open(path, encoding="utf-8") as f:
            while self._running:
                line = f.readline()
                if not line:
                    time.sleep(0.3)
                    continue
                n = len(parse_line(line))
                if not n:
                    continue
                now = time.time()
                step = self.config["window_seconds"]
                with self._lock:
                    self._messages += [now] * n
                    self._messages[:] = [t for t in self._messages if t > now - step * 7]
                self._check_spikes(now)

    def _check_spikes(self, now):
        step = self.config["window_seconds"]
        with self._lock:
            recent = list(self._messages)
        cur = sum(1 for t in recent if t > now - step)
        prev = [sum(1 for t in recent if now - step * (k + 1) < t <= now - step * k) for k in range(1, 7)]
        avg = sum(prev) / len(prev)
        if cur > 5 and cur >= self.config["spike_multiplier"] * max(avg, 1) and now - self._last_spike > step * 3:
            self._last_spike = now
            elapsed = now - self._start          # seconds into our recording, like the Twitch monitor
            print(f"[yt-chat] SPIKE: {cur} msgs/{step}s (avg={avg:.1f}) at {elapsed:.0f}s")
            if self.spike_callback:
                self.spike_callback(elapsed)

    def stop(self):
        self._running = False
        stop_tree(self._proc)


def main():
    parser = argparse.ArgumentParser(description="livecliper - stream clipper")
    parser.add_argument("target", help="Twitch channel name OR YouTube URL")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--test", type=int, default=0,
                        help="Run N seconds then exit (for testing)")
    parser.add_argument("--youtube", action="store_true",
                        help="Treat TARGET as a YouTube URL")
    parser.add_argument("--vod", action="store_true",
                        help="TARGET is a finished stream (YouTube VOD with chat replay): clip its chat spikes")
    parser.add_argument("--max-clips", type=int, default=3, help="VOD mode: how many clips to make")
    args = parser.parse_args()

    config = load_config(args.config)
    out_dir = Path(config["output_dir"])
    out_dir.mkdir(exist_ok=True)

    if args.vod:
        from vod import run_vod
        run_vod(args.target, config, max_clips=args.max_clips)
        return

    proc = None  # recording process (YouTube live mode); Twitch records in its own thread
    # Twitch records MPEG-TS; YouTube live needs separate video+audio merged, so it records a growing MKV
    stream_path = out_dir / ("stream.mkv" if args.youtube else "stream.ts")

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
                str(stream_path),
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
        stream_file = stream_path
        stream_file.unlink(missing_ok=True)

        # Use yt-dlp to pipe stream to file
        from ytchat import ytdlp_cmd
        proc = subprocess.Popen(ytdlp_cmd() + [
            "--allow-dynamic-mpd",
            # live YouTube has separate video and audio: merge into an MKV that ffmpeg can cut while it grows
            "-f", "bv*[height<=1080]+ba/b",
            "--merge-output-format", "mkv", "--no-part",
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
            monitor.stop()
            stop_tree(proc)
            sys.exit(1)

        monitor_type = "YouTube"

    else:
        # Twitch mode (default)
        channel = args.target
        monitor = TwitchMonitor(channel, config)
        monitor.on_spike(on_spike)
        chat_thread = monitor.start()

        print(f"[main] Watching Twitch: {channel}")
        stream_file = stream_path
        proc = start_record(channel, str(stream_file))   # stopped with the rest on shutdown

        print("[main] Waiting for stream to go live...")
        retries = 0
        while not stream_file.exists() or stream_file.stat().st_size < 1_000_000:
            time.sleep(2)
            retries += 1
            if retries > 60:
                print("[main] Timeout waiting for stream.", file=sys.stderr)
                monitor.stop()
                stop_tree(proc)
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
        stop_tree(proc)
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
