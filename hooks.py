"""Generate hooks, titles, captions and hashtags from clip audio."""
import csv
import os
import re


def read_captions(srt_path: str) -> str:
    """Read an SRT file and return plain text."""
    if not os.path.exists(srt_path):
        return ""
    with open(srt_path, "r", encoding="utf-8") as f:
        content = f.read()
    text = re.sub(r'\d+\n', '', content)
    text = re.sub(
        r'\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}', '', text
    )
    return text.strip()


def write_hook(caption_text: str) -> str:
    """Write a first-line hook under 8 words from caption text."""
    sentences = re.split(r'[.!?]+', caption_text)
    for s in sentences:
        s = s.strip()
        words = s.split()
        if 2 <= len(words) <= 8 and len(s) > 5:
            return s.capitalize().rstrip(".,;:") + "."
    words = caption_text.split()[:8]
    return " ".join(words).capitalize().rstrip(".,;:") + "."


def write_title_and_caption(hook: str, caption_text: str):
    """Create title, caption and hashtags."""
    title = hook.upper() if len(hook) < 40 else hook[:37] + "..."
    caption_lines = caption_text.split("\n")
    caption = caption_lines[0][:150] if caption_lines else hook
    hashtags = ["#clips", "#livestream", "#highlights", "#shorts", "#reels", "#tiktok"]
    return title, caption, hashtags


def process_clips(clips_json: str, output_csv: str, captions_dir: str = ""):
    """Process all clips and write clips.csv."""
    import json
    with open(clips_json, "r") as f:
        clips = json.load(f)

    rows = []
    for clip in clips:
        # Look for SRT next to the final mp4
        srt_path = clip["file"].replace("_final.mp4", ".srt")
        if captions_dir and not os.path.exists(srt_path):
            srt_path = os.path.join(captions_dir, os.path.basename(clip["file"]).replace("_final.mp4", ".srt"))
        caption_text = read_captions(srt_path)
        hook = write_hook(caption_text)
        title, caption, hashtags = write_title_and_caption(hook, caption_text)
        rows.append({
            "clip": clip["file"],
            "start": round(clip["start"], 1),
            "duration": round(clip["duration"], 1),
            "hook": hook,
            "title": title,
            "caption": caption,
            "hashtags": ",".join(hashtags),
        })

    with open(output_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "clip", "start", "duration", "hook", "title", "caption", "hashtags"
        ])
        w.writeheader()
        w.writerows(rows)

    print(f"[hooks] Wrote {len(rows)} entries to {output_csv}")
    return rows
