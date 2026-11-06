"""
scripts/step5_export.py
───────────────────────
Step 5: Exports the final, clean corpus in two formats:

  1. output/final_corpus.jsonl    — one JSON object per line (primary handoff format)
  2. output/metadata.csv          — LJSpeech pipe-delimited format (for VITS/StyleTTS2/Piper)

Also prints a summary statistics table.
"""

import json
import csv
from pathlib import Path
from collections import defaultdict

from utils.config_loader import load_config

ROOT = Path(__file__).parent.parent
OUTPUT_DIR = ROOT / "output"
PACKED_PATH = OUTPUT_DIR / "packed_clips.jsonl"


def run(domain: str | None = None):
    cfg = load_config()
    export_jsonl: bool = cfg.get("export_jsonl", True)
    export_csv: bool = cfg.get("export_csv", True)
    wps: float = cfg.get("words_per_sec", 2.2)

    if not PACKED_PATH.exists():
        print("  ✗ packed_clips.jsonl not found. Run step 3 first.")
        return

    records: list[dict] = []
    with open(PACKED_PATH, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                if domain is None or r["domain"] == domain:
                    records.append(r)

    if not records:
        print(f"  ✗ No records found{' for domain: ' + domain if domain else ''}.")
        return

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # ── Export JSONL ──────────────────────────────────────────────────────────
    if export_jsonl:
        jsonl_path = OUTPUT_DIR / "final_corpus.jsonl"
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"\n  ✓ JSONL saved → {jsonl_path}")

    # ── Export LJSpeech CSV ───────────────────────────────────────────────────
    if export_csv:
        csv_path = OUTPUT_DIR / "metadata.csv"
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            # LJSpeech format: id|original_text|normalized_text (no header)
            writer = csv.writer(f, delimiter="|", quoting=csv.QUOTE_NONE, escapechar="\\")
            for r in records:
                writer.writerow([r["id"], r["text"], r["text"]])
        print(f"  ✓ LJSpeech CSV saved → {csv_path}")

    # ── Summary Statistics ────────────────────────────────────────────────────
    total_words = sum(r["word_count"] for r in records)
    total_secs = sum(r["est_duration_sec"] for r in records)
    total_hrs = total_secs / 3600

    # Bin distribution
    bin_counts = defaultdict(int)
    for r in records:
        sec = r["est_duration_sec"]
        if sec < 20:
            bin_counts["10–20s"] += 1
        elif sec < 40:
            bin_counts["20–40s"] += 1
        else:
            bin_counts["40–60s"] += 1

    # Domain hours
    domain_hrs: dict[str, float] = defaultdict(float)
    domain_clips: dict[str, int] = defaultdict(int)
    for r in records:
        domain_hrs[r["domain"]] += r["est_duration_sec"] / 3600
        domain_clips[r["domain"]] += 1

    print("\n" + "═"*60)
    print("  📊  FINAL CORPUS SUMMARY")
    print("═"*60)
    print(f"  Total clips      : {len(records):,}")
    print(f"  Total words      : {total_words:,}")
    print(f"  Est. total hours : {total_hrs:.1f} hrs (at {wps} w/s)")
    print(f"  Avg clip length  : {total_secs/len(records):.1f} s")
    print()
    print("  Duration Distribution:")
    for label, count in sorted(bin_counts.items()):
        pct = count / len(records) * 100
        print(f"    {label:<10}  {count:>5} clips  ({pct:.1f}%)")
    print()
    print("  Domain Breakdown:")
    print(f"  {'Domain':<22} {'Clips':>6}  {'Est. Hrs':>8}")
    print(f"  {'─'*22}  {'─'*6}  {'─'*8}")
    for dom in sorted(domain_hrs.keys()):
        print(f"  {dom:<22} {domain_clips[dom]:>6}  {domain_hrs[dom]:>7.2f}h")
    print("═"*60)

    # ── Quality Check ─────────────────────────────────────────────────────────
    lo_w: int = cfg.get("clip_min_words", 22)
    hi_w: int = cfg.get("clip_max_words", 120)
    out_of_range = [r for r in records if not (lo_w <= r["word_count"] <= hi_w)]
    no_punct = [r for r in records if not r["text"].rstrip()[-1:] in {"।", ".", "?", "!"}]

    print("\n  Quality Checks:")
    if out_of_range:
        print(f"  ⚠  {len(out_of_range)} clips outside word range [{lo_w}, {hi_w}]")
    else:
        print(f"  ✓ All clips within word range [{lo_w}, {hi_w}]")
    if no_punct:
        print(f"  ⚠  {len(no_punct)} clips do not end with sentence punctuation")
    else:
        print(f"  ✓ All clips end with sentence punctuation")
    print()


if __name__ == "__main__":
    run()
