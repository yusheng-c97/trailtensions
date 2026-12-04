"""Add stable entry keys to an embedding run that was started without a manifest.

Safe to run WHILE embed_windows.py is still running: it only reads finished block_XXXXX.npz files
(never *.tmp.npz), uses no GPU, and writes only new files. Run it now to check the finished blocks,
and again when the run is done.

What it does
  1. Loads the entries exactly like embed_windows.py (same notebook cells, same row numbers).
  2. Writes manifest.json in the same format as the patched embed_windows.py, so if the run crashes
     you can resume in the same folder with the patched script.
  3. Checks every finished block: recomputes the windows from today's entry list and compares them
     with the stored rows/starts/ends. A match proves the block was built from this same list.
  4. Writes window_index (one row per stored window) with a stable window_id, so embeddings and
     labels can be joined by entry key + character offsets instead of by row number.
  5. If entry_scores.csv exists, writes entry_scores_keyed.csv with an entry_key column.

Outputs (in the --out folder)
  manifest.json            row -> entry_key + text_sha1, plus block_size
  window_index.parquet     block, i (position in block = index into emb/score/best_q), row,
                           entry_key, start, end, window_id   (.csv.gz if pyarrow is missing)
  check_report.txt         per-block result of step 3
  duplicates.csv           pairs of rows that are the same entry (or look like it), with canonical_row
  entry_scores_keyed.csv   only when entry_scores.csv exists

Usage
  python fix_output.py                        # same defaults as embed_windows.py
  python fix_output.py --block-size 2000      # must equal the block size the run uses
"""
import argparse, contextlib, glob, hashlib, io, json, os, re, sys
import numpy as np
import pandas as pd

BASE = os.environ.get("TT_DATA", "data")     # folder with the journal CSV and label outputs
ap = argparse.ArgumentParser()
ap.add_argument("--base", default=BASE, help="folder with chunk_classify.ipynb")
ap.add_argument("--out", default=None, help="embedding output folder (default: <base>/embeddings)")
ap.add_argument("--block-size", type=int, default=2000, help="must match the running job")
args = ap.parse_args()
out_dir = args.out or args.base + "/embeddings"

# ── 1. Entries, loaded exactly like embed_windows.py ───────────────────
nb = json.load(open(args.base + "/chunk_classify.ipynb", encoding="utf-8"))
src = {c["id"]: "".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"}
g = {}
with contextlib.redirect_stdout(io.StringIO()):
    exec(src["config"], g)
    exec(src["load-data"], g)
entries = g["entries_with_body"]
print(f"{len(entries)} entries")

# ── Windows: copied verbatim from embed_windows.py (must stay identical) ──
MAX_WORDS = 120
BOUNDARY = re.compile(r'(?<=[.!?])\s*(?=[A-Z"])')


def split_long(text, a, b):
    words = list(re.finditer(r"\S+", text[a:b]))
    if len(words) <= MAX_WORDS:
        return [(a, b)]
    return [(a + words[k].start(), a + words[min(k + 99, len(words) - 1)].end())
            for k in range(0, len(words), 100)]


def windows(text):
    cuts = sorted(set([0] + [m.end() for m in BOUNDARY.finditer(text)] + [len(text)]))
    spans = [(a, b) for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]
    out = []
    for i in range(0, max(len(spans) - 1, 1), 2):
        if i >= len(spans):
            break
        a, b = spans[i][0], spans[min(i + 2, len(spans) - 1)][1]
        out.extend(split_long(text, a, b))
    return [(a, b) for a, b in out if len(text[a:b].split()) >= 5]


# ── 2. Manifest (same format as the patched embed_windows.py) ──────────
def _clean(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() == "nan" else s


def entry_key(e):
    link = _clean(e.get("Hiker_entries_link"))
    if link:
        return link
    return "|".join(" ".join(_clean(e.get(k)).split()).lower()
                    for k in ("_tj_author", "_tj_title", "_tj_month", "_tj_day"))


manifest = {"block_size": args.block_size,
            "entries": [{"row": r, "key": entry_key(e),
                         "text_sha1": hashlib.sha1(_clean(e.get("Journal Story")).encode("utf-8")).hexdigest()[:16]}
                        for r, e in enumerate(entries)]}
keys = [m["key"] for m in manifest["entries"]]
tsha = [m["text_sha1"] for m in manifest["entries"]]

mpath = os.path.join(out_dir, "manifest.json")
if os.path.exists(mpath) and json.load(open(mpath, encoding="utf-8")) != manifest:
    sys.exit(f"STOP: {mpath} exists and differs from today's entry list. Nothing was written.")


# ── 3 + 4. Check finished blocks and build the window index ────────────
bs = args.block_size
n_blocks = -(-len(entries) // bs)
report, parts, bad = [], [], 0
files = sorted(f for f in glob.glob(os.path.join(out_dir, "block_*.npz")) if not f.endswith(".tmp.npz"))
for f in files:
    b = int(re.search(r"block_(\d+)\.npz$", f).group(1))
    z = np.load(f)
    rows, starts, ends = z["rows"].astype(int), z["starts"].astype(int), z["ends"].astype(int)
    lo, hi = b * bs, min((b + 1) * bs, len(entries))
    exp = [(r, a, e) for r in range(lo, hi) for a, e in windows(entries[r].get("Journal Story", ""))]
    got = list(zip(rows.tolist(), starts.tolist(), ends.tolist()))
    if got == exp:
        report.append(f"block {b:05d}: OK ({len(got)} windows, rows {lo}-{hi - 1})")
    else:
        bad += 1
        first = next((i for i, (x, y) in enumerate(zip(got, exp)) if x != y), min(len(got), len(exp)))
        report.append(f"block {b:05d}: MISMATCH - stored {len(got)} windows, expected {len(exp)}; "
                      f"first difference at window {first}: stored {got[first] if first < len(got) else None}, "
                      f"expected {exp[first] if first < len(exp) else None}")
    parts.append(pd.DataFrame({"block": b, "i": np.arange(len(rows)), "row": rows,
                               "start": starts, "end": ends}))

report.insert(0, f"{len(files)} finished blocks of {n_blocks}; block size {bs}; {bad} mismatched")
open(os.path.join(out_dir, "check_report.txt"), "w", encoding="utf-8").write("\n".join(report) + "\n")
print(report[0])
if bad:
    sys.exit("STOP: some blocks do NOT match today's entry list (see check_report.txt). "
             "No manifest or index was written. Did the data files or notebook change since the run started?")

if os.path.exists(mpath):
    print("manifest.json already exists and matches")
else:
    json.dump(manifest, open(mpath, "w", encoding="utf-8"))
    print("wrote manifest.json")

# ── Overlapping entries (old scrape vs new scrape, or repeated within one) ──
# Two rows are the same entry when (a) their text is identical after normalizing case/whitespace
# (and is >= 300 characters or from the same author), or
# (b) they have the same author|title|month|day AND one text contains the other or they are >= 90%
# similar. Same author|title|month|day with clearly different text (e.g. "Day 1" in two different
# years) is only reported, never merged. Nothing is deleted: each row gets a canonical_row, and you
# drop rows where row != canonical_row when you join.
import difflib
from collections import defaultdict

norm = [" ".join(_clean(e.get("Journal Story")).split()).lower() for e in entries]
ALT = ("_tj_author", "_tj_title", "_tj_month", "_tj_day")
alt = ["|".join(" ".join(_clean(e.get(k)).split()).lower() for k in ALT) for e in entries]
parent = list(range(len(entries)))


def find(x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


pairs = []
by_text, by_alt = defaultdict(list), defaultdict(list)
for r in range(len(entries)):
    if norm[r]:
        by_text[hashlib.sha1(norm[r].encode("utf-8")).hexdigest()].append(r)
    if all(alt[r].split("|")[:2]):            # needs author and title
        by_alt[alt[r]].append(r)
author = [alt[r].split("|")[0] for r in range(len(entries))]
for rs in by_text.values():
    for r in rs[1:]:
        a = rs[0]
        if author[a] == author[r] or len(norm[a]) >= 300:   # short boilerplate ("zero day.") by different
            pairs.append((a, r, "same text", 1.0, True))     # hikers is not the same entry
        else:
            pairs.append((a, r, "same short text, different author - not merged, check", 1.0, False))
for rs in by_alt.values():
    if not 2 <= len(rs) <= 50:                # huge groups = generic titles, not one entry
        continue
    for i in range(len(rs)):
        for j in range(i + 1, len(rs)):
            a, b = rs[i], rs[j]
            if norm[a] == norm[b] or not norm[a] or not norm[b]:
                continue
            short, long_ = sorted((norm[a], norm[b]), key=len)
            if short in long_:
                pairs.append((a, b, "same author/title/date, one text contains the other",
                              round(len(short) / len(long_), 3), True))
                continue
            sm = difflib.SequenceMatcher(None, norm[a], norm[b], autojunk=False)
            sim = sm.quick_ratio()
            if sim >= 0.9:
                sim = sm.ratio()
            same = sim >= 0.9
            pairs.append((a, b, "same author/title/date, near-identical text" if same
                          else "same author/title/date, DIFFERENT text - not merged, check", round(sim, 3), same))
for a, b, _, _, same in pairs:
    if same:
        parent[find(a)] = find(b)

groups = defaultdict(list)
for r in range(len(entries)):
    groups[find(r)].append(r)


def keep_score(r):   # prefer the new-scrape row: has a link, has metadata, longest text, lowest row
    e = entries[r]
    return (bool(_clean(e.get("Hiker_entries_link"))), bool(_clean(e.get("Start location"))), len(norm[r]), -r)


canonical = list(range(len(entries)))
for rs in groups.values():
    if len(rs) > 1:
        k = max(rs, key=keep_score)
        for r in rs:
            canonical[r] = k

n_extra = sum(1 for r in range(len(entries)) if canonical[r] != r)
n_check = sum(1 for p in pairs if not p[4])
dup = pd.DataFrame([{"row_a": a, "row_b": b, "match": m, "similarity": s, "merged": same,
                     "key_a": keys[a], "key_b": keys[b],
                     "canonical_row": canonical[a] if same else "", } for a, b, m, s, same in pairs])
dup.to_csv(os.path.join(out_dir, "duplicates.csv"), index=False, encoding="utf-8")
print(f"Overlap: {n_extra} rows are copies of another entry ({n_extra / max(len(entries), 1):.1%}); "
      f"{n_check} uncertain pairs (merged = False) left for you to check -> duplicates.csv")

if parts:
    idx = pd.concat(parts, ignore_index=True)
    idx["entry_key"] = [keys[r] for r in idx["row"]]
    idx["window_id"] = [hashlib.sha1(f"{keys[r]}|{tsha[r]}|{a}|{e}".encode("utf-8")).hexdigest()[:16]
                        for r, a, e in zip(idx["row"], idx["start"], idx["end"])]
    idx["canonical_row"] = [canonical[r] for r in idx["row"]]
    idx = idx[["block", "i", "row", "canonical_row", "entry_key", "start", "end", "window_id"]]
    n_dw = int((idx["row"] != idx["canonical_row"]).sum())
    print(f"{n_dw} of {len(idx)} stored windows belong to duplicate rows (drop them where row != canonical_row)")
    try:
        idx.to_parquet(os.path.join(out_dir, "window_index.parquet"), index=False)
        print(f"wrote window_index.parquet ({len(idx)} windows)")
    except ImportError:
        idx.to_csv(os.path.join(out_dir, "window_index.csv.gz"), index=False)
        print(f"wrote window_index.csv.gz ({len(idx)} windows; install pyarrow for parquet)")

# ── 5. Keyed entry scores (only once the run has written them) ─────────
sp = os.path.join(out_dir, "entry_scores.csv")
if os.path.exists(sp):
    s = pd.read_csv(sp)
    s.insert(1, "entry_key", s["row"].map(lambda r: keys[int(r)]))
    s.insert(2, "canonical_row", s["row"].map(lambda r: canonical[int(r)]))
    s.to_csv(os.path.join(out_dir, "entry_scores_keyed.csv"), index=False, encoding="utf-8")
    print("wrote entry_scores_keyed.csv")
else:
    print("entry_scores.csv not there yet (run still going) - re-run this script when it finishes")
