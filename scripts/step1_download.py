"""
scripts/step1_download.py
─────────────────────────
Step 1: Reads playlist URLs from playlists/<domain>.txt files,
downloads transcripts using youtube-transcript-api (preferred)
or yt-dlp as fallback, and saves each video as a plain .txt file
under transcripts/<domain>/<video_id>.txt
"""

import os
import re
from pathlib import Path
from tqdm import tqdm

from utils.config_loader import load_config

ROOT = Path(__file__).parent.parent
PLAYLISTS_DIR = ROOT / "playlists"
TRANSCRIPTS_DIR = ROOT / "transcripts"


def get_playlist_video_ids(playlist_url: str) -> list[str]:
    """Extract video IDs from a YouTube playlist using yt-dlp."""
    import subprocess, json
    result = subprocess.run(
        ["yt-dlp", "--flat-playlist", "-J", playlist_url],
        capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        print(f"    ✗ yt-dlp failed for {playlist_url}: {result.stderr[:200]}")
        return []
    data = json.loads(result.stdout)
    return [entry["id"] for entry in data.get("entries", []) if entry.get("id")]


def fetch_transcript_api(video_id: str, language: str) -> str | None:
    """Try youtube-transcript-api first (faster, no yt-dlp needed)."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        lang_prefs = [language, "hi", "en"] if language not in ["hi", "en"] else [language]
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
        # Strip VTT headers, timestamps and formatting tags
        lines = raw.splitlines()
        text_lines = []
        prev = ""
        for line in lines:
            line = line.strip()
            if not line or line.startswith("WEBVTT") or re2.match(r"^\d{2}:\d{2}", line):
                continue
            line = re2.sub(r"<[^>]+>", "", line)   # remove <c>, <i> tags
            if line and line != prev:
                text_lines.append(line)
                prev = line
        return " ".join(text_lines)


def run(domain: str | None = None):
    cfg = load_config()
    language = cfg.get("language", "hi").replace("-en", "").replace("hi", "hi")

    # Collect domains to process
    if domain:
        playlist_files = [PLAYLISTS_DIR / f"{domain}.txt"]
    else:
        playlist_files = sorted(PLAYLISTS_DIR.glob("*.txt"))

    if not playlist_files:
        print("  ✗ No playlist files found in playlists/. Create <domain>.txt files.")
        return

    for pfile in playlist_files:
        dom = pfile.stem
        out_dir = TRANSCRIPTS_DIR / dom
        out_dir.mkdir(parents=True, exist_ok=True)

        urls = [u.strip() for u in pfile.read_text(encoding="utf-8").splitlines()
                if u.strip() and not u.strip().startswith("#")]

        if not urls:
            print(f"  [skip] {dom}: no URLs found in {pfile.name}")
            continue

        print(f"\n  Domain: {dom}  ({len(urls)} playlist(s))")

        all_video_ids: list[str] = []
        for url in urls:
            ids = get_playlist_video_ids(url)
            print(f"    ↳ {url[:60]}...  → {len(ids)} videos")
            all_video_ids.extend(ids)

        # Deduplicate
        all_video_ids = list(dict.fromkeys(all_video_ids))

        success = 0
        for vid_id in tqdm(all_video_ids, desc=f"    Downloading {dom}", unit="video"):
            out_path = out_dir / f"{vid_id}.txt"
            if out_path.exists():
                success += 1
                continue  # already downloaded

            transcript = fetch_transcript_api(vid_id, language)
            if not transcript:
                transcript = fetch_transcript_ytdlp(vid_id)
            if transcript:
                out_path.write_text(transcript, encoding="utf-8")
                success += 1
            else:
                print(f"\n    ✗ No transcript available for {vid_id} — skipping")

        print(f"  ✓ {dom}: {success}/{len(all_video_ids)} transcripts saved")


if __name__ == "__main__":
    run()
