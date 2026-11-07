"""
scripts/step3_pack.py
─────────────────────
Step 3: Splits cleaned text into sentences, then packs consecutive sentences
from the same video into clips of 22–120 words (≈10–60 seconds in Hindi).

Reads  : transcripts/<domain>/<video_id>_clean.txt
Writes : output/packed_clips.jsonl  (intermediate; used by steps 4 & 5)
"""

import re
import json
import random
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
TRANSCRIPTS_DIR = ROOT / "transcripts"
OUTPUT_DIR = ROOT / "output"


# ─── Sentence splitter ───────────────────────────────────────────────────────

def split_sentences(text: str, min_words: int, max_words: int) -> list[str]:
    """
    Splits on Hindi Purna Viram (।), period (.), question mark (?), exclamation (!).
    Sentences between min_words and max_words are kept as-is.
    Sentences over max_words are sub-split on commas / conjunctions.
    Sentences under min_words are dropped.
    """
    raw_parts = re.split(r"(?<=[।.?!])\s+", text)
    valid: list[str] = []

    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        wc = len(part.split())

        if min_words <= wc <= max_words:
            valid.append(part)
        elif wc > max_words:
            # Sub-split on commas or Hindi conjunctions
            sub_parts = re.split(r"(?<=[,،])\s+| और | लेकिन | क्योंकि | इसलिए | तथा ", part)
            for sp in sub_parts:
                sp = sp.strip()
                if len(sp.split()) >= min_words:
                    valid.append(sp)
        # else: too short, drop silently

    return valid


# ─── Clip packer ─────────────────────────────────────────────────────────────

def pick_target_words(bins: list) -> int:
    """Sample a target word count from the configured duration distribution."""
    r, acc = random.random(), 0.0
    for lo, hi, prob in bins:
        acc += prob
        if r <= acc:
            return random.randint(lo, hi)
    return bins[-1][1]  # fallback to max of last bin


def pack_sentences(sentences: list[str], lo_w: int, hi_w: int, bins: list) -> list[str]:
    """
    Greedily packs consecutive sentences into clips.
    Rules:
      - Never split mid-sentence.
      - Never mix sentences from different videos.
      - Each clip stays within [lo_w, hi_w] words.
      - Target length is sampled from the distribution for variety.
    """
    clips: list[str] = []
    buffer: list[str] = []
    target = pick_target_words(bins)

    for s in sentences:
        curr_words = sum(len(x.split()) for x in buffer)
        s_words = len(s.split())

        # Adding this sentence would exceed the absolute maximum
        if buffer and (curr_words + s_words > hi_w):
            if curr_words >= lo_w:
                clips.append(" ".join(buffer))
                buffer = [s]
                target = pick_target_words(bins)
            else:
                # Buffer is too short to emit alone — absorb and flush
                buffer.append(s)
                clips.append(" ".join(buffer))
                buffer = []
                target = pick_target_words(bins)
            continue

        buffer.append(s)
        curr_words += s_words

        # Reached or exceeded sampled target — flush
        if curr_words >= target:
            clips.append(" ".join(buffer))
            buffer = []
            target = pick_target_words(bins)

    # Flush any remaining sentences if they meet the floor
    if buffer:
        remaining_words = sum(len(x.split()) for x in buffer)
        if remaining_words >= lo_w:
            clips.append(" ".join(buffer))
        elif clips:
            # Append short tail to previous clip if it won't overflow
            prev_wc = len(clips[-1].split())
            if prev_wc + remaining_words <= hi_w:
                clips[-1] += " " + " ".join(buffer)
            # else drop it (too short for a standalone clip)

    # Strict guarantee: only return clips strictly inside [lo_w, hi_w]
    valid_clips = [c for c in clips if lo_w <= len(c.split()) <= hi_w]
    return valid_clips


# ─── Main Runner ─────────────────────────────────────────────────────────────

def run(domain: str | None = None):
    cfg = load_config()
    random.seed(cfg.get("random_seed", 42))

    lo_w: int = cfg["clip_min_words"]
    hi_w: int = cfg["clip_max_words"]
    sent_min: int = cfg["sentence_min_words"]
    sent_max: int = cfg["sentence_max_words"]
    bins: list = [tuple(b) for b in cfg["clip_bins"]]
    wps: float = cfg["words_per_sec"]

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "packed_clips.jsonl"

    # If appending for a single domain, load existing rows
    existing_rows: list[dict] = []
    if domain and out_path.exists():
        with open(out_path, "r", encoding="utf-8") as f:
            existing_rows = [json.loads(line) for line in f if line.strip()]
        # Drop existing rows for this domain so we can rebuild them
        existing_rows = [r for r in existing_rows if r["domain"] != domain]

    domains = [domain] if domain else [d.name for d in TRANSCRIPTS_DIR.iterdir() if d.is_dir()]

    seen_sentences: set[str] = set()
    new_rows: list[dict] = []

    for dom in domains:
        dom_dir = TRANSCRIPTS_DIR / dom
        if not dom_dir.exists():
            continue

        clean_files = sorted(dom_dir.glob("*_clean.txt"))
        if not clean_files:
            print(f"  [skip] {dom}: no cleaned transcripts — run step 2 first")
            continue

        print(f"\n  Packing domain: {dom}  ({len(clean_files)} files)")
        dom_clips = 0

        for cfile in tqdm(clean_files, desc=f"    {dom}", unit="file"):
            video_id = cfile.stem.replace("_clean", "")
            text = cfile.read_text(encoding="utf-8")

            # Load video metadata if available
            meta_file = dom_dir / f"{video_id}.meta.json"
            meta = {}
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    pass

            channel = meta.get("channel", "")
            title = meta.get("title", "")
            url = meta.get("url", f"https://www.youtube.com/watch?v={video_id}")

            sentences = split_sentences(text, sent_min, sent_max)
            # Cross-video deduplication
            deduped = []
            for s in sentences:
                if s not in seen_sentences:
                    seen_sentences.add(s)
                    deduped.append(s)

            clips = pack_sentences(deduped, lo_w, hi_w, bins)
            for idx, clip in enumerate(clips):
                wc = len(clip.split())
                new_rows.append({
                    "id": f"{dom}_{video_id}_{idx:04d}",
                    "domain": dom,
                    "video_id": video_id,
                    "channel": channel,
                    "title": title,
                    "url": url,
                    "word_count": wc,
                    "est_duration_sec": round(wc / wps, 1),
                    "text": clip,
                })
                dom_clips += 1

        total_hours = sum(r["est_duration_sec"] for r in new_rows if r["domain"] == dom) / 3600
        print(f"  [OK] {dom}: {dom_clips} clips  (~{total_hours:.2f} hrs estimated)")

    all_rows = existing_rows + new_rows
    random.shuffle(all_rows)

    with open(out_path, "w", encoding="utf-8") as f:
        for row in all_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    total_hrs = sum(r["est_duration_sec"] for r in all_rows) / 3600
    print(f"\n  -- Packed corpus saved -> {out_path}")
    print(f"     Total clips : {len(all_rows)}")
    print(f"     Total hours : {total_hrs:.1f} hrs (estimated at {wps} w/s)")


if __name__ == "__main__":
    run()
