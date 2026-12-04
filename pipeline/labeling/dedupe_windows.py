"""Find overlap between the old and new TrailJournals scrapes at the WINDOW level, and mark which
windows to keep for labeling.

Why: fix_output.py only merges whole entries that have identical text, or the same
author|title|month|day. New-scrape rows have no author/title, so a new entry whose text is slightly
different from its old copy is never compared. Old-scrape rows are also often longer (on average
~28 windows vs ~10), so one old row can contain one or several new entries plus extra text. Whole-
entry merging cannot handle that; window-level marking can.

What it does
  1. Loads entries exactly like embed_windows.py / fix_output.py, and reads window_index from
     fix_output.py (block, i, row, canonical_row, entry_key, start, end, window_id).
  2. Pairs rows that share rare sentences (>= 8 words, found in at most 5 rows): >= 2 shared
     sentences, or 1 shared sentence of >= 25 words. Also pairs rows with identical short text
     when their neighbouring rows are paired too (the "same short text, different author" runs).
  Text is compared as letters and digits only (escape codes like \u2019 and \n decoded first), so
  punctuation, garbled characters and glued words do not hide a copy.
  3. Ranks each row like fix_output.py (new scrape with metadata first, then longer text, then
     lower row). In every pair, a window of the LOWER-ranked row is dropped when its text is
     contained in the higher-ranked row's text. Comparison ignores case, punctuation and spacing.
     A window that mixes copied text with a signature/sign-off quote, or spans two partner days, is
     dropped when every sentence or line is found in a partner or is boilerplate (in >= 3 entries).
     Windows of the lower row that are not in any partner (other days, comments) are kept.
  4. Rows with row != canonical_row (whole-entry copies found by fix_output.py) lose all windows.

Nothing is deleted. Outputs (in the --out folder):
  window_keep.parquet (.csv.gz without pyarrow)
      window_id, block, i, row, keep, reason, covered_by_row
      reason = kept | duplicate entry (row != canonical_row) | text found in a higher-ranked row
               | repeated earlier in the same entry
  row_pairs.csv       one line per paired rows: shared sentences, how much of each row's windows
                      are found in the other, which one ranks higher, new/old scrape
  dedupe_report.txt   counts to check and to report in the paper

Use keep == True windows for the v2 labeling, and count accounts on them.

Usage
  python dedupe_windows.py                    # same --base / --out defaults as fix_output.py
"""
import argparse, contextlib, io, json, os, re, sys
from array import array
from collections import defaultdict

import numpy as np
import pandas as pd

BASE = os.environ.get("TT_DATA", "data")     # folder with the journal CSV and label outputs
ap = argparse.ArgumentParser()
ap.add_argument("--base", default=BASE, help="folder with chunk_classify.ipynb")
ap.add_argument("--out", default=None, help="embedding output folder (default: <base>/embeddings)")
ap.add_argument("--min-words", type=int, default=8, help="shortest sentence used for pairing")
ap.add_argument("--max-rows", type=int, default=5, help="ignore sentences found in more rows (boilerplate)")
ap.add_argument("--long-words", type=int, default=25, help="one shared sentence this long is enough to pair")
args = ap.parse_args()
out_dir = args.out or args.base + "/embeddings"

# ── 1. Entries (same loading as embed_windows.py) and window index ─────
nb = json.load(open(args.base + "/chunk_classify.ipynb", encoding="utf-8"))
src = {c["id"]: "".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"}
g = {}
with contextlib.redirect_stdout(io.StringIO()):
    exec(src["config"], g)
    exec(src["load-data"], g)
entries = g["entries_with_body"]
N = len(entries)
print(f"{N} entries")

for name in ("window_index.parquet", "window_index.csv.gz"):
    p = os.path.join(out_dir, name)
    if os.path.exists(p):
        idx = pd.read_parquet(p) if name.endswith(".parquet") else pd.read_csv(p)
        break
else:
    sys.exit("STOP: no window_index found. Run fix_output.py first.")
if idx["row"].max() >= N:
    sys.exit("STOP: window_index has rows beyond today's entry list. Did the data change?")
print(f"{len(idx)} windows in window_index")


def _clean(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() == "nan" else s


ESC_U = re.compile(r"\\u[0-9a-fA-F]{4}")              # literal escape codes in the old scrape: \u2019 ...
ESC_C = re.compile(r"\\[nrt]")                         # ... and \n \t \r
NONALNUM = re.compile(r"[^a-z0-9]+")


def decode(s):
    return ESC_C.sub(" ", ESC_U.sub("", s))


SEG = re.compile(r'(?<=[.!?])\s*(?=[A-Z"])|\s*\n\s*')    # sentences AND line breaks (signatures sit on their own lines)


def segments(s):
    """Sentences/lines of >= 3 words, as letters-and-digits strings."""
    out = []
    for x in SEG.split(ESC_C.sub("\n", ESC_U.sub("", s))):
        if x and len(x.split()) >= 3:
            n = NONALNUM.sub("", x.lower())
            if len(n) >= 8:
                out.append(n)
    return out


def sq(s):
    """Letters and digits only. Robust to punctuation, garbled characters (it¢s / it\u2019s / it's),
    and words glued together in one scrape but not the other (AlanFrom / Alan From)."""
    return NONALNUM.sub("", decode(s).lower())


MIN_CHARS = 20                                          # shorter windows are never matched
text = [_clean(e.get("Journal Story")) for e in entries]
ntext = [sq(t) for t in text]
is_new = np.array([bool(_clean(e.get("Hiker_entries_link"))) for e in entries])


def keep_score(r):   # same preference as fix_output.py
    e = entries[r]
    return (bool(_clean(e.get("Hiker_entries_link"))), bool(_clean(e.get("Start location"))), len(ntext[r]), -r)


canonical = idx.groupby("row")["canonical_row"].first().reindex(range(N))
canonical = canonical.fillna(pd.Series(range(N))).astype(int).to_numpy()
live = canonical == np.arange(N)                        # whole-entry copies take no part in pairing

# ── 2. Pair rows that share rare sentences ─────────────────────────────
BOUNDARY = re.compile(r'(?<=[.!?])\s*(?=[A-Z"])')       # same splitter as the windows
hs, rs, long_flag = array("q"), array("q"), array("b")
for r in range(N):
    if not live[r] or not text[r]:
        continue
    seen = set()
    for s in BOUNDARY.split(decode(text[r])):
        w = len(s.split())
        if w < args.min_words:
            continue
        n = sq(s)
        if len(n) < MIN_CHARS:
            continue
        h = hash(n)
        if h in seen:
            continue
        seen.add(h)
        hs.append(h); rs.append(r); long_flag.append(w >= args.long_words)
hs, rs, long_flag = np.frombuffer(hs, dtype=np.int64), np.frombuffer(rs, dtype=np.int64), np.frombuffer(long_flag, dtype=np.int8)
order = np.argsort(hs, kind="stable")
hs, rs, long_flag = hs[order], rs[order], long_flag[order]
print(f"{len(hs)} sentences hashed")

shared = defaultdict(lambda: [0, 0])                    # (a, b) -> [n shared sentences, n long ones]
starts = np.flatnonzero(np.r_[True, hs[1:] != hs[:-1]])
ends = np.r_[starts[1:], len(hs)]
for a0, b0 in zip(starts, ends):
    n = b0 - a0
    if n < 2 or n > args.max_rows:
        continue
    grp = sorted(set(rs[a0:b0].tolist()))
    lg = bool(long_flag[a0])
    for i in range(len(grp)):
        for j in range(i + 1, len(grp)):
            v = shared[(grp[i], grp[j])]
            v[0] += 1; v[1] += lg
pairs = {k: v for k, v in shared.items() if v[0] >= 2 or v[1] >= 1}
del shared
print(f"{len(pairs)} row pairs share enough sentences")

# identical short text (e.g. one-line "zero day" posts): pair only when neighbours are paired too
by_text = defaultdict(list)
for r in range(N):
    if live[r] and ntext[r]:
        by_text[hash(ntext[r])].append(r)
added = 0
paired = set(pairs)
for grp in by_text.values():
    if not 2 <= len(grp) <= args.max_rows:
        continue
    for i in range(len(grp)):
        for j in range(i + 1, len(grp)):
            a, b = grp[i], grp[j]
            if (a, b) in paired:
                continue
            if any(((a + d, b + d) in paired) for d in (-2, -1, 1, 2)):
                pairs[(a, b)] = [0, 0]
                added += 1
print(f"{added} identical-short-text pairs added because their neighbours are paired")

# ── Boilerplate: lines/sentences found in >= 3 entries (signatures, sign-off quotes, site text) ──
bh = array("q")
for r in range(N):
    if live[r] and text[r]:
        for h in {hash(x) for x in segments(text[r])}:
            bh.append(h)
u, c = np.unique(np.frombuffer(bh, dtype=np.int64), return_counts=True)
boiler = set(u[c >= 3].tolist())
del bh, u, c
print(f"{len(boiler)} boilerplate lines/sentences (in >= 3 entries)")

# ── 3. Mark windows of the lower-ranked row that are contained in the higher-ranked row ──
idx = idx.sort_values(["row", "start"]).reset_index(drop=True)
row_first = idx.groupby("row").indices                  # row -> positions in idx
wtext = {}


from functools import lru_cache


@lru_cache(maxsize=50000)
def windows_of(r):                                     # normalized once per row, reused across pairs
    pos = row_first.get(r, [])
    return pos, [sq(text[r][a:e]) for a, e in zip(idx["start"].to_numpy()[pos], idx["end"].to_numpy()[pos])]


keep = np.ones(len(idx), dtype=bool)
reason = np.array(["kept"] * len(idx), dtype=object)
covered_by = np.full(len(idx), -1, dtype=np.int64)

dead = ~live[idx["row"].to_numpy()]
keep[dead] = False
reason[dead] = "duplicate entry (row != canonical_row)"

score = {}
lines = []
higher = defaultdict(list)                              # low row -> higher-ranked partners
for (a, b), (n_sh, n_long) in pairs.items():
    sa = score.setdefault(a, keep_score(a)); sb = score.setdefault(b, keep_score(b))
    hi, lo = (a, b) if sa > sb else (b, a)
    higher[lo].append(hi)
    pos_lo, w_lo = windows_of(lo)
    pos_hi, w_hi = windows_of(hi)
    lines.append({"row_high": hi, "row_low": lo, "high_is_new_scrape": bool(is_new[hi]),
                  "low_is_new_scrape": bool(is_new[lo]), "shared_sentences": n_sh,
                  "shared_long_sentences": n_long,
                  "low_windows": len(w_lo),
                  "low_windows_found_in_high": int(sum(len(w) >= MIN_CHARS and w in ntext[hi] for w in w_lo)),
                  "high_windows": len(w_hi),
                  "high_windows_found_in_low": int(sum(len(w) >= MIN_CHARS and w in ntext[lo] for w in w_hi))})

starts_arr, ends_arr = idx["start"].to_numpy(), idx["end"].to_numpy()
for lo, his in higher.items():
    his = sorted(set(his))
    pos_lo, w_lo = windows_of(lo)
    for p, w in zip(pos_lo, w_lo):
        if not keep[p] or len(w) < MIN_CHARS:
            continue
        hit = next((h for h in his if w in ntext[h]), None)
        if hit is None:
            # window mixes copied text with other parts: covered when every sentence/line is either found
            # in a higher-ranked partner or is boilerplate (signature, sign-off quote), and at least one
            # is found in a partner. Spans over two partner days are covered the same way.
            raw = text[lo][starts_arr[p]:ends_arr[p]]
            segs = segments(raw)
            found = [next((h for h in his if x in ntext[h]), None) for x in segs]
            if any(f is not None for f in found) and all(f is not None or hash(x) in boiler
                                                         for x, f in zip(segs, found)):
                hit = next(f for f in found if f is not None)
        if hit is not None:
            keep[p] = False
            reason[p] = "text found in a higher-ranked row"
            covered_by[p] = hit
windows_of.cache_clear()

# ── 3b. Text repeated inside the same entry (old scrape often repeats an entry's ending/signature) ──
n_rep = 0
for r, pos in row_first.items():
    if not live[r] or len(pos) < 2:
        continue
    full, t = ntext[r], text[r]
    prev_a, prefix = 0, 0                              # prefix = len(sq(t[:a])), kept as a running total
    for p in pos:                                      # positions are sorted by start
        a = starts_arr[p]
        prefix += len(sq(t[prev_a:a]))
        prev_a = a
        if a == 0 or not keep[p]:
            continue
        w = sq(t[a:ends_arr[p]])
        if len(w) < MIN_CHARS or len(w) > prefix:
            continue
        first = full.find(w)
        if first != -1 and first + len(w) <= prefix:
            keep[p] = False
            reason[p] = "repeated earlier in the same entry"
            n_rep += 1
print(f"{n_rep} windows repeat text that appears earlier in the same entry")

# ── 4. Outputs ──────────────────────────────────────────────────────────
res = pd.DataFrame({"window_id": idx["window_id"], "block": idx["block"], "i": idx["i"], "row": idx["row"],
                    "keep": keep, "reason": reason, "covered_by_row": covered_by})
try:
    res.to_parquet(os.path.join(out_dir, "window_keep.parquet"), index=False)
    wrote = "window_keep.parquet"
except ImportError:
    res.to_csv(os.path.join(out_dir, "window_keep.csv.gz"), index=False)
    wrote = "window_keep.csv.gz"
pp = pd.DataFrame(lines)
pp.to_csv(os.path.join(out_dir, "row_pairs.csv"), index=False, encoding="utf-8")

row_new = is_new[res["row"].to_numpy()]
kind = np.where(row_new, "new scrape", "old scrape")
rep = ["Window-level overlap check", ""]
for k in ("new scrape", "old scrape"):
    m = kind == k
    rep.append(f"{k}: {m.sum()} windows, kept {int(keep[m].sum())} ({keep[m].mean():.1%})")
rep.append(f"all: {len(res)} windows, kept {int(keep.sum())} ({keep.mean():.1%})")
rep.append("")
for k, v in pd.Series(reason).value_counts().items():
    rep.append(f"{v:>10}  {k}")
if len(pp):
    full = pp[pp.low_windows_found_in_high == pp.low_windows]
    part = pp[(pp.low_windows_found_in_high > 0) & (pp.low_windows_found_in_high < pp.low_windows)]
    none = pp[(pp.low_windows_found_in_high == 0) & (pp.low_windows > 0)]
    cross = pp[pp.high_is_new_scrape != pp.low_is_new_scrape]
    rep += ["", f"{len(pp)} paired rows ({len(cross)} new-vs-old scrape)",
            f"  lower row fully contained in higher row:   {len(full)}",
            f"  lower row partly contained (rest kept):    {len(part)}",
            f"  paired but no window contained (check):    {len(none)}  <- shared sentences only; "
            f"look at a few in row_pairs.csv"]
open(os.path.join(out_dir, "dedupe_report.txt"), "w", encoding="utf-8").write("\n".join(rep) + "\n")
print("\n".join(rep))
print(f"\nwrote {wrote}, row_pairs.csv, dedupe_report.txt")
