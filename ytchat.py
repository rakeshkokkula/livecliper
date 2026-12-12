"""YouTube chat via yt-dlp's `live_chat` download (works for live streams and for VOD chat replays)."""
import json
import shutil
import subprocess
import sys


def ytdlp_cmd() -> list[str]:
    """yt-dlp through the current Python, plus Node as the JS runtime when it is installed (YouTube needs one)."""
    cmd = [sys.executable, "-m", "yt_dlp"]
    if shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    return cmd


def chat_download_cmd(url: str, out_base: str) -> list[str]:
    """Command that writes <out_base>.live_chat.json (one JSON object per line)."""
    return ytdlp_cmd() + ["--skip-download", "--write-subs", "--sub-langs", "live_chat",
                          "--no-warnings", "-o", out_base, url]


def _text_renderer(action: dict):
    item = action.get("addChatItemAction", {}).get("item", {})
    for key in ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer"):
        if key in item:
            return item[key]
    return None


def parse_line(line: str) -> list[tuple[float | None, str]]:
    """Chat messages in one line of a live_chat.json file: (offset_seconds or None when live, text)."""
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return []
    replay = obj.get("replayChatItemAction")
    if replay:
        offset = int(replay.get("videoOffsetTimeMsec", 0)) / 1000
        actions = replay.get("actions", [])
    else:
        offset = None
        actions = obj.get("actions", []) or [obj]
    out = []
    for a in actions:
        r = _text_renderer(a)
        if r is None:
            continue
        runs = r.get("message", {}).get("runs", [])
        text = "".join(x.get("text", "") for x in runs)
        out.append((offset, text))
    return out
