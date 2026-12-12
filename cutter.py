"""Cut clips from recorded stream: 9:16 crop, Whisper captions, loudness normalize."""
import os
import subprocess
import sys
from pathlib import Path

FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "")
FFPROBE_BIN = os.environ.get("FFPROBE_BIN", "")

# Full FFmpeg (with libx264, loudnorm, sidechaincompress)
FULL_FFMPEG = os.path.join(os.path.expanduser("~"), ".local", "bin", "ffmpeg.exe")
FULL_FFPROBE = os.path.join(os.path.expanduser("~"), ".local", "bin", "ffprobe.exe")

# Optional fallback: a folder holding ffmpeg/ffprobe binaries (e.g. one bundled with Remotion)
FALLBACK_DIR = os.environ.get("LIVECLIPER_FFMPEG_DIR", "")


def _which(name: str) -> str:
    """Find executable, preferring full system build."""
    # 1. Environment override
    env_key = name.upper() + "_BIN"
    env_path = os.environ.get(env_key, "")
    if env_path and os.path.isfile(env_path):
        return env_path

    # 2. System PATH
    try:
        result = subprocess.run(
            [name, "-version"], capture_output=True, timeout=5
        )
        if result.returncode == 0:
            # Check it has our required filters
            out = subprocess.run([name, "-filters"], capture_output=True, text=True, timeout=5)
            if "loudnorm" in out.stdout:
                return name
    except Exception:
        pass

    # 3. Full home-build
    if name == "ffmpeg":
        full = FULL_FFMPEG
        probe = FULL_FFPROBE
    else:
        full = FULL_FFPROBE
        probe = FULL_FFMPEG

    if os.path.isfile(full):
        try:
            subprocess.run([full, "-version"], capture_output=True, timeout=3)
            return full
        except Exception:
            pass

    # 4. Optional fallback folder
    fb = os.path.join(FALLBACK_DIR, f"{name}.exe" if os.name == "nt" else name) if FALLBACK_DIR else ""
    if fb and os.path.isfile(fb):
        try:
            subprocess.run([fb, "-version"], capture_output=True, timeout=3)
            print(f"[cutter] Using bundled {name}: {fb}", file=sys.stderr)
            return fb
        except Exception:
            pass

    return name


FF = _which("ffmpeg")
FP = _which("ffprobe")
print(f"[cutter] Using ffmpeg: {FF}", file=sys.stderr)
print(f"[cutter] Using ffprobe: {FP}", file=sys.stderr)


def get_duration(path: str) -> float:
    cmd = [FP, "-v", "quiet", "-show_entries", "format=duration",
           "-of", "csv=p=0", path]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    return float(out.stdout.strip())


def cut_clip(stream_file: str, spike_time: float,
             clip_before: int = 20, clip_after: int = 10,
             output: str = "clip.mp4",
             whisper_model: str = "small",
             loudnorm: bool = True,
             whisper_language: str | None = None) -> dict | None:
    """Cut a 9:16 clip around spike_time with Whisper captions burned in."""
    # Work in absolute paths
    out_path = Path(output).resolve()
    stream_path = Path(stream_file).resolve()
    tmp_dir = out_path.parent
    audio_file = tmp_dir / (out_path.stem + "_audio.wav")
    srt_file = tmp_dir / (out_path.stem + "_captions.srt")
    final = tmp_dir / (out_path.stem + "_final.mp4")
    normalized = tmp_dir / (out_path.stem + "_norm.mp4")

    start = max(0.0, spike_time - clip_before)
    duration = clip_before + clip_after

    # Step 1: Cut video to 9:16, preserving original audio
    crop = "crop=ih*9/16:ih"
    cmd = [
        FF, "-ss", str(start), "-i", str(stream_path),
        "-t", str(duration),
        "-vf", crop,
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "copy", str(out_path), "-y"
    ]
    print(f"[cutter] Cutting {start:.1f}s-{start+duration:.1f}s -> {out_path.name}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"[cutter] FFmpeg error: {result.stderr[:300]}", file=sys.stderr)
        return None

    # Step 2: Extract audio for Whisper (only if present)
    has_audio = False
    audio_check = subprocess.run(
        [FP, "-v", "quiet", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(out_path)],
        capture_output=True, text=True, timeout=5
    )
    if audio_check.stdout.strip():
        has_audio = True
        subprocess.run([
            FF, "-i", str(out_path), "-vn",
            "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
            str(audio_file), "-y"
        ], capture_output=True)

    # Step 3: Whisper transcription
    caption_text = ""
    timed = []
    if has_audio:
        try:
            import whisper
            print("[cutter] Loading whisper model...")
            model = whisper.load_model(whisper_model)
            # None / "auto" lets Whisper detect the stream's language (Telugu, Hindi, English...)
            lang = None if not whisper_language or whisper_language == "auto" else whisper_language
            res = model.transcribe(str(audio_file), language=lang, fp16=False)
            segments = [s for s in res["segments"] if s["text"].strip()]
            caption_text = " ".join(s["text"].strip() for s in segments)
            timed = [{"start": round(s["start"], 2), "end": round(s["end"], 2), "text": s["text"].strip()} for s in segments]
            if segments:
                _write_srt(str(srt_file), segments)
            print(f"[cutter] Whisper done ({res.get('language', '?')}): {len(segments)} segments")
            if not segments:
                print("[cutter] No speech found in this clip - it will have no captions", file=sys.stderr)
        except ImportError:
            print("[cutter] whisper not installed — skipping captions", file=sys.stderr)
        finally:
            if audio_file.exists():
                audio_file.unlink(missing_ok=True)

    # Step 4: Burn captions into video.
    # Run ffmpeg inside the clip folder and pass the .srt by name: a full Windows path (E:\\...)
    # breaks the subtitles filter because of the drive-letter colon.
    burned = False
    if srt_file.exists():
        vf = (f"subtitles={srt_file.name}"
              f":force_style='FontName=Arial,FontSize=20,"
              f"PrimaryColour=&H00FFFFFF,BorderStyle=3,"
              f"Outline=1,Shadow=0,MarginV=30'")
        r = subprocess.run([FF, "-i", out_path.name, "-vf", vf, "-c:a", "copy", final.name, "-y"],
                           capture_output=True, text=True, cwd=str(tmp_dir))
        burned = r.returncode == 0 and final.exists() and final.stat().st_size > 0
        if not burned:
            print(f"[cutter] Could not burn captions, keeping the clip without them: {r.stderr[-300:]}", file=sys.stderr)
    if not burned:
        subprocess.run([FF, "-i", str(out_path), "-c", "copy", str(final), "-y"], capture_output=True)
    out_path.unlink(missing_ok=True)
    srt_file.unlink(missing_ok=True)

    # Step 5: Loudness normalize (EBU R128 two-pass) if requested and audio exists
    if loudnorm and has_audio:
        wav_norm = tmp_dir / (final.stem + "_norm.wav")
        norm_cmd = [
            FF, "-i", str(final),
            "-af", "loudnorm=I=-14:TP=-1:LRA=11",
            "-c:a", "pcm_s16le",
            str(wav_norm), "-y"
        ]
        norm_result = subprocess.run(norm_cmd, capture_output=True, text=True)
        if norm_result.returncode == 0 and wav_norm.exists():
            subprocess.run([
                FF, "-i", str(final), "-i", str(wav_norm),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "128k",
                str(normalized), "-y"
            ], capture_output=True)
            if normalized.exists() and normalized.stat().st_size > 0:
                wav_norm.unlink(missing_ok=True)
                final.unlink(missing_ok=True)
                final = normalized
            else:
                normalized.unlink(missing_ok=True)
                subprocess.run([
                    FF, "-i", str(final),
                    "-af", "loudnorm=I=-14:TP=-1:LRA=11",
                    "-c:v", "copy", str(normalized), "-y"
                ], capture_output=True)
                if not normalized.exists():
                    final = tmp_dir / (final.stem.replace("_norm", "") + "_final.mp4")
        else:
            print(f"[cutter] Loudnorm step 1 failed ({norm_result.returncode}), skipping normalization",
                  file=sys.stderr)

    return {
        "start": start,
        "duration": duration,
        "file": str(final),
        "spike_time": spike_time,
        "caption_text": caption_text,
        "segments": timed,
        "spike_offset": spike_time - start,
    }


def _write_srt(path: str, segments: list):
    with open(path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments):
            f.write(f"{i+1}\n")
            f.write(f"{_ts(seg['start'])} --> {_ts(seg['end'])}\n")
            f.write(f"{seg['text'].strip()}\n\n")


def _ts(s: float) -> str:
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = int(s % 60)
    ms = int((s % 1) * 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: cutter.py <stream.ts> <spike_timestamp>")
        sys.exit(1)
    cut_clip(sys.argv[1], float(sys.argv[2]))
