"""Draw the hand-coding sample for validating the v2 labels (blind coding by 3 coders).

Stratified: the same number of behaviors from every behavior code and every camping-choice topic, spread
across the 5-year bins (round-robin by bin inside each stratum). Only "clean" behaviors are drawn
(evidence quote found in kept, non-copied text).

Writes to labels_v2/
  coding_items.csv   what coders see: item_id, entry date, entry title, excerpt (quote marked with [[ ]]),
                     the item's one-line description. NO model labels.
  coding_key.csv     the model's labels for each item_id (+ row, part, index) - keep this away from coders.

Usage
  python make_coding_sample.py               # 15 per stratum -> 300 items
  python make_coding_sample.py --per 20      # 400 items
"""
import argparse, contextlib, csv, difflib, io, json, os, random, re
from collections import defaultdict

BASE = os.environ.get("TT_DATA", "data")     # folder with the journal CSV and label outputs
ap = argparse.ArgumentParser()
ap.add_argument("--base", default=BASE)
ap.add_argument("--per", type=int, default=15, help="behaviors per code / topic")
ap.add_argument("--seed", type=int, default=2026)
ap.add_argument("--context", type=int, default=450, help="characters of entry text on each side of the quote")
args = ap.parse_args()
L_DIR = args.base + "/labels_v2"

nb = json.load(open(args.base + "/chunk_classify.ipynb", encoding="utf-8"))
src = {c["id"]: "".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"}
g = {}
with contextlib.redirect_stdout(io.StringIO()):
    exec(src["config"], g)
    exec(src["load-data"], g)
entries = g["entries_with_body"]


def _s(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() == "nan" else s


def read_jsonl(p):
    out = []
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


parts = {}
for x in read_jsonl(os.path.join(L_DIR, "labels_v2.jsonl")) + read_jsonl(os.path.join(L_DIR, "audit_v2.jsonl")):
    parts[(x["row"], x["part"])] = x


def bin5(y):
    if not isinstance(y, int) or y < 2001 or y > 2025:
        return None
    lo = 2021 - 5 * ((2021 - y + 4) // 5)
    return f"{lo}-{lo + 4}"


pool = defaultdict(lambda: defaultdict(list))          # stratum -> bin -> behaviors
for (row, part), x in parts.items():
    bn = bin5(x.get("year"))
    if bn is None:
        continue
    for i, b in enumerate(x["behaviors"]):
        if b.get("in_kept_text") is not True or b.get("evidence_check") != "exact":
            continue
        stratum = b["topic"] if b["kind"] == "camping choice or opinion" else b["closest_code"]
        if stratum in ("none of these", "not applicable") or str(stratum).startswith("invalid"):
            continue
        pool[stratum][bn].append((x, i, b))

rnd = random.Random(args.seed)
picked = []
for stratum in sorted(pool):
    bins = sorted(pool[stratum])
    for bn in bins:
        rnd.shuffle(pool[stratum][bn])
    k = 0
    while k < args.per and any(pool[stratum][bn] for bn in bins):
        for bn in bins:                                # round-robin across year bins
            if k < args.per and pool[stratum][bn]:
                picked.append((stratum, bn) + pool[stratum][bn].pop())
                k += 1
rnd.shuffle(picked)                                     # mixed order, so coders cannot guess the stratum


def locate(text, ev):
    """Character span of the quote in the entry text (exact, case-insensitive, else closest match)."""
    i = text.lower().find(ev.lower())
    if i >= 0:
        return i, i + len(ev)
    m = difflib.SequenceMatcher(None, text.lower(), ev.lower(), autojunk=False).find_longest_match(0, len(text), 0, len(ev))
    if m.size < 10:
        return None
    return max(0, m.a - m.b), min(len(text), m.a - m.b + len(ev))


items, key = [], []
for n, (stratum, bn, x, i, b) in enumerate(picked, 1):
    body = _s(entries[x["row"]].get("Journal Story"))[x["char_start"]:x["char_end"]]
    span = locate(body, _s(b["evidence"]))
    if span:
        a, z = span
        lo, hi = max(0, a - args.context), min(len(body), z + args.context)
        excerpt = ("... " if lo else "") + body[lo:a] + "[[" + body[a:z] + "]]" + body[z:hi] + (" ..." if hi < len(body) else "")
    else:
        excerpt = body[:2 * args.context] + " ..."
    excerpt = re.sub(r"\s+", " ", excerpt).strip()
    item_id = f"V{n:03d}"
    items.append({"item_id": item_id, "entry_date": x.get("entry_date", ""), "entry_title": x.get("entry_title", ""),
                  "excerpt": excerpt, "item_to_code": b["description"]})
    key.append({"item_id": item_id, "stratum": stratum, "year_bin": bn, "row": x["row"], "part": x["part"],
                "behavior_index": i, **{k: b.get(k, "") for k in
                ["kind", "topic", "closest_code", "norm_side", "stance", "actor", "observed_type", "action",
                 "environment_driver", "environment_detail", "reason", "reason_basis", "rule_awareness",
                 "time_reference", "evidence"]}})

for name, data in (("coding_items.csv", items), ("coding_key.csv", key)):
    with open(os.path.join(L_DIR, name), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
        w.writeheader()
        w.writerows(data)

counts = defaultdict(int)
for k in key:
    counts[k["stratum"]] += 1
print(f"{len(items)} items from {len(counts)} strata -> coding_items.csv (for coders), coding_key.csv (model labels, keep private)")
for s, c in sorted(counts.items()):
    print(f"  {s:<30} {c}")
