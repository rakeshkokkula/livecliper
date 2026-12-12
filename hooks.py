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


def hook_from_segments(segments: list, spike_offset: float) -> str:
    """The line being said when chat exploded (or the closest one), as a hook of at most 8 words."""
    if not segments:
        return ""
    seg = min(segments, key=lambda s: 0 if s["start"] <= spike_offset <= s["end"]
              else min(abs(s["start"] - spike_offset), abs(s["end"] - spike_offset)))
    words = seg["text"].replace("\n", " ").split()
    if not words:
        return ""
    hook = " ".join(words[:8]).rstrip(".,;:")
    hook = hook[0].upper() + hook[1:]
    return hook + ("…" if len(words) > 8 else ("" if hook[-1] in "!?" else "."))


def write_hook(caption_text: str) -> str:
    """Write a first-line hook under 8 words from caption text ("" when the clip has no speech)."""
    if not caption_text.strip():
        return ""
    sentences = re.split(r'[.!?]+', caption_text)
    for s in sentences:
        s = s.strip()
        words = s.split()
        if 2 <= len(words) <= 8 and len(s) > 5:
            return s.capitalize().rstrip(".,;:") + "."
    words = caption_text.split()[:8]
    return " ".join(words).capitalize().rstrip(".,;:") + "."


def write_title_and_caption(hook: str, caption_text: str, index: int = 1):
    """Create title, caption and hashtags."""
    if not hook:
        return f"Clip {index}", "", ["#clips", "#livestream", "#highlights", "#shorts", "#reels", "#tiktok"]
    title = hook.upper() if len(hook) < 40 else hook[:37] + "..."
    caption = caption_text.strip().split("\n")[0][:150] or hook
    hashtags = ["#clips", "#livestream", "#highlights", "#shorts", "#reels", "#tiktok"]
    return title, caption, hashtags


def process_clips(clips_json: str, output_csv: str, captions_dir: str = ""):
    """Process all clips and write clips.csv."""
    import json
    with open(clips_json, "r") as f:
        clips = json.load(f)

    rows = []
    for n, clip in enumerate(clips, 1):
        # The cutter saves the Whisper transcript with each clip; an .srt next to the clip is a fallback.
        caption_text = clip.get("caption_text", "")
        if not caption_text:
            srt_path = clip["file"].rsplit("_final", 1)[0] + ".srt"
            if captions_dir and not os.path.exists(srt_path):
                srt_path = os.path.join(captions_dir, os.path.basename(srt_path))
            caption_text = read_captions(srt_path)
        hook = hook_from_segments(clip.get("segments", []), clip.get("spike_offset", 0)) or write_hook(caption_text)
        if not hook:
            print(f"[hooks] Clip {n} has no speech - title set to 'Clip {n}', hook left empty")
        title, caption, hashtags = write_title_and_caption(hook, caption_text, n)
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
