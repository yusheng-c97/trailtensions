"""clean_dm.py: clean the decision-moments labels and link them to the v2 behaviors (no GPU).

Version 1.2 (2026-11-26): records the linked v2 behavior's id (v2_bid), so the pipeline keeps one account per
decision. 1.1: applies norm_recheck.jsonl (recheck_norms.py) when it exists. Input: labels_dm/labels_dm.jsonl (label_dm 1.1, 2011-2025) and labels_v2/labels_v2.jsonl.
Output: labels_dm/labels_dm_clean.jsonl (same one-line-per-entry-part layout; only kept moments, with added fields)
        labels_dm/clean_dm_summary.json (counts for every step)

Steps
1. Drop moments whose quote is only in copied text (in_kept_text False) or was not found in the entry (None).
2. Link each moment to a v2 behavior in the same entry when their quotes share at least 2 four-word sequences.
   The link carries the v2 codebook code and norm side ("v2_code", "v2_norm_side", "v2_kind").
3. norm_status, one per moment:
     "v2 confirmed"        decision moment says rule/norm involved, and it is linked to a v2 rule/norm behavior
     "v2 only"             decision moment says no rule/norm, but it is linked to a v2 rule/norm behavior
     "dm only, mgmt topic" decision moment says rule/norm involved, no v2 link, topic is a management topic
     "dm only, custom"     decision moment says rule/norm involved, no v2 link, other topic (mostly hiker customs)
     "none"                no rule or norm involved
   norm_use = True for the first three. For norm questions the pipeline uses norm_use moments, and the side from
   v2 where a link exists (norm_side_final), else the decision moment's own side.
4. Re-check (when labels_dm/norm_recheck.jsonl exists): for re-checked moments ("v2 only", "dm only ...") the
   re-check decides: mgmt_norm yes -> norm_use True with its code and side; no or unclear -> norm_use False.
   "v2 confirmed" moments are not re-checked. norm_code_final = the code used (v2 code or re-check code).
5. Nothing else is changed. Off-trail decisions are not filtered: a keyword filter removed more good moments than bad.

Usage:  py -3.13 -X utf8 clean_dm.py
"""
import argparse, hashlib, json, os, re
from collections import Counter, defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("--base", default=os.environ.get("TT_DATA", "data"))
ap.add_argument("--dm", default=None)
ap.add_argument("--v2", default=None)
ap.add_argument("--out", default=None)
args = ap.parse_args()
DM = args.dm or os.path.join(args.base, "labels_dm", "labels_dm.jsonl")
V2 = args.v2 or os.path.join(args.base, "labels_v2", "labels_v2.jsonl")
OUT = args.out or os.path.join(os.path.dirname(DM), "labels_dm_clean.jsonl")
RECHECK = os.path.join(os.path.dirname(DM), "norm_recheck.jsonl")
SUMMARY = os.path.join(os.path.dirname(OUT), "clean_dm_summary.json")

MGMT_TOPICS = {"food storage and wildlife", "waste, trash or toilet", "fire", "rules, permits or fees",
               "where to camp or sleep", "route, trail or shortcut", "dogs or pets"}
NORM_SIDES = {"broke or bent the norm", "followed the norm", "mixed"}
MIN_SHARED = 2                      # shared four-word sequences between the two quotes
WORD = re.compile(r"[a-z0-9']+")


def grams(s, n=4):
    t = WORD.findall(str(s).lower())
    return {tuple(t[i:i + n]) for i in range(len(t) - n + 1)}


def mkey(m):
    """Same key as recheck_norms.py."""
    s = lambda v: "" if v is None or str(v).strip().lower() == "nan" else str(v).strip()
    return hashlib.sha1((s(m.get("description")) + "|" + s(m.get("evidence"))).encode("utf-8")).hexdigest()[:12]


def read_jsonl(p):
    with open(p, encoding="utf-8") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                pass


# v2 behaviors with quotes in kept text, by entry row
v2 = defaultdict(list)
for x in read_jsonl(V2):
    for i, b in enumerate(x.get("behaviors", [])):
        if b.get("in_kept_text") is True:
            b = dict(b, _bid=f"v2:{int(x['row'])}:{int(x['part'])}:{i}")      # same id as in the shared base
            v2[x["row"]].append((grams(b.get("evidence", "")), b))

RC = {}
if os.path.exists(RECHECK):
    for r in sorted(read_jsonl(RECHECK), key=lambda r: (r.get("script", ""), r.get("time", ""))):
        RC[(r["row"], r["part"], r["key"])] = r            # newest script version, then newest answer, wins
    print(f"Applying {len(RC)} re-checked moments from {RECHECK}")
SIDE = {"followed": "followed the norm", "broke or bent": "broke or bent the norm", "mixed": "mixed"}
S = Counter()
with open(OUT, "w", encoding="utf-8") as out:
    for x in read_jsonl(DM):
        S["parts"] += 1
        kept = []
        for m in x.get("moments", []):
            S["moments_in"] += 1
            if m.get("in_kept_text") is False:
                S["dropped_copied_text"] += 1
                continue
            if m.get("in_kept_text") is None:
                S["dropped_quote_not_found"] += 1
                continue
            g, best, score = grams(m.get("evidence", "")), None, 0
            for h, b in v2.get(x["row"], []):
                o = len(g & h)
                if o > score:
                    score, best = o, b
            link = best if score >= MIN_SHARED else None
            m["v2_code"] = link.get("closest_code") if link else None
            m["v2_bid"] = link.get("_bid") if link else None     # the same decision as this v2 behavior
            m["v2_norm_side"] = link.get("norm_side") if link else None
            m["v2_kind"] = link.get("kind") if link else None
            dm_norm = m.get("involves_rule_or_norm") == "yes"
            v2_norm = bool(link) and link.get("norm_side") in NORM_SIDES
            if dm_norm and v2_norm:
                st = "v2 confirmed"
            elif v2_norm:
                st = "v2 only"
            elif dm_norm and m.get("topic_area") in MGMT_TOPICS:
                st = "dm only, mgmt topic"
            elif dm_norm:
                st = "dm only, custom"
            else:
                st = "none"
            m["norm_status"] = st
            m["norm_use"] = st in ("v2 confirmed", "v2 only", "dm only, mgmt topic")
            m["norm_side_final"] = (link.get("norm_side") if v2_norm else
                                    m.get("norm_side") if m["norm_use"] else "not applicable")
            m["norm_code_final"] = link.get("closest_code") if v2_norm else None
            r = RC.get((x["row"], x["part"], mkey(m))) if st != "v2 confirmed" else None
            m["recheck"] = None
            if r:
                yes = r["mgmt_norm"] == "yes" and r.get("side") in SIDE
                m["recheck"] = {k: r.get(k) for k in ("mgmt_norm", "code", "side", "why", "words_check")}
                m["norm_use"] = yes
                m["norm_side_final"] = SIDE[r["side"]] if yes else "not applicable"
                m["norm_code_final"] = r.get("code") if yes else None
                S["recheck applied: " + st + " -> " + ("use" if yes else "drop")] += 1
            S["norm_use"] += m["norm_use"]
            S["linked_to_v2"] += bool(link)
            S["status: " + st] += 1
            S["moments_kept"] += 1
            kept.append(m)
        x["moments"] = kept
        x["has_moment"] = "yes" if kept else "no"
        x["clean"] = "clean_dm 1.2"
        S["parts_with_moments"] += bool(kept)
        out.write(json.dumps(x, ensure_ascii=False) + "\n")

S = dict(S)
json.dump(S, open(SUMMARY, "w"), indent=1)
for k in sorted(S):
    print(f"{k:32s} {S[k]:>8}")
print(f"-> {OUT}\n-> {SUMMARY}")
