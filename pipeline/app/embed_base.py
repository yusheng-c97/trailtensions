"""embed_base.py: embed every behavior and decision moment in the shared base, for selection by meaning (GPU).

Version 1.0 (2026-11-26). Same model and settings as embed_windows.py: qwen3-embedding:8b, first 1024 dims,
re-normalized, stored as float16.
Text embedded:  behavior = description + reason;  moment = description + options + reason.
Output (next to the database, in embeddings/):
  behaviors.npy + behaviors_ids.json, moments.npy + moments_ids.json   (row i of the .npy = id i of the .json)
  parts/   finished chunks, so a stopped run resumes where it stopped
Unloads gemma first (both models together don't fit in GPU memory).

Usage:  ollama pull qwen3-embedding:8b      (once)
        py -3.13 -X utf8 embed_base.py
"""
import argparse, json, os, sqlite3, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from tqdm import tqdm

VERSION = "embed_base 1.1"
ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "trailtensions.db"))
ap.add_argument("--url", default="http://127.0.0.1:11434")
ap.add_argument("--model", default="qwen3-embedding:8b")
ap.add_argument("--batch", type=int, default=64)
ap.add_argument("--workers", type=int, default=3)
ap.add_argument("--chunk", type=int, default=5000)
args = ap.parse_args()
DIM = 1024
OUT = os.path.join(os.path.dirname(args.db), "embeddings")
PARTS = os.path.join(OUT, "parts")
os.makedirs(PARTS, exist_ok=True)
print(VERSION)


def post(path, body, timeout=600):
    req = urllib.request.Request(args.url + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


try:
    with urllib.request.urlopen(args.url + "/api/tags", timeout=20) as r:
        models = [m["name"] for m in json.loads(r.read()).get("models", [])]
except Exception as ex:
    raise SystemExit(f"STOP: Ollama is not answering at {args.url} ({ex}). Start Ollama first.")
if args.model not in models:
    raise SystemExit(f"STOP: {args.model} is not in Ollama. Run: ollama pull {args.model}")
for m in models:
    if m.startswith("gemma"):
        try:
            post("/api/generate", {"model": m, "keep_alive": 0}, timeout=60)
        except Exception:
            pass
print(f"Ollama OK, {args.model} present; other models unloaded.")
if not os.path.exists(args.db):
    raise SystemExit(f"STOP: {args.db} not found. Run build_base.py first.")
con = sqlite3.connect(args.db)
base = dict(con.execute("SELECT key, value FROM meta").fetchall()).get("base_version")


def j(*xs):
    return " ".join(x.strip() for x in xs if x and x.strip())


SETS = {
    "behaviors": [(i, j(d, ("Reason: " + r) if r else "")) for i, d, r in
                  con.execute("SELECT bid, description, reason FROM behaviors ORDER BY bid")],
    "moments": [(i, j(d, ("Options: " + o) if o else "", ("Reason: " + r) if r else "")) for i, d, o, r in
                con.execute("SELECT mid, description, options, reason FROM moments ORDER BY mid")],
}
print(", ".join(f"{k} {len(v)}" for k, v in SETS.items()) + f"  ({base})")


def embed(texts):
    for attempt in range(1, 11):
        try:
            e = np.array(post("/api/embed", {"model": args.model, "input": texts, "keep_alive": "30m"})["embeddings"],
                         dtype=np.float32)[:, :DIM]
            return (e / np.linalg.norm(e, axis=1, keepdims=True)).astype(np.float16)
        except Exception as ex:
            if attempt == 10:
                raise RuntimeError(f"embedding failed 10 times: {ex}. Finished chunks are saved; re-run to continue.")
            time.sleep(min(60, 5 * attempt))


pool = ThreadPoolExecutor(args.workers)
for name, items in SETS.items():
    ids = [i for i, _ in items]
    import hashlib                         # chunks stay valid across base rebuilds as long as the ids are the same
    sig = hashlib.sha1("\n".join(f"{i}\t{t}" for i, t in items).encode("utf-8")).hexdigest()
    sigp = os.path.join(PARTS, f"{name}.signature")
    if os.path.exists(sigp) and open(sigp).read() != sig:       # base was rebuilt: old chunks don't match
        for f in os.listdir(PARTS):
            if f.startswith(name + "_"):
                os.remove(os.path.join(PARTS, f))
    open(sigp, "w").write(sig)
    chunks = list(range(0, len(items), args.chunk))
    todo = [c for c in chunks if not os.path.exists(os.path.join(PARTS, f"{name}_{c:07d}.npy"))]
    bar = tqdm(total=len(items), initial=len(items) - sum(min(args.chunk, len(items) - c) for c in todo),
               unit="text", desc=f"Embedding {name}", dynamic_ncols=True)
    for c in todo:
        texts = [t or "(empty)" for _, t in items[c:c + args.chunk]]
        batches = [texts[k:k + args.batch] for k in range(0, len(texts), args.batch)]
        out = []
        for b, e in zip(batches, pool.map(embed, batches)):
            out.append(e)
            bar.update(len(b))
        p = os.path.join(PARTS, f"{name}_{c:07d}.npy")
        np.save(p + ".tmp.npy", np.vstack(out))
        os.replace(p + ".tmp.npy", p)
    bar.close()
    E = np.vstack([np.load(os.path.join(PARTS, f"{name}_{c:07d}.npy")) for c in chunks])
    assert E.shape == (len(ids), DIM), E.shape
    np.save(os.path.join(OUT, f"{name}.npy"), E)
    json.dump({"base_version": base, "model": args.model, "dim": DIM, "script": VERSION, "ids": ids},
              open(os.path.join(OUT, f"{name}_ids.json"), "w"))
    print(f"-> {name}.npy {E.shape}")
print("Done. You can start gemma again (it loads on the first request).")
