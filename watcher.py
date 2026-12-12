"""Record a Twitch stream with Streamlink."""
import subprocess
import sys


def record_stream(channel: str, output: str = "stream.ts",
                  retry: int = 30) -> str:
    """Record a Twitch stream until it goes live. Returns path to recording."""
    url = f"https://twitch.tv/{channel}"
    cmd = [
        "streamlink", url, "best",
        "-o", output,
        "--force",
        "--retry-streams", str(retry),
        "--stream-segment-threads", "1",
    ]
    print(f"[watcher] Recording: {url} -> {output}")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        print(f"[watcher] Streamlink exited {proc.returncode}", file=sys.stderr)
    return output


if __name__ == "__main__":
    ch = sys.argv[1] if len(sys.argv) > 1 else input("Twitch channel: ")
    record_stream(ch)
