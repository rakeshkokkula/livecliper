"""VOD mode: find chat spikes in a finished stream's chat replay, download only those moments, cut clips.

    python livecliper.py "https://www.youtube.com/watch?v=..." --vod --max-clips 3
"""
import json
import subprocess
import sys
import time
from pathlib import Path

from cutter import cut_clip
from hooks import process_clips
from ytchat import chat_download_cmd, parse_line, ytdlp_cmd


def load_chat(url: str, out_dir: Path) -> list[float]:
    """Download the chat replay and return each message's time in the video (seconds)."""
    base = out_dir / "chat"
    chat_file = out_dir / "chat.live_chat.json"
    if not chat_file.exists():
        print("[vod] Downloading chat replay (long streams take a few minutes)...")
        r = subprocess.run(chat_download_cmd(url, str(base)), capture_output=True, text=True)
        if not chat_file.exists():
            raise SystemExit(f"[vod] No chat replay for this video. yt-dlp said: {r.stderr[-400:]}")
    times = []
    with open(chat_file, encoding="utf-8") as f:
        for line in f:
            times += [t for t, _ in parse_line(line) if t is not None]
    times.sort()
    print(f"[vod] {len(times)} chat messages")
    return times


def find_spikes(times: list[float], window: int, multiplier: float, gap: float, max_clips: int,
                history: int = 6, min_msgs: int = 6) -> list[dict]:
    """Windows whose message count beats `multiplier` x the average of the previous `history` windows.
    The strongest spikes win; spikes closer than `gap` seconds to a stronger one are dropped."""
    if not times:
        return []
    n = int(times[-1] // window) + 1
    counts = [0] * n
    for t in times:
        counts[int(t // window)] += 1
    cands = []
    for i in range(history, n):
        avg = sum(counts[i - history:i]) / history
        if counts[i] >= min_msgs and counts[i] >= multiplier * max(avg, 1):
            cands.append({"time": i * window, "count": counts[i], "avg": round(avg, 1),
                          "ratio": counts[i] / max(avg, 1)})
    cands.sort(key=lambda c: (c["count"], c["ratio"]), reverse=True)
    picked = []
    for c in cands:
        if all(abs(c["time"] - p["time"]) >= gap for p in picked):
            picked.append(c)
        if len(picked) == max_clips:
            break
    return sorted(picked, key=lambda c: c["time"])


def download_section(url: str, start: float, end: float, out: Path, tries: int = 3) -> bool:
    """Download one part of the video. YouTube sometimes answers 403 on a fresh link, so retry."""
    for attempt in range(1, tries + 1):
        if _download_once(url, start, end, out):
            return True
        if attempt < tries:
            print(f"[vod] Retrying download ({attempt + 1}/{tries})...")
            time.sleep(3 * attempt)
    return False


def _download_once(url: str, start: float, end: float, out: Path) -> bool:
    out.unlink(missing_ok=True)
    cmd = ytdlp_cmd() + ["--no-warnings", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
                         "--merge-output-format", "mp4", "--download-sections", f"*{start:.1f}-{end:.1f}",
                         "--force-keyframes-at-cuts", "-o", str(out), url]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not out.exists():
        print(f"[vod] Download failed for {start:.0f}-{end:.0f}s: {r.stderr[-300:]}", file=sys.stderr)
        return False
    return True


def run_vod(url: str, config: dict, max_clips: int = 3):
    out_dir = Path(config["output_dir"])
    out_dir.mkdir(exist_ok=True)
    before, after = config["clip_before_seconds"], config["clip_after_seconds"]
    times = load_chat(url, out_dir)
    spikes = find_spikes(times, config["window_seconds"], config["spike_multiplier"],
                         gap=before + after, max_clips=max_clips)
    if not spikes:
        print("[vod] No chat spikes found. Try a lower spike_multiplier in config.json.")
        return []
    clips = []
    for i, s in enumerate(spikes, 1):
        h, m, sec = int(s["time"] // 3600), int(s["time"] % 3600 // 60), int(s["time"] % 60)
        print(f"\n[vod] Spike {i}: {s['count']} msgs in {config['window_seconds']}s (avg {s['avg']}) at {h}:{m:02d}:{sec:02d}")
        start = max(0.0, s["time"] - before)
        seg = out_dir / f"segment_{i:03d}.mp4"
        if not download_section(url, start, s["time"] + after, seg):
            continue
        r = cut_clip(str(seg), s["time"] - start, clip_before=before, clip_after=after,
                     output=str(out_dir / f"clip_{i:03d}.mp4"), whisper_model=config["whisper_model"],
                     whisper_language=config.get("whisper_language", "auto"), loudnorm=True)
        seg.unlink(missing_ok=True)
        if r:
            r.update({"start": start, "source_time": s["time"], "chat_count": s["count"], "chat_avg": s["avg"]})
            clips.append(r)
            print(f"[vod] Clip saved: {r['file']}")
    if clips:
        json_path = out_dir / "clips.json"
        json_path.write_text(json.dumps(clips, indent=2))
        process_clips(str(json_path), str(out_dir / "clips.csv"), str(out_dir))
        print(f"\n[vod] {len(clips)} clip(s) -> {out_dir / 'clips.csv'}")
    return clips
