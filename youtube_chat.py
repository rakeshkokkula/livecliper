"""Extract YouTube live chat messages in real-time.

Uses yt-dlp to stream chat events from a YouTube livestream URL.
Chat messages come as JSON events over WebSocket/HTTP.
"""
import json
import re
import subprocess
import sys
import time
from typing import Callable, Optional


class YouTubeChatMonitor:
    def __init__(self, url: str, config: dict):
        self.url = url
        self.multiplier = config["spike_multiplier"]
        self.window_sec = config["window_seconds"]
        self.spike_callback: Optional[Callable[[float], None]] = None
        self._messages: list[float] = []
        self._running = False
        self._proc = None
        self._lock = __import__("threading").Lock()

    def on_spike(self, callback: Callable[[float], None]):
        self.spike_callback = callback

    def start(self):
        """Start extracting chat messages via yt-dlp."""
        self._running = True

        # Use yt-dlp to dump chat messages as they arrive
        cmd = [
            "yt-dlp", "--no-download",
            "--print", "chat.message",
            "--chat-format", "json",
            self.url,
        ]

        try:
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1,
            )
        except Exception as e:
            print(f"[youtube-chat] Failed to start: {e}", file=sys.stderr)
            return

        print(f"[youtube-chat] Listening to chat: {self.url}")

        buf = ""
        while self._running:
            line = self._proc.stdout.readline()
            if not line and self._proc.poll() is not None:
                break
            line = line.strip()
            if not line:
                continue
            # Parse JSON chat event
            try:
                event = json.loads(line)
                msg_text = event.get("text", "") or event.get("content", "")
                timestamp = event.get("timestamp") or time.time()
                if isinstance(timestamp, (int, float)):
                    ts = float(timestamp)
                else:
                    ts = time.time()
                self._handle_message(ts, msg_text)
            except (json.JSONDecodeError, KeyError, TypeError):
                # Raw text message, not JSON
                self._handle_message(time.time(), line)

        print("[youtube-chat] Connection closed.")

    def _handle_message(self, ts: float, text: str):
        with self._lock:
            self._messages.append(ts)
        # Prune old messages
        cutoff = ts - self.window_sec * 4
        with self._lock:
            self._messages[:] = [t for t in self._messages if t > cutoff]
        # Check spike periodically
        if len(self._messages) >= 5 and abs(time.time() - ts) < 0.5:
            self._check_spikes()

    def _check_spikes(self):
        now = time.time()
        step = self.window_sec
        with self._lock:
            recent = list(self._messages)
        if len(recent) < 5:
            return
        windows = []
        base = int(now // step) * step
        for offset in range(-6, 0):
            ws = base + offset * step
            we = ws + step
            count = sum(1 for t in recent if ws <= t < we)
            windows.append(count)
        if not windows:
            return
        avg = sum(windows) / len(windows)
        cur_ws = base
        cur_we = cur_ws + step
        current = sum(1 for t in recent if cur_ws <= t < cur_we)
        if avg > 0 and current >= avg * self.multiplier and current > 5:
            spike_time = cur_ws
            print(f"[youtube-chat] SPIKE: {current} msgs/{self.window_sec}s "
                  f"(avg={avg:.1f}) at t={spike_time:.0f}")
            if self.spike_callback:
                self.spike_callback(spike_time)

    def stop(self):
        self._running = False
        if self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                pass


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: youtube_chat.py <youtube-livestream-url>")
        sys.exit(1)
    cfg = {"spike_multiplier": 3, "window_seconds": 10}
    mon = YouTubeChatMonitor(sys.argv[1], cfg)

    def on_spike(ts):
        print(f"  --> Spike at t={ts:.1f}s")

    mon.on_spike(on_spike)
    mon.start()
