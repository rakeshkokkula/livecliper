"""Connect to Twitch IRC anonymously and detect chat spikes."""
import random
import socket
import threading
import time
from typing import Callable, Optional


class ChatMonitor:
    def __init__(self, channel: str, config: dict):
        self.channel = channel.lower()
        self.multiplier = config["spike_multiplier"]
        self.window_sec = config["window_seconds"]
        self.spike_callback: Optional[Callable[[float], None]] = None
        self._messages: list[float] = []
        self._sock: Optional[socket.socket] = None
        self._running = False
        self._start_time: float = 0.0
        self._lock = threading.Lock()

    def on_spike(self, callback: Callable[[float], None]):
        self.spike_callback = callback

    def connect(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.connect(("irc.chat.twitch.tv", 6667))
        nick = f"justinfan{random.randint(10000, 99999)}"
        self._sock.send(f"NICK {nick}\n".encode())
        self._sock.send(f"JOIN #{self.channel}\n".encode())
        print(f"[chat] Connected as {nick} to #{self.channel}")

    def receive_loop(self):
        buf = b""
        while self._running:
            try:
                data = self._sock.recv(4096)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    text = line.decode("utf-8", errors="replace").strip()
                    if text.startswith("PING"):
                        self._sock.send(b"PONG :tmi.twitch.tv\r\n")
                        continue
                    if text.startswith(":"):
                        self._handle_message(text)
            except (ConnectionError, OSError):
                break
        self._running = False

    def _handle_message(self, text: str):
        now = time.time()
        with self._lock:
            self._messages.append(now)
        # Prune old messages older than 3 windows
        cutoff = now - self.window_sec * 3
        with self._lock:
            self._messages[:] = [t for t in self._messages if t > cutoff]
        # Check spike every ~5 messages
        if random.random() < 0.25:
            self._check_spikes()

    def _check_spikes(self):
        now = time.time()
        step = self.window_sec
        with self._lock:
            recent = list(self._messages)
        if len(recent) < 5:
            return
        # Rolling average of completed windows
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
            spike_elapsed = now - self._start_time
            print(f"[chat] SPIKE: {current} msgs/{self.window_sec}s "
                  f"(avg={avg:.1f}) at elapsed={spike_elapsed:.0f}s")
            if self.spike_callback:
                self.spike_callback(spike_elapsed)

    def start(self) -> threading.Thread:
        self._running = True
        self._start_time = time.time()
        self.connect()
        t = threading.Thread(target=self.receive_loop, daemon=True)
        t.start()
        return t

    def stop(self):
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass


if __name__ == "__main__":
    ch = sys.argv[1] if len(sys.argv) > 1 else input("Channel: ")
    cfg = {"spike_multiplier": 3, "window_seconds": 10}
    mon = ChatMonitor(ch, cfg)

    def on_spike(ts):
        print(f"  --> Spike at stream time {ts:.1f}s")

    mon.on_spike(on_spike)
    mon.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        mon.stop()
        print("[chat] Stopped")
