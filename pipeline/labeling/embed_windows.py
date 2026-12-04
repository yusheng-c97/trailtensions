"""Embed every journal entry as overlapping 3-sentence windows with qwen3-embedding:8b.

Uses the same entries and row numbers as chunk_classify.ipynb (row = index in entries_with_body),
so the scores can be joined to pass 1 / pass 2 results.

Resumable: work is saved in blocks of entries; re-running skips finished blocks.

Output folder (default data/embeddings/):
  block_XXXXX.npz   per window: rows, starts, ends (character offsets into "Journal Story"),
                    emb (float16, 1024 dims, normalized), score (best similarity to any query),
                    best_q (index of that query in queries.json)
  queries.json      instruction + queries used for score/best_q
  entry_scores.csv  one row per entry, sorted by max_score (written when all blocks are done)

Embeddings are kept, so the queries can be changed later and re-scored without re-embedding.
Stop the LLM first (ollama stop gemma4:31b): both models together don't fit in GPU memory.

Usage:
  python embed_windows.py                                  # full run
  python embed_windows.py --out X --block-size 100 --max-blocks 2   # quick test
"""
import argparse, io, contextlib, json, math, os, re, subprocess, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from tqdm import tqdm

BASE = os.environ.get("TT_DATA", "data")     # folder with the journal CSV and label outputs
ap = argparse.ArgumentParser()
ap.add_argument("--out", default=BASE + "/embeddings")
ap.add_argument("--block-size", type=int, default=2000, help="entries per saved block")
ap.add_argument("--max-blocks", type=int, default=None, help="stop after this many new blocks (testing)")
ap.add_argument("--batch", type=int, default=16, help="windows per request")
ap.add_argument("--workers", type=int, default=4, help="parallel requests (needs OLLAMA_NUM_PARALLEL >= this)")
ap.add_argument("--limit-entries", type=int, default=None, help="only the first N entries (testing)")
ap.add_argument("--no-sound", action="store_true", help="no alarm on crash / chime when finished")
ap.add_argument("--alarm-minutes", type=float, default=60, help="how long the crash alarm repeats")
args = ap.parse_args()

# ── Sounds: alarm if the run stops with an error, chime when it finishes ──
import sys, winsound


def beep(freq, ms):
    try:
        winsound.Beep(freq, ms)
    except Exception:
        pass


def chime():
    if not args.no_sound:
        try:
            winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS)
        except Exception:
            pass


def alarm_on_crash(exc_type, exc, tb):
    sys.__excepthook__(exc_type, exc, tb)
    if issubclass(exc_type, KeyboardInterrupt) or args.no_sound:   # you stopped it yourself: no alarm
        return
    print("\n*** The embedding run STOPPED with an error (see above). Finished blocks are saved; "
          "re-run the same command to continue.")
    print(f"*** Alarm repeats every 10 s for up to {args.alarm_minutes:g} min - press Ctrl+C to silence.", flush=True)
    end = time.time() + args.alarm_minutes * 60
    try:
        while time.time() < end:
            for _ in range(3):
                beep(1200, 300)
                time.sleep(0.1)
            time.sleep(10)
    except KeyboardInterrupt:
        pass


sys.excepthook = alarm_on_crash

MODEL = "qwen3-embedding:8b"
URL = "http://127.0.0.1:11434/api/embed"
DIM = 1024          # keep the first 1024 of 4096 dims (Qwen3 is trained for this), then re-normalize
MAX_WORDS = 120     # windows longer than this (text without sentence punctuation) are split into 100-word pieces

# ── Same entries and row numbers as the notebook ───────────────────────
nb = json.load(open(BASE + "/chunk_classify.ipynb", encoding="utf-8"))
src = {c["id"]: "".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"}
g = {}
with contextlib.redirect_stdout(io.StringIO()):
    exec(src["config"], g)
    exec(src["load-data"], g)
entries = g["entries_with_body"][:args.limit_entries] if args.limit_entries else g["entries_with_body"]
print(f"{len(entries)} entries (same rows as the notebook)")

# ── Windows: 3 sentences, step 2 (overlapping) ─────────────────────────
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


# ── Embedding requests ─────────────────────────────────────────────────
OLLAMA_APP = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama app.exe")
MAX_WAIT = 30 * 60          # keep retrying for up to 30 minutes before giving up
_restart_lock = threading.Lock()
_last_restart = [0.0]


def ollama_up():
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=5).read()
        return True
    except Exception:
        return False


def start_ollama():
    """Start the Ollama app if the server is down (at most once every 2 minutes, from one thread)."""
    with _restart_lock:
        if ollama_up() or time.time() - _last_restart[0] < 120:
            return
        _last_restart[0] = time.time()
        if not os.path.exists(OLLAMA_APP):
            tqdm.write(f"Ollama is not running and {OLLAMA_APP} was not found - please start Ollama.")
            return
        tqdm.write(f"[{time.strftime('%H:%M:%S')}] Ollama is not running - starting it...")
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:   # detach from this terminal so closing it doesn't stop Ollama
            subprocess.Popen([OLLAMA_APP], creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, close_fds=True)
        except OSError:
            subprocess.Popen([OLLAMA_APP], creationflags=flags, close_fds=True)


def embed_batch(texts):
    body = json.dumps({"model": MODEL, "input": texts, "keep_alive": "30m"}).encode()
    start, attempt, last = time.time(), 0, None
    while True:
        try:
            req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                e = np.array(json.loads(r.read())["embeddings"], dtype=np.float32)
            e = e[:, :DIM]
            return e / np.linalg.norm(e, axis=1, keepdims=True)
        except Exception as ex:
            last, attempt = ex, attempt + 1
            if time.time() - start > MAX_WAIT:
                raise RuntimeError(f"embedding failed for {MAX_WAIT // 60} minutes: {last}. "
                                   f"Finished blocks are saved; re-run to continue.")
            if not ollama_up():
                start_ollama()
            wait = min(60, 5 * attempt)
            if attempt in (1, 3) or attempt % 10 == 0:
                tqdm.write(f"[{time.strftime('%H:%M:%S')}] request failed ({type(ex).__name__}: {ex}); "
                           f"retrying in {wait}s (attempt {attempt})")
            time.sleep(wait)


def embed_all(texts, pool, bar=None):
    if not texts:
        return np.zeros((0, DIM), np.float32)
    batches = [texts[i:i + args.batch] for i in range(0, len(texts), args.batch)]
    out = []
    for batch, e in zip(batches, pool.map(embed_batch, batches)):
        out.append(e)
        if bar is not None:
            bar.update(len(batch))
    return np.vstack(out)


# ── Queries ────────────────────────────────────────────────────────────
Q = json.load(open(BASE + "/embedding_queries.json", encoding="utf-8"))
queries = [[cat, q] for cat, qs in Q["queries"].items() for q in qs]
os.makedirs(args.out, exist_ok=True)
qpath = os.path.join(args.out, "queries.json")
qinfo = {"instruction": Q["instruction"], "queries": queries}
if os.path.exists(qpath) and json.load(open(qpath, encoding="utf-8")) != qinfo:
    print("WARNING: queries changed since earlier blocks were saved; their score/best_q use the old "
          "queries (embeddings are still valid - re-score later).")
json.dump(qinfo, open(qpath, "w", encoding="utf-8"), indent=1, ensure_ascii=False)

pool = ThreadPoolExecutor(args.workers)
Qe = embed_all([f"Instruct: {Q['instruction']}\nQuery: {q}" for _, q in queries], pool)
print(f"{len(queries)} queries embedded")

# ── Main loop ──────────────────────────────────────────────────────────
n_blocks = math.ceil(len(entries) / args.block_size)
bpath = lambda b: os.path.join(args.out, f"block_{b:05d}.npz")
todo = [b for b in range(n_blocks) if not os.path.exists(bpath(b))]
print(f"{n_blocks} blocks of {args.block_size} entries: {n_blocks - len(todo)} done, {len(todo)} to do\n")
if args.max_blocks:
    todo = todo[:args.max_blocks]

block_entries = lambda b: min((b + 1) * args.block_size, len(entries)) - b * args.block_size
already = sum(block_entries(b) for b in range(n_blocks) if os.path.exists(bpath(b)))
target = already + sum(block_entries(b) for b in todo)

# Top bar: all entries (rate and ETA cover this run). Bottom bar: windows in the current block.
overall = tqdm(total=target, initial=already, unit="entry", desc="Entries", position=0,
               dynamic_ncols=True, smoothing=0.05)
t0 = time.time()
n_win = 0
for k, b in enumerate(todo, start=1):
    rows, starts, ends, texts = [], [], [], []
    for r in range(b * args.block_size, b * args.block_size + block_entries(b)):
        text = entries[r].get("Journal Story", "")
        for a, e in windows(text):
            rows.append(r); starts.append(a); ends.append(e); texts.append(text[a:e])
    inner = tqdm(total=len(texts), unit="win", desc=f"Block {b}/{n_blocks - 1}", position=1,
                 leave=False, dynamic_ncols=True)
    E = embed_all(texts, pool, inner)
    inner.close()
    S = E @ Qe.T if len(E) else np.zeros((0, len(queries)), np.float32)
    tmp = bpath(b)[:-4] + ".tmp.npz"
    np.savez(tmp, rows=np.array(rows, np.int32), starts=np.array(starts, np.int32),
             ends=np.array(ends, np.int32), emb=E.astype(np.float16),
             score=(S.max(axis=1) if len(S) else np.zeros(0)).astype(np.float16),
             best_q=(S.argmax(axis=1) if len(S) else np.zeros(0)).astype(np.int16))
    os.replace(tmp, bpath(b))

    n_win += len(texts)
    overall.update(block_entries(b))
    overall.set_postfix_str(f"{n_win/(time.time() - t0):.0f} windows/s, block {b} saved")
overall.close()

# ── Entry scores (when everything is done) ─────────────────────────────
if all(os.path.exists(bpath(b)) for b in range(n_blocks)):
    import pandas as pd
    parts = []
    for b in range(n_blocks):
        z = np.load(bpath(b))
        parts.append(pd.DataFrame({"row": z["rows"], "score": z["score"].astype(np.float32),
                                   "best_q": z["best_q"], "start": z["starts"], "end": z["ends"]}))
    df = pd.concat(parts, ignore_index=True)
    best = df.loc[df.groupby("row")["score"].idxmax()].set_index("row")
    counts = df.groupby("row").size()
    out = pd.DataFrame({"row": range(len(entries))})
    out["entry_link"] = [e.get("Hiker_entries_link", "") for e in entries]
    out["n_windows"] = out["row"].map(counts).fillna(0).astype(int)
    out["max_score"] = out["row"].map(best["score"]).fillna(-1.0)
    out["best_category"] = out["row"].map(best["best_q"]).map(lambda i: queries[int(i)][0] if i == i else "")
    out["best_query"] = out["row"].map(best["best_q"]).map(lambda i: queries[int(i)][1] if i == i else "")
    out["best_window"] = [entries[r]["Journal Story"][int(best.at[r, "start"]):int(best.at[r, "end"])][:300]
                          if r in best.index else "" for r in out["row"]]
    out = out.sort_values("max_score", ascending=False)
    out.to_csv(os.path.join(args.out, "entry_scores.csv"), index=False, encoding="utf-8")
    print(f"\nAll blocks done. Wrote {os.path.join(args.out, 'entry_scores.csv')} ({len(out)} entries).")
    chime()
else:
    print("\nNot all blocks done yet; re-run to continue (finished blocks are skipped).")
