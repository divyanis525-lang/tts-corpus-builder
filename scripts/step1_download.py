"""
scripts/step1_download.py
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
Step 1: Reads playlist URLs from playlists/<domain>.txt files,
downloads transcripts using youtube-transcript-api (preferred)
or yt-dlp as fallback, and saves each video as:
  transcripts/<domain>/<video_id>.txt       â€” raw transcript text
  transcripts/<domain>/<video_id>.meta.json â€” {title, channel, url, video_id}
"""

import os
import json
import sys
from pathlib import Path
from tqdm import tqdm

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from utils.config_loader import load_config

ROOT = Path(__file__).parent.parent
PLAYLISTS_DIR = ROOT / "playlists"
TRANSCRIPTS_DIR = ROOT / "transcripts"


def get_playlist_entries(playlist_url: str) -> list[dict]:
    """
    Extract video IDs, titles, and channel names from a YouTube playlist or video URL.
    Returns list of {id, title, channel, url}.
    """
    import subprocess
    try:
        result = subprocess.run(
            ["yt-dlp", "--flat-playlist", "-J", playlist_url],
            capture_output=True, text=True, encoding="utf-8"
        )
    except FileNotFoundError:
        print(f"    [X] yt-dlp executable not found. Please install: pip install yt-dlp")
        return []

    if result.returncode != 0:
        print(f"    [X] yt-dlp failed for {playlist_url}: {result.stderr[:200]}")
        return []

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        print(f"    [X] Failed to parse yt-dlp output for {playlist_url}")
        return []

    entries = []
    # If single video, yt-dlp returns top-level object
    raw_entries = data.get("entries")
    if raw_entries is None and data.get("id"):
        raw_entries = [data]

    for entry in (raw_entries or []):
        vid_id = entry.get("id")
        if not vid_id:
            continue
        entries.append({
            "video_id": vid_id,
            "title": entry.get("title", ""),
            "channel": entry.get("channel", entry.get("uploader", "")),
            "url": f"https://www.youtube.com/watch?v={vid_id}",
            "playlist_url": playlist_url,
        })
    return entries


def fetch_transcript_api(video_id: str, language: str) -> str | None:
    """Try youtube-transcript-api first (faster, no yt-dlp needed for transcript)."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        lang_prefs = [language, "hi", "en"] if language not in ["hi", "en"] else [language, "en"]
        transcript = YouTubeTranscriptApi.get_transcript(video_id, languages=lang_prefs)
        return " ".join([t["text"] for t in transcript])
    except Exception:
        return None


def fetch_transcript_ytdlp(video_id: str) -> str | None:
    """Fallback: use yt-dlp to download subtitle/auto-caption as .vtt and parse it."""
    import subprocess, tempfile, re as re2

    with tempfile.TemporaryDirectory() as tmpdir:
        url = f"https://www.youtube.com/watch?v={video_id}"
        result = subprocess.run(
            ["yt-dlp", "--write-sub", "--write-auto-sub",
             "--skip-download", "--sub-format", "vtt",
             "-o", os.path.join(tmpdir, "%(id)s.%(ext)s"), url],
            capture_output=True, text=True, encoding="utf-8"
        )
        vtt_files = list(Path(tmpdir).glob("*.vtt"))
        if not vtt_files:
            return None
        raw = vtt_files[0].read_text(encoding="utf-8")
        lines = raw.splitlines()
        text_lines = []
        prev = ""
        for line in lines:
            line = line.strip()
            if not line or line.startswith("WEBVTT") or re2.match(r"^\d{2}:\d{2}", line):
                continue
            line = re2.sub(r"<[^>]+>", "", line)
            if line and line != prev:
                text_lines.append(line)
                prev = line
        return " ".join(text_lines)


def fetch_video_meta(video_id: str) -> dict:
    """Fetch title and channel for a video if not already known from playlist."""
    import subprocess
    result = subprocess.run(
        ["yt-dlp", "--skip-download", "--print", "%(title)s\t%(channel)s", f"https://www.youtube.com/watch?v={video_id}"],
        capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode == 0 and "\t" in result.stdout:
        parts = result.stdout.strip().split("\t", 1)
        return {"title": parts[0], "channel": parts[1] if len(parts) > 1 else ""}
    return {"title": "", "channel": ""}


def run(domain: str | None = None):
    cfg = load_config()
    language = cfg.get("language", "hi").split("-")[0]  # "hi-en" â†’ "hi"

    playlist_files = [PLAYLISTS_DIR / f"{domain}.txt"] if domain else sorted(PLAYLISTS_DIR.glob("*.txt"))

    if not playlist_files:
        print("  [X] No playlist files found in playlists/. Create <domain>.txt files with YouTube playlist URLs.")
        return

    for pfile in playlist_files:
        dom = pfile.stem
        out_dir = TRANSCRIPTS_DIR / dom
        out_dir.mkdir(parents=True, exist_ok=True)

        urls = [
            u.strip() for u in pfile.read_text(encoding="utf-8").splitlines()
            if u.strip() and not u.strip().startswith("#")
        ]
        if not urls:
            print(f"  [skip] {dom}: no URLs in {pfile.name}")
            continue

        print(f"\n  Domain: {dom}  ({len(urls)} playlist(s))")

        all_entries: list[dict] = []
        for url in urls:
            entries = get_playlist_entries(url)
            print(f"    â†³ {url[:70]}  â†’ {len(entries)} videos")
            all_entries.extend(entries)

        # Deduplicate by video_id
        seen_ids: set[str] = set()
        unique_entries: list[dict] = []
        for e in all_entries:
            if e["video_id"] not in seen_ids:
                seen_ids.add(e["video_id"])
                unique_entries.append(e)

        success = 0
        for entry in tqdm(unique_entries, desc=f"    Fetching {dom}", unit="video"):
            vid_id = entry["video_id"]
            txt_path = out_dir / f"{vid_id}.txt"
            meta_path = out_dir / f"{vid_id}.meta.json"

            # Save metadata (title, channel, url) alongside transcript
            if not meta_path.exists():
                meta = {
                    "video_id": vid_id,
                    "title": entry.get("title", ""),
                    "channel": entry.get("channel", ""),
                    "url": entry.get("url", f"https://www.youtube.com/watch?v={vid_id}"),
                    "playlist_url": entry.get("playlist_url", ""),
                    "domain": dom,
                }
                # If title/channel missing (e.g. from manual URL entry), fetch them
                if not meta["title"]:
                    fetched = fetch_video_meta(vid_id)
                    meta.update(fetched)
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

            if txt_path.exists():
                success += 1
                continue

            transcript = fetch_transcript_api(vid_id, language)
            if not transcript:
                transcript = fetch_transcript_ytdlp(vid_id)

            if transcript:
                txt_path.write_text(transcript, encoding="utf-8")
                success += 1
            else:
                title_preview = entry.get("title", "")[:50]
                print(f"\n    [X] No transcript for {vid_id} ({title_preview}) - skipped")

        print(f"  [OK] {dom}: {success}/{len(unique_entries)} transcripts saved")


if __name__ == "__main__":
    run()

