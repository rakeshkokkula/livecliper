"""Record a Twitch stream with Streamlink."""
import subprocess
import sys


def start_record(channel: str, output: str = "stream.ts", retry: int = 30) -> subprocess.Popen:
    """Start recording a Twitch channel (waits for it to go live). Returns the process so it can be stopped."""
    url = f"https://twitch.tv/{channel}"
    cmd = [
        sys.executable, "-m", "streamlink", url, "best",
        "-o", output,
        "--force",
        "--retry-streams", str(retry),
        "--stream-segment-threads", "1",
    ]
    print(f"[watcher] Recording: {url} -> {output}")
    return subprocess.Popen(cmd)


def record_stream(channel: str, output: str = "stream.ts", retry: int = 30) -> str:
    """Record until the stream ends. Returns path to recording."""
    proc = start_record(channel, output, retry)
    if proc.wait() != 0:
        print(f"[watcher] Streamlink exited {proc.returncode}", file=sys.stderr)
    return output


if __name__ == "__main__":
    ch = sys.argv[1] if len(sys.argv) > 1 else input("Twitch channel: ")
    record_stream(ch)
