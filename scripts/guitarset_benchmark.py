#!/usr/bin/env python3
"""Download a reproducible GuitarSet batch and score the current JS analyzer."""
import argparse, csv, io, json, os, re, subprocess, sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from datasets import Audio, load_dataset

FIELDS = [
    "audio_mono_mic",
    "audio_mono_pickup_mix",
    "audio_hex_original",
    "audio_hex_debleeded",
]

def audio_bytes(value):
    if not value:
        return None
    raw = value.get("bytes")
    if raw:
        return raw
    path = value.get("path")
    if path and os.path.isfile(path):
        return Path(path).read_bytes()
    return None

def norm_chord(label):
    if not label:
        return ""
    s = str(label).strip()
    if s in ("N", "X", "no_chord", "None"):
        return ""
    m = re.match(r"^([A-G](?:#|b)?)(?::|_)?(.*)$", s)
    if not m:
        return s
    root, quality = m.groups()
    q = quality.lower().replace(" ", "")
    mapping = {
        "": "", "maj": "", "major": "", "min": "m", "minor": "m",
        "dim": "dim", "aug": "aug", "sus2": "sus2", "sus4": "sus4",
        "7": "7", "dom7": "7", "maj7": "maj7", "major7": "maj7",
        "min7": "m7", "minor7": "m7", "m7": "m7", "m": "m",
        "m7b5": "m7♭5", "hdim7": "m7♭5", "dim7": "dim7",
        "6": "6", "m6": "m6", "9": "9", "maj9": "maj9",
        "min9": "m9", "11": "11", "m11": "m11", "13": "13",
        "maj13": "maj13", "7b9": "7♭9", "7#9": "7♯9",
    }
    return root + mapping.get(q, q)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--count", type=int, default=500)
    ap.add_argument("--workdir", default="benchmark-data")
    args = ap.parse_args()
    if args.offset < 0 or args.count < 1:
        raise SystemExit("offset must be >= 0 and count must be >= 1")

    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    wav_dir = work / "wav"
    wav_dir.mkdir(exist_ok=True)
    manifest = []
    truth = {}
    global_index = 0
    end_index = args.offset + args.count

    print("Loading GuitarSet v1.1.0 in streaming mode...", flush=True)
    ds = load_dataset("jhartquist/guitarset", split="train", streaming=True)
    for field in FIELDS:
        ds = ds.cast_column(field, Audio(decode=False))

    for row in ds:
        track_id = str(row.get("track_id", f"track-{global_index // 4:04d}"))
        chords = row.get("chords") or []
        for field in FIELDS:
            if global_index >= end_index:
                break
            current = global_index
            global_index += 1
            if current < args.offset:
                continue
            raw = audio_bytes(row.get(field))
            if raw is None:
                print(f"WARNING: no audio bytes for {track_id}/{field}; skipping", flush=True)
                continue
            try:
                samples, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
            except Exception as exc:
                print(f"WARNING: decode failed {track_id}/{field}: {exc}", flush=True)
                continue
            mono = samples.mean(axis=1)
            if sr != 44100:
                from math import gcd
                g = gcd(44100, int(sr))
                mono = resample_poly(mono, 44100 // g, int(sr) // g).astype(np.float32)
                sr = 44100
            safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", track_id)
            name = f"{current:04d}_{safe_id}_{field}.wav"
            wav_path = wav_dir / name
            sf.write(wav_path, mono, sr, subtype="PCM_16")
            manifest.append({"id": current, "track_id": track_id, "variant": field, "path": str(wav_path)})
            truth[str(current)] = [
                {"start": float(c.get("onset_s", 0)), "end": float(c.get("offset_s", 0)),
                 "label": str(c.get("label", "")), "normalized": norm_chord(c.get("label", ""))}
                for c in chords if float(c.get("offset_s", 0)) > float(c.get("onset_s", 0))
            ]
            if len(manifest) % 25 == 0:
                print(f"Prepared {len(manifest)}/{args.count} audio captures...", flush=True)
        if global_index >= end_index:
            break

    if not manifest:
        raise SystemExit("No audio files were prepared. Dataset schema or download may have changed.")
    (work / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (work / "truth.json").write_text(json.dumps(truth, ensure_ascii=False), encoding="utf-8")
    print(f"Prepared {len(manifest)} captures from {len(set(x['track_id'] for x in manifest))} unique performances.", flush=True)

    subprocess.run(
        ["node", "scripts/run_js_analyzer.cjs", str(work / "manifest.json"), str(work / "predictions.json")],
        check=True,
    )
    predictions = json.loads((work / "predictions.json").read_text(encoding="utf-8"))
    rows = []
    for item in manifest:
        preds = predictions.get(str(item["id"]), [])
        for segment in truth[str(item["id"])]:
            if not segment["normalized"]:
                continue
            midpoint = (segment["start"] + segment["end"]) / 2
            found = next((p["name"] for p in preds if p["start"] <= midpoint < p["end"]), "")
            expected = segment["normalized"]
            expected_root = re.match(r"^[A-G](?:#|b)?", expected)
            found_root = re.match(r"^[A-G](?:#|b)?", found) if found else None
            rows.append({
                "track_id": item["track_id"], "variant": item["variant"],
                "expected": expected, "predicted": found,
                "exact": int(found == expected),
                "root": int(bool(expected_root and found_root and expected_root.group() == found_root.group())),
            })
    csv_path = work / "segment-results.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["track_id"])
        writer.writeheader()
        writer.writerows(rows)

    total = len(rows)
    summary = {
        "dataset": "GuitarSet v1.1.0 (CC BY 4.0)",
        "requested_offset": args.offset,
        "requested_count": args.count,
        "processed_audio_captures": len(manifest),
        "unique_performances": len(set(x["track_id"] for x in manifest)),
        "evaluated_chord_segments": total,
        "exact_match": sum(r["exact"] for r in rows),
        "exact_accuracy": round(sum(r["exact"] for r in rows) / total, 4) if total else None,
        "root_match": sum(r["root"] for r in rows),
        "root_accuracy": round(sum(r["root"] for r in rows) / total, 4) if total else None,
        "notes": "Each performance can appear in up to four capture variants; captures are not independent songs. Segment labels are evaluated at their midpoint.",
    }
    (work / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not total:
        raise SystemExit("No annotated chord segments were evaluated.")

if __name__ == "__main__":
    main()
