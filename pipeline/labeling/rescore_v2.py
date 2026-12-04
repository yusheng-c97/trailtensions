"""Score the KEPT windows against the v2 queries and pick candidate windows for the v2 extraction.

No re-embedding: only the queries are embedded (same model and format as embed_windows.py), then
compared with the vectors already stored in block_XXXXX.npz. Windows dropped by dedupe_windows.py
(window_keep: keep == False) are skipped, so duplicates never become candidates.

Run AFTER the final dedupe_windows.py run. Stop the LLM first (ollama stop gemma4:31b).

Inputs (in --out, default <base>/embeddings)
  block_XXXXX.npz, window_keep.parquet (or .csv.gz), window_index.parquet (or .csv.gz)
  queries_v2.json in <base> (or pass --queries)

Outputs (in --out)
  queries_v2_used.json     the exact query texts and instructions embedded
  candidates_v2.parquet    one row per (query, rank): query_id, category, kind (depreciative|topic), rank,
                           score, window_id, row, start, end        (.csv.gz without pyarrow)
  candidate_windows_v2.csv one row per unique candidate window: window_id, row, start, end, best score,
                           best category, kind, how many queries retrieved it, all categories that did
                           -> this is the input list for the v2 extraction
  rescore_report.txt       counts per category, union size, overlap between categories

Usage
  python rescore_v2.py                     # top 500 per query in each 5-year bin
  python rescore_v2.py --k-per-bin 400

Selection and order
  * Candidates are chosen per 5-year bin (counted back from the newest year), so recent years with
    fewer journals still get their share instead of being crowded out by busy older years.
  * candidate_windows_v2.csv is sorted by priority = rank/k_per_bin + years_ago/years_per_step
    (lower = first). The newest year's best windows come first; a window 5 years older at rank 1 ties
    with a newest-year window at the last rank. Run the extraction in this order.
"""
import argparse, contextlib, glob, io, json, os, re, time, urllib.request

import numpy as np
import pandas as pd

BASE = os.environ.get("TT_DATA", "data")     # folder with the journal CSV and label outputs
ap = argparse.ArgumentParser()
ap.add_argument("--base", default=BASE)
ap.add_argument("--out", default=None)
ap.add_argument("--queries", default=None, help="default <base>/queries_v2.json")
ap.add_argument("--k-per-bin", type=int, default=500, help="windows kept per query in EACH 5-year bin")
ap.add_argument("--bin-years", type=int, default=5, help="width of the year bins (Marion: 5)")
ap.add_argument("--years-per-step", type=float, default=5,
                help="priority: this many years older counts as much as going from rank 1 to the last rank")
ap.add_argument("--test-random-queries", action="store_true", help=argparse.SUPPRESS)
args = ap.parse_args()
out_dir = args.out or args.base + "/embeddings"
qfile = args.queries or os.path.join(args.base, "queries_v2.json")

MODEL = "qwen3-embedding:8b"           # must match embed_windows.py
URL = "http://127.0.0.1:11434/api/embed"
DIM = 1024


def embed(texts):
    if args.test_random_queries:
        e = np.random.default_rng(0).standard_normal((len(texts), DIM)).astype(np.float32)
    else:
        body = json.dumps({"model": MODEL, "input": texts, "keep_alive": "30m"}).encode()
        for attempt in range(10):
            try:
                req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=600) as r:
                    e = np.array(json.loads(r.read())["embeddings"], dtype=np.float32)
                break
            except Exception as ex:
                print(f"embedding request failed ({ex}); is Ollama running? retrying in 10 s")
                time.sleep(10)
        else:
            raise SystemExit("STOP: could not reach Ollama. Start it and stop gemma first, then re-run.")
    e = e[:, :DIM]                                     # same truncation + re-normalization as embed_windows.py
    return e / np.linalg.norm(e, axis=1, keepdims=True)


# ── Queries ────────────────────────────────────────────────────────────
Q = json.load(open(qfile, encoding="utf-8"))
qs = [(c, t, "depreciative", Q["instruction"]) for c, t in Q["queries"]]
qs += [(c, t, "topic", Q["topic_instruction"]) for c, t in Q.get("topic_queries", [])]
texts = [f"Instruct: {ins}\nQuery: {t}" for _, t, _, ins in qs]   # same format as embed_windows.py
Qe = embed(texts)
json.dump([{"query_id": i, "category": c, "kind": k, "query": t, "instruction": ins}
           for i, (c, t, k, ins) in enumerate(qs)],
          open(os.path.join(out_dir, "queries_v2_used.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
print(f"{len(qs)} queries embedded ({sum(k == 'topic' for _, _, k, _ in qs)} topic)")


# ── Which windows to score ────────────────────────────────────────────
def read(name):
    for ext, fn in ((".parquet", pd.read_parquet), (".csv.gz", pd.read_csv)):
        p = os.path.join(out_dir, name + ext)
        if os.path.exists(p):
            return fn(p)
    raise SystemExit(f"STOP: {name} not found in {out_dir}")


wk = read("window_keep")[["window_id", "block", "i", "keep"]]
wi = read("window_index")[["window_id", "row", "start", "end"]]
wk = wk.merge(wi, on="window_id", how="left")
print(f"{int(wk.keep.sum())} of {len(wk)} windows kept for scoring")

# year of each entry (loaded exactly like embed_windows.py)
nb = json.load(open(args.base + "/chunk_classify.ipynb", encoding="utf-8"))
src = {c["id"]: "".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"}
g_ = {}
with contextlib.redirect_stdout(io.StringIO()):
    exec(src["config"], g_)
    exec(src["load-data"], g_)
entries = g_["entries_with_body"]


def year_of(e):
    for k in ("year", "Journal Date", "date"):
        m = re.search(r"(19|20)\d{2}", str(e.get(k, "")))
        if m:
            return int(m.group(0))
    return -1


years = np.array([year_of(e) for e in entries])
del entries, g_
wk["year"] = years[wk["row"].to_numpy()]
newest = int(wk.loc[wk.keep & (wk.year > 0), "year"].max())
wk["years_ago"] = np.where(wk.year > 0, newest - wk.year, -1)
wk["bin"] = np.where(wk.year > 0, wk.years_ago // args.bin_years, -1)
nbins = int(wk.bin.max()) + 1
bin_label = {b: f"{newest - args.bin_years * b - args.bin_years + 1}-{newest - args.bin_years * b}" for b in range(nbins)}
print(f"newest year {newest}; {nbins} bins of {args.bin_years} years; "
      f"{int((wk.keep & (wk.year < 0)).sum())} kept windows without a year are skipped")
by_block = {b: g.sort_values("i") for b, g in wk[wk.keep & (wk.bin >= 0)].groupby("block")}

# ── Score block by block, keep the running top K per query in each bin ──
K, nq = args.k_per_bin, len(qs)
top_s = {b: np.full((nq, 0), -np.inf, np.float32) for b in range(nbins)}
top_w = {b: np.zeros((nq, 0), np.int64) for b in range(nbins)}          # index into wk
files = sorted(glob.glob(os.path.join(out_dir, "block_*.npz")))
t0 = time.time()
for n, f in enumerate(files, 1):
    blk = int(re.search(r"block_(\d+)\.npz$", f).group(1))
    g = by_block.get(blk)
    if g is None or not len(g):
        continue
    z = np.load(f)
    E = z["emb"][g["i"].to_numpy()].astype(np.float32)
    S = (E @ Qe.T).T                          # nq x n
    idx, gb = g.index.to_numpy(), g["bin"].to_numpy()
    for b in np.unique(gb):
        m = gb == b
        s_all = np.concatenate([top_s[b], S[:, m]], axis=1)
        w_all = np.concatenate([top_w[b], np.broadcast_to(idx[m], (nq, int(m.sum())))], axis=1)
        if s_all.shape[1] > K:
            part = np.argpartition(-s_all, K - 1, axis=1)[:, :K]
            top_s[b] = np.take_along_axis(s_all, part, axis=1)
            top_w[b] = np.take_along_axis(w_all, part, axis=1)
        else:
            top_s[b], top_w[b] = s_all, w_all.copy()
    if n % 20 == 0:
        print(f"  {n}/{len(files)} blocks scored ({time.time() - t0:.0f} s)")

# ── Outputs ────────────────────────────────────────────────────────────
rows = []
for b in range(nbins):
    for q in range(nq):
        o = np.argsort(-top_s[b][q])
        for r, j in enumerate(o, 1):
            rows.append((q, b, r, float(top_s[b][q, j]), int(top_w[b][q, j])))
cand = pd.DataFrame(rows, columns=["query_id", "bin", "rank", "score", "wk_index"])
cand["category"] = cand.query_id.map(lambda q: qs[q][0])
cand["kind"] = cand.query_id.map(lambda q: qs[q][2])
cand = cand.join(wk[["window_id", "row", "start", "end", "year", "years_ago"]], on="wk_index").drop(columns="wk_index")
cand["years_label"] = cand["bin"].map(bin_label)
cand["priority"] = (cand["rank"] - 1) / K + cand["years_ago"] / args.years_per_step
cand = cand[["query_id", "category", "kind", "bin", "years_label", "rank", "score", "priority",
             "window_id", "row", "start", "end", "year"]]
try:
    cand.to_parquet(os.path.join(out_dir, "candidates_v2.parquet"), index=False)
except ImportError:
    cand.to_csv(os.path.join(out_dir, "candidates_v2.csv.gz"), index=False)

best = cand.sort_values("priority").drop_duplicates("window_id")       # a window's best (lowest) priority
agg = cand.groupby("window_id").agg(n_queries=("query_id", "nunique"), max_score=("score", "max"),
                                    categories=("category", lambda x: ";".join(sorted(set(x)))))
uni = best[["window_id", "row", "start", "end", "year", "years_label", "priority", "category", "kind", "rank"]].rename(
    columns={"category": "category_at_priority", "rank": "rank_at_priority"}).join(agg, on="window_id")
uni = uni.sort_values(["priority", "max_score"], ascending=[True, False]).reset_index(drop=True)
uni.insert(0, "order", np.arange(1, len(uni) + 1))
uni.to_csv(os.path.join(out_dir, "candidate_windows_v2.csv"), index=False, encoding="utf-8")

rep = [f"v2 rescoring: {nq} queries, top {K} kept windows per query in each {args.bin_years}-year bin", "",
       f"unique candidate windows: {len(uni)}  <- input to the v2 extraction, in 'order'",
       f"  from depreciative queries: {cand[cand.kind == 'depreciative'].window_id.nunique()}",
       f"  from topic queries:        {cand[cand.kind == 'topic'].window_id.nunique()}",
       f"unique entries: {uni.row.nunique()}", "",
       "per bin: unique windows, unique entries, available kept windows in that bin"]
for b in range(nbins):
    u = uni[uni.years_label == bin_label[b]]
    avail = int((wk.keep & (wk.bin == b)).sum())
    rep.append(f"  {bin_label[b]:<11} {len(u):>8} {u.row.nunique():>8} {avail:>10}")
rep += ["", "extraction order checkpoints (how far down the list each bin is fully done):"]
for frac in (0.1, 0.25, 0.5, 0.75):
    cut = uni.iloc[: int(len(uni) * frac)]
    done = ", ".join(f"{bin_label[b]}: {(cut.years_label == bin_label[b]).sum() / max((uni.years_label == bin_label[b]).sum(), 1):.0%}"
                     for b in range(nbins))
    rep.append(f"  after {frac:.0%} of the list -> {done}")
rep += ["", "per category: unique windows, lowest score in the top K (median over its queries and bins)"]
for c, g in cand.groupby("category"):
    cut = g.groupby(["query_id", "bin"]).score.min().median()
    rep.append(f"  {c:<28} {g.window_id.nunique():>7}   {cut:.3f}")
open(os.path.join(out_dir, "rescore_report.txt"), "w", encoding="utf-8").write("\n".join(rep) + "\n")
print("\n".join(rep))
print("\nwrote candidates_v2, candidate_windows_v2.csv, rescore_report.txt, queries_v2_used.json")
