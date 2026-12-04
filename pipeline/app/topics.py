"""topics.py: pipeline v2 topic readings (Dec 2026). Frame-neutral readings of every entry about a core topic (food
storage, wildlife, ...), stored per topic and reused by every problem; the manager's rule is applied later as a lens.

This version runs the PILOT for a topic, before any full read:
  1. open read of a mixed sample (no categories): what hikers did, why, what happened;
  2. a codebook built from those notes (categories per dimension, with definitions; side findings);
  3. structured read of the same sample with the codebook, and a second, differently worded reading;
  4. gates: agreement, overlap between categories, contradictions with night records, open vs structured reason;
  5. a one-page report (pilot_<topic>.md) for the research team.

  py -3.13 -X utf8 topics.py pilot "food storage"      (about 10-15 min of GPU per topic)
  py -3.13 -X utf8 topics.py pilot wildlife
  py -3.13 -X utf8 topics.py report wildlife            (rewrite the report from stored results)
Waits while the queue or a manager's run is busy. Resumable: each step's answers are stored in topics.db.
Uses only the base journal data and night records; results.db (the app) is never written."""
import argparse
import json
import os
import random
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from tqdm import tqdm

import common as C

VERSION = "topics 0.6"
TOPICS_DB = os.path.join(C.APP, "topics.db")
YEARS = (2011, 2025)
PILOT_N = 80
TEXT_LIMIT = 9000                   # characters of entry text per read (fits the 8k-token context with the codebook)
GATE_AGREE, GATE_OVERLAP, GATE_FACTS, GATE_REASON = 0.80, 0.10, 0.10, 0.80
GATE_MIN_N = 20                     # a gate with fewer cases than this is reported, not failed
REASON_GUIDE = ("A reason can be a plan or a circumstance they state (sites full, others pushing on, wanting a shower, "
                "resupply or a bed, a mail drop, weather, being tired, timing, meeting someone, a rule or a sign). A bare "
                "statement of what they did is NOT a reason.")

# Each topic: keywords (as count_topics.py), what it covers, and the dimensions its codebook must have.
SPEC = {
    "food storage": {
        "rx": r"bear[\s-]*(can(ister)?s?|bags?|hangs?|cables?|poles?|box(es)?|lines?|vaults?)|ursack|opsack|"
              r"pct[\s-]*hang|hang(ing|ed|s)?\s+(my|our|the|his|her|their|a)?\s*(food|bag)|food\s+(bag|hang|storage)|"
              r"odou?r[\s-]*proof|bearvault|bear\s+resistant|bear[\s-]*proof",
        "about": "how hikers stored food (and scented items) overnight or at camp: canisters, bags, hangs, cables, "
                 "boxes, keeping food in the tent or shelter, and anything that helped or got in the way",
        "dims": {"method": "how the writer (or their group) stored their food that night",
                 "trouble": "what made storing food hard or went wrong (or no trouble)",
                 "reason_type": "the kind of reason they give for storing it that way"},
        "primary": "method",
        "reason_dim": "reason_type",
    },
    "wildlife": {
        "rx": r"\bbears?\b(?![\s-]*(can|bag|hang|cable|pole|box|line|vault|resistant|proof))|\bcubs?\b|rattle\s*snakes?|"
              r"copperheads?|\bsnakes?\b|skunks?|raccoons?|\bmice\b|\bmouse\b|rodents?|porcupines?|wild\s*boars?|"
              r"feral\s+hogs?|\bmoose\b|\bticks?\b",
        "about": "hikers' experiences with wild animals (bears, snakes, mice and other rodents, skunks, raccoons, "
                 "ticks, moose ...): what happened, and what they did about it",
        "dims": {"animal": "which animal the account is mainly about",
                 "encounter": "what happened with the animal (or what they heard or were warned about)",
                 "response": "what the writer (or their group) did because of it"},
        "primary": "encounter",
    },
}
SPEC["where to camp"] = {
    # broad on purpose: where to sleep is decided every night, often without the word "campsite"
    "rx": r"stealth[\s-]*(camp|site|spot)|tent\s*(site|spot|pad|platform)s?|camp\s*sites?|campsites?|"
          r"dispersed\s+camp|designated\s+(site|camp)|shelter\s+(was\s+)?full|cowboy\s+camp|"
          r"\bshelters?\b|\bcamp(ed|ing)?\b|\btent(ed)?\b|hostel|motel|hotel|slept|stay(ed|ing)\s+(at|in)",
    "about": "where hikers chose to spend the night (a shelter, a designated or established campsite, a stealth or "
             "dispersed spot, a hostel or town) and why: rules, crowding or full shelters, weather, distance, wanting a "
             "town stop, avoiding an area",
    "dims": {"site": "where the writer (or their group) spent the night",
             "driver": "the kind of reason they give for spending the night there, or for not staying somewhere else",
             "trouble": "what made finding a place to sleep hard (or no trouble)"},
    "primary": "site",
    "reason_dim": "driver",
}
KINDS = ["own", "others", "advice", "passing", "no"]
USED_RULE = ("Code only what the writer or their group actually DID or met. A rule, requirement, sign, plan, gear they carry "
             "but did not use, or something they only considered or heard about is not what they did: then \"not said\" "
             "(unless the entry states what they did instead).")
KIND_WORDS = ('"own": the writer or their own group did or experienced it; "others": only other hikers they saw or '
              'heard about; "advice": only general advice, gear talk or opinion (e.g. before the hike); "passing": '
              'the topic is only named in passing, with no action, experience or opinion; "no": not about the topic')


def db():
    con = sqlite3.connect(TOPICS_DB, timeout=60, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS pilot_sample (topic TEXT, row INTEGER, year INTEGER, region TEXT, PRIMARY KEY(topic,row));
    CREATE TABLE IF NOT EXISTS pilot_reads (topic TEXT, row INTEGER, step TEXT, answer TEXT, seconds REAL, model TEXT,
        time TEXT, PRIMARY KEY(topic,row,step));
    CREATE TABLE IF NOT EXISTS codebooks (topic TEXT, version INTEGER, codebook TEXT, origin TEXT, time TEXT,
        PRIMARY KEY(topic,version));
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);""")
    return con


def busy():
    """The queue or a manager's run comes first (as label_nights.py)."""
    f = os.path.join(C.APP, "manager_job.busy")
    if os.path.exists(f) and time.time() - os.path.getmtime(f) < 300:
        return True
    try:
        with closing(C.results()) as R:
            return bool(R.execute("SELECT COUNT(*) FROM problems WHERE status IN ('queued','running')").fetchone()[0])
    except Exception:
        return False


def wait_turn():
    said = False
    while busy():
        if not said:
            print(f"[{C.now()}] Waiting: the queue has a problem to run (it goes first).", flush=True)
            said = True
        time.sleep(60)


def trim(text, rx, limit=TEXT_LIMIT):
    """Long entries: keep the parts around the topic words."""
    t = text or ""
    if len(t) <= limit:
        return t
    spans = []
    for h in sorted({m.start() for m in rx.finditer(t)}):
        a, b = max(0, h - 600), min(len(t), h + 600)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    out, n = [], 0
    for a, b in spans:
        if n + (b - a) > limit:
            break
        out.append(t[a:b])
        n += b - a
    return " [...] ".join(out) if out else t[:limit]


def material(B, row, rx):
    """Facts from the records (code, not the model) and the entry text."""
    e = B.execute("SELECT e.row, e.journal_key, e.entry_date, e.year, e.start_location, e.destination, e.region, "
                  "e.state, t.text FROM entries e JOIN entry_text t USING(row) WHERE e.row=?", (row,)).fetchone()
    n = C.night_of(row) or {}
    facts = (f"FACTS FROM THE RECORDS (not written by the hiker): date {e['entry_date'] or e['year']}; "
             f"day's route {e['start_location'] or '?'} -> {e['destination'] or '?'}; "
             f"region {e['region'] or 'unknown'}{', ' + e['state'] if e['state'] else ''}; "
             f"night record: slept at {n.get('slept_at') or '?'} ({n.get('site_type') or 'no record'}).")
    return facts, trim(e["text"], rx), n


def sample(con, B, topic):
    """PILOT_N entries that match the topic's keywords, spread over regions and years (fixed seed)."""
    have = [r["row"] for r in con.execute("SELECT row FROM pilot_sample WHERE topic=?", (topic,))]
    if have:
        return have
    rx = re.compile(SPEC[topic]["rx"], re.I)
    rng = random.Random(f"pilot:{topic}")
    pool = defaultdict(list)
    for r in B.execute("SELECT e.row, e.year, e.region, t.text FROM entries e JOIN entry_text t USING(row) "
                       "WHERE e.year BETWEEN ? AND ?", YEARS):
        if rx.search(r["text"] or ""):
            pool[r["region"] or "Region unknown"].append((r["row"], r["year"]))
    groups = sorted(pool)
    per = PILOT_N // len(groups)
    pick = []
    for g in groups:
        L = sorted(pool[g], key=lambda x: (x[1], x[0]))
        step = max(1, len(L) // per)                        # spread over years: every step-th entry, random start
        start = rng.randrange(step)
        pick += [(row, y, g) for row, y in L[start::step][:per]]
    rest = [(row, y, g) for g in groups for row, y in pool[g] if row not in {p[0] for p in pick}]
    rng.shuffle(rest)
    pick += rest[:PILOT_N - len(pick)]
    con.executemany("INSERT OR IGNORE INTO pilot_sample VALUES (?,?,?,?)", [(topic, r, y, g) for r, y, g in pick])
    con.commit()
    return [p[0] for p in pick]


def run_step(con, topic, rows, step, ask, desc):
    """Ask once per row (parallel, resumable); answers stored in pilot_reads."""
    done = {r["row"] for r in con.execute("SELECT row FROM pilot_reads WHERE topic=? AND step=?", (topic, step))}
    todo = [r for r in rows if r not in done]
    if not todo:
        return
    wait_turn()
    bar = tqdm(total=len(todo), desc=desc, unit="entry", dynamic_ncols=True)

    def one(row):
        t0 = time.time()
        try:
            return row, ask(row), time.time() - t0
        except RuntimeError as ex:
            return row, {"error": str(ex)}, time.time() - t0

    with ThreadPoolExecutor(C.WORKERS) as pool:
        for row, ans, sec in pool.map(one, todo):
            con.execute("INSERT OR REPLACE INTO pilot_reads VALUES (?,?,?,?,?,?,?)",
                        (topic, row, step, json.dumps(ans, ensure_ascii=False), round(sec, 2), C.CHAT_MODEL, C.now()))
            con.commit()
            bar.update(1)
    bar.close()


def sname(step, ver):
    return step if ver == 1 else f"{step}@{ver}"


def latest_codebook(con, topic):
    r = con.execute("SELECT version, codebook FROM codebooks WHERE topic=? ORDER BY version DESC LIMIT 1", (topic,)).fetchone()
    return (r["version"], json.loads(r["codebook"])) if r else (0, None)


def reads(con, topic, step):
    return {r["row"]: json.loads(r["answer"]) for r in
            con.execute("SELECT row, answer FROM pilot_reads WHERE topic=? AND step=?", (topic, step))}


# ── 1. Open read ──
OPEN_SCHEMA = {"type": "object", "properties": {"kind": {"type": "string", "enum": KINDS}, "notes": {"type": "string"},
                                                "reason": {"type": "string"}},
               "required": ["kind", "notes", "reason"]}


def open_prompt(topic, facts, text):
    S = SPEC[topic]
    return f"""TOPIC: {topic}: {S['about']}.

Read this hiker's journal entry and write plain notes about the topic only, in at most 80 words:
what the writer (and their own group) did about it, where, and why; what happened (trouble, surprises, a rule, sign or
warning they met); what other hikers did; advice or opinions they give. Only what the entry says, never a guess.
kind: {KIND_WORDS}.
reason: the writer's own reason for what they did about the topic, in plain words (at most 20 words), "" if none.
{REASON_GUIDE}

{facts}

<entry>
{text}
</entry>"""


# ── 2. Codebook ──
def codebook_schema(topic):
    return {"type": "object", "properties": {
        "dimensions": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string", "enum": list(SPEC[topic]["dims"])},
            "categories": {"type": "array", "maxItems": 9, "items": {"type": "object", "properties": {
                "label": {"type": "string"}, "definition": {"type": "string"}}, "required": ["label", "definition"]}}},
            "required": ["name", "categories"]}},
        "side_findings": {"type": "array", "maxItems": 6, "items": {"type": "object", "properties": {
            "label": {"type": "string"}, "definition": {"type": "string"}}, "required": ["label", "definition"]}}},
        "required": ["dimensions", "side_findings"]}


CODEBOOK_RULES = """Rules: 3 to 9 categories per dimension, in plain words a trail manager would use (2 to 6 words), each with
a one-sentence definition that says what belongs and what does not. Categories in one dimension must NOT overlap: each
account fits exactly one. Do not add "other", "not said" or "none": those are added automatically. Name what hikers did or
met, not judgments. side_findings: things several hikers mention about the topic that the dimensions do not capture
(e.g. a place with no limbs to hang food), each with a one-sentence definition."""


def build_codebook(con, topic):
    have = con.execute("SELECT codebook FROM codebooks WHERE topic=? ORDER BY version DESC LIMIT 1", (topic,)).fetchone()
    if have:
        return json.loads(have["codebook"])
    S = SPEC[topic]
    notes = [(row, a) for row, a in sorted(reads(con, topic, "open").items()) if a.get("kind") in ("own", "others", "advice")]
    dims = "\n".join(f"- {k}: {v}" for k, v in S["dims"].items())
    drafts = []
    for part in (notes[0::3], notes[1::3], notes[2::3]):     # three parts fit the 8k context; then merged
        listing = "\n".join(f"[{i + 1}] ({a['kind']}) {a['notes']} | reason: {a.get('reason') or '-'}"
                            for i, (_, a) in enumerate(part))
        wait_turn()
        drafts.append(C.chat(f"""TOPIC: {topic}: {S['about']}.
Below are notes from {len(part)} hikers' journal entries about this topic. Build a codebook for these dimensions:
{dims}
{CODEBOOK_RULES}

NOTES
{listing}""", codebook_schema(topic), num_predict=1800, step=f"pilot codebook {topic}"))
    wait_turn()
    merged = C.chat(f"""TOPIC: {topic}: {S['about']}.
Three draft codebooks were built from three parts of the same set of hikers' notes. Merge them into ONE codebook for the
dimensions:
{dims}
Join categories that mean the same thing; keep ones that differ; keep the merged categories from overlapping.
{CODEBOOK_RULES}

DRAFT A
{json.dumps(drafts[0], ensure_ascii=False)}

DRAFT B
{json.dumps(drafts[1], ensure_ascii=False)}

DRAFT C
{json.dumps(drafts[2], ensure_ascii=False)}""", codebook_schema(topic), num_predict=2000, step=f"pilot codebook merge {topic}")
    cb = {"dimensions": {}, "side_findings": merged.get("side_findings", [])}
    for dm in merged["dimensions"]:
        cats = [{"id": f"{dm['name'][:3]}{i + 1}", **c} for i, c in enumerate(dm["categories"])]
        cb["dimensions"][dm["name"]] = cats + [
            {"id": "other", "label": "other", "definition": "fits none of the categories above"},
            {"id": "not said", "label": "not said", "definition": "the entry does not say"}]
    for k in S["dims"]:
        cb["dimensions"].setdefault(k, [{"id": "other", "label": "other", "definition": "any"},
                                        {"id": "not said", "label": "not said", "definition": "not said"}])
    con.execute("INSERT INTO codebooks VALUES (?,?,?,?,?)",
                (topic, 1, json.dumps(cb, ensure_ascii=False), "pilot: open notes, three parts merged", C.now()))
    con.commit()
    return cb


def codebook_text(topic, cb):
    out = []
    for dim, cats in cb["dimensions"].items():
        out.append(f"{dim.upper()} ({SPEC[topic]['dims'][dim]}):")
        out += [f"  {c['id']}: {c['label']}: {c['definition']}" for c in cats]
    return "\n".join(out)


# ── 3. Structured read and second reading ──
def struct_schema(cb, second=False):
    p = {"kind": {"type": "string", "enum": KINDS}}
    for dim, cats in cb["dimensions"].items():
        p[dim] = {"type": "string", "enum": [c["id"] for c in cats]}
    p["slept"] = {"type": "string", "enum": C.NIGHT_TYPES}
    if not second:
        p.update(also_fits={"type": "string"}, reason={"type": "string"}, where={"type": "string"},
                 summary={"type": "string"}, evidence={"type": "string"})
    return {"type": "object", "properties": p, "required": list(p)}


def reason_rule(topic):
    rd = SPEC[topic].get("reason_dim")
    return (f"\n{rd}: the kind of reason the writer STATES in the entry. Do not infer a reason from what they did or "
            f"from the place (e.g. using a box that was there is not a reason): no stated reason means \"not said\".") if rd else ""


def enforce(topic, a):
    """Code rule: a reason category needs a stated reason (first reading only, where the reason text exists)."""
    rd = SPEC[topic].get("reason_dim")
    if rd and "reason" in a and not (a.get("reason") or "").strip():
        a[rd] = "not said"
    return a


def precedence_text(cb):
    lab = {d: {c["id"]: c["label"] for c in cats} for d, cats in cb["dimensions"].items()}
    return "".join(f"\nIf more than one {d} category fits, choose the FIRST in this order: " +
                   " > ".join(lab[d].get(i, i) for i in order) + "."
                   for d, order in (cb.get("precedence") or {}).items())


def struct_prompt(topic, cb, facts, text):
    S = SPEC[topic]
    prim = S["primary"]
    return f"""TOPIC: {topic}: {S['about']}.

CODEBOOK
{codebook_text(topic, cb)}

Read this hiker's journal entry and answer about the writer and their own group (other hikers only when kind is "others").
kind: {KIND_WORDS}.
For each dimension: the ONE category id that fits best ("not said" if the entry does not say). {USED_RULE}{reason_rule(topic)}{precedence_text(cb)}
also_fits: if another {prim} category would fit the account just as well (and the order above, if any, does not settle
it), its id; otherwise "".
slept: where the writer slept that night ({', '.join(C.NIGHT_TYPES)}).
reason: the writer's own reason for what they did about the topic (at most 20 words); "" if none. {REASON_GUIDE}
where: where it happened, a few words ("" if not said).
summary: 1 or 2 plain sentences for a trail manager; say "the hiker". No quotation marks.
evidence: one EXACT sentence copied from the entry that best shows it.

{facts}

<entry>
{text}
</entry>"""


def second_prompt(topic, cb, facts, text):
    S = SPEC[topic]
    return f"""A second, independent check. Classify this journal entry with the codebook below.

Subject: {S['about']}.
First decide whose account it is ({KIND_WORDS}).
Then, for each dimension, pick the single best category id; use "not said" when the entry is silent on it. {USED_RULE}{reason_rule(topic)}{precedence_text(cb)}
Also say what kind of place the writer spent the night ({', '.join(C.NIGHT_TYPES)}).

{codebook_text(topic, cb)}

{facts}

<entry>
{text}
</entry>"""


REASON_SAME = {"type": "object", "properties": {"same": {"type": "string", "enum": ["yes", "partly", "no"]}},
               "required": ["same"]}


# ── 4. Gates and 5. report ──
def gates(con, topic, cb, ver):
    O, S1, S2 = reads(con, topic, "open"), reads(con, topic, sname("struct", ver)), reads(con, topic, sname("second", ver))
    J = reads(con, topic, sname("reason_same", ver))
    rows = [r for r in S1 if r in S2 and "error" not in S1[r] and "error" not in S2[r]]
    acc = [r for r in rows if S1[r]["kind"] in ("own", "others")]
    out = {"n": len(rows), "kinds": Counter(S1[r]["kind"] for r in rows), "dims": {}, "cats": {}}
    out["kind_agree"] = sum(S1[r]["kind"] == S2[r]["kind"] for r in rows) / max(1, len(rows))
    for dim in cb["dimensions"]:
        agree = [S1[r][dim] == S2[r][dim] for r in acc]
        out["dims"][dim] = sum(agree) / max(1, len(agree))
        per = defaultdict(lambda: [0, 0])
        for r in acc:
            per[S1[r][dim]][0] += 1
            per[S1[r][dim]][1] += S1[r][dim] == S2[r][dim]
        out["cats"][dim] = dict(per)
    prim = SPEC[topic]["primary"]
    ids = {c["id"] for c in cb["dimensions"][prim]} - {"other", "not said"}
    order = (cb.get("precedence") or {}).get(prim)
    rank = {i: k for k, i in enumerate(order or [])}

    def clash(a):
        f = (a.get("also_fits") or "").strip()
        if f not in ids or f == a[prim]:
            return False
        if order and f in rank and a[prim] in rank:      # the order settles it: only a reading that broke it counts
            return rank[f] < rank[a[prim]]
        return True

    over = [r for r in acc if clash(S1[r])]
    out["overlap"] = len(over) / max(1, len(acc))
    out["overlap_pairs"] = Counter((S1[r][prim], S1[r]["also_fits"]) for r in over)
    fx = []
    for r in acc:
        n = C.night_of(r) or {}
        a, b = S1[r]["slept"], n.get("site_type")
        if b and a not in ("unclear", "not hiking") and b not in ("unclear", "not hiking"):
            fx.append(a == b or {a, b} <= {"shelter area", "campsite", "named spot"})
    out["facts"] = (1 - sum(fx) / len(fx)) if fx else 0.0
    out["facts_n"] = len(fx)
    js = [J[r]["same"] for r in J if "error" not in J[r]]
    out["reason"] = sum(x in ("yes", "partly") for x in js) / max(1, len(js))
    out["reason_n"] = len(js)
    sec = [x["seconds"] for x in con.execute("SELECT seconds FROM pilot_reads WHERE topic=? AND step=?",
                                             (topic, sname("struct", ver)))]
    out["sec_per_entry"] = sum(sec) / max(1, len(sec)) / C.WORKERS
    out["passing_share"] = sum(1 for r in O if O[r].get("kind") in ("passing", "no")) / max(1, len(O))
    out["side"] = cb.get("side_findings", [])
    out["examples"] = [(r, S1[r]) for r in acc[:6]]
    out["disagree"] = [(r, S1[r], S2[r], [d for d in cb["dimensions"] if S1[r][d] != S2[r][d]])
                       for r in acc if any(S1[r][d] != S2[r][d] for d in cb["dimensions"])][:10]
    out["pass"] = {"agreement": all(v >= GATE_AGREE for v in out["dims"].values()) and out["kind_agree"] >= GATE_AGREE,
                   "overlap": out["overlap"] < GATE_OVERLAP, "facts": out["facts"] < GATE_FACTS,
                   "reason": out["reason"] >= GATE_REASON or out["reason_n"] < GATE_MIN_N}
    return out


def report(con, topic, history=""):
    ver, cb = latest_codebook(con, topic)
    g = gates(con, topic, cb, ver)
    if ver > 1 and not history:
        origin = con.execute("SELECT origin FROM codebooks WHERE topic=? AND version=?", (topic, ver)).fetchone()[0]
        history = f"Codebook v{ver}: {origin} (earlier versions failed their gates)."
    with closing(C.base()) as B:
        rx = re.compile(SPEC[topic]["rx"], re.I)
        total = sum(1 for r in B.execute("SELECT t.text FROM entries e JOIN entry_text t USING(row) WHERE e.year "
                                          "BETWEEN ? AND ?", YEARS) if rx.search(r["text"] or ""))
    lab = {d: {c["id"]: c["label"] for c in cats} for d, cats in cb["dimensions"].items()}
    real = total * (1 - g["passing_share"])
    hours = total * g["sec_per_entry"] / 3600
    ok = lambda b: "PASS" if b else "FAIL"
    L = [f"# Pilot report: {topic} ({VERSION}, {C.now()}), codebook version {ver}", "", history,
         f"Sample: {g['n']} entries mentioning {topic} by keyword, spread over regions and years. "
         f"Kinds (structured read): " + ", ".join(f"{k} {v}" for k, v in g["kinds"].most_common()) + ".",
         f"Passing or not about it in the open read: {100 * g['passing_share']:.0f}%. Of {total:,} keyword entries "
         f"(2011-2025), about {real:,.0f} are likely real accounts.",
         f"Full read of all {total:,} entries: about {hours:.0f} h at the pilot's speed ({g['sec_per_entry']:.1f} s per entry).", "",
         "## Gates",
         f"- Agreement between the two readings: {ok(g['pass']['agreement'])}. Kind {100 * g['kind_agree']:.0f}%; " +
         "; ".join(f"{d} {100 * v:.0f}%" for d, v in g["dims"].items()) + f" (needs {100 * GATE_AGREE:.0f}%).",
         f"- Categories overlapping: {ok(g['pass']['overlap'])}. {100 * g['overlap']:.0f}% of accounts also fit another "
         f"{SPEC[topic]['primary']} category (needs under {100 * GATE_OVERLAP:.0f}%)." +
         (" Pairs: " + "; ".join(f"{a} / {b} ({n})" for (a, b), n in g["overlap_pairs"].most_common(5)) if g["overlap_pairs"] else ""),
         (f"- Contradicts the night records: {ok(g['pass']['facts'])}. {100 * g['facts']:.0f}% of {g['facts_n']} accounts "
          f"(needs under {100 * GATE_FACTS:.0f}%)." if g["facts_n"] else "- Contradicts the night records: no accounts to compare."),
         f"- Same reason in the open and structured reads: {ok(g['pass']['reason'])}. {100 * g['reason']:.0f}% of "
         f"{g['reason_n']} (needs {100 * GATE_REASON:.0f}%" + (f"; fewer than {GATE_MIN_N} cases, so reported, not failed" if g["reason_n"] < GATE_MIN_N else "") + ").",
         "", "## Codebook (built from the open notes" + (", then revised where the gates failed)" if ver > 1 else ")")]
    for dim, cats in cb["dimensions"].items():
        L.append(f"**{dim}**: {SPEC[topic]['dims'][dim]}")
        for c in cats:
            n, a = g["cats"].get(dim, {}).get(c["id"], [0, 0])
            L.append(f"- {c['label']} ({n} accounts, second reading agrees on {a}): {c['definition']}")
        L.append("")
    L.append("## Side findings (shown-only panels if frequent)")
    L += [f"- {s['label']}: {s['definition']}" for s in g["side"]] or ["- none"]
    L += ["", "## Example accounts"]
    for r, a in g["examples"]:
        L.append(f"- entry {r}: {a.get('summary', '')} [" + ", ".join(f"{d}: {lab[d].get(a.get(d), a.get(d))}"
                                                                   for d in cb["dimensions"]) +
                 f"; reason: {a.get('reason') or '-'}]")
    L += ["", "## Where the two readings disagree (up to 10)"]
    for r, a, b, ds in g["disagree"]:
        L.append(f"- entry {r}: {a.get('summary', '')} [" + "; ".join(f"{d}: {lab[d].get(a[d], a[d])} vs "
                                                                   f"{lab[d].get(b[d], b[d])}" for d in ds) + "]")
    if not g["disagree"]:
        L.append("- none")
    path = os.path.join(C.APP, f"pilot_{topic.replace(' ', '_')}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L))
    print(f"\nWritten: {path}")
    return g


REVISE_SCHEMA = {"type": "object", "properties": {"categories": {"type": "array", "items": {"type": "object", "properties": {
    "id": {"type": "string"}, "definition": {"type": "string"}}, "required": ["id", "definition"]}}}, "required": ["categories"]}


def revise_codebook(con, topic, cb, ver, g):
    """The automatic retry: rewrite the definitions of the categories behind a failed gate, with clear boundaries."""
    S1, S2 = reads(con, topic, sname("struct", ver)), reads(con, topic, sname("second", ver))
    prim = SPEC[topic]["primary"]
    trouble = defaultdict(list)                  # dim -> example lines where the readings or categories clash
    if not g["pass"]["overlap"]:
        for r, a in S1.items():
            if "error" not in a and (a.get("also_fits") or "") not in ("", a.get(prim)) and a.get("summary"):
                trouble[prim].append(f"{a['summary']} (put in {a[prim]}, also fits {a['also_fits']})")
    for dim, v in g["dims"].items():
        if v < GATE_AGREE:
            for r, a in S1.items():
                b = S2.get(r) or {}
                if "error" not in a and "error" not in b and a.get(dim) != b.get(dim) and a.get("summary"):
                    trouble[dim].append(f"{a['summary']} (one reader: {a[dim]}, the other: {b.get(dim)})")
    new = json.loads(json.dumps(cb))
    for dim, ex in trouble.items():
        cats = "\n".join(f"  {c['id']}: {c['label']}: {c['definition']}" for c in cb["dimensions"][dim])
        wait_turn()
        out = C.chat(f"""TOPIC: {topic}. A codebook dimension, {dim} ({SPEC[topic]['dims'][dim]}), gave unreliable answers:
two readers disagreed, or accounts fitted two categories. Rewrite the DEFINITIONS (keep every id and label) so each account
fits exactly one category: add a clear boundary to each definition that was involved (what goes here and what goes in the
neighbouring category instead, e.g. "an animal at their camp, shelter or tent is close proximity, not a sighting").
{reason_rule(topic) if dim == SPEC[topic].get('reason_dim') else ''}

CATEGORIES
{cats}

ACCOUNTS THAT CAUSED TROUBLE
""" + "\n".join(f"- {x}" for x in ex[:15]), REVISE_SCHEMA, num_predict=1200, step=f"pilot revise {topic} {dim}")
        defs = {c["id"]: c["definition"] for c in out["categories"]}
        for c in new["dimensions"][dim]:
            if c["id"] in defs and c["id"] not in ("other", "not said"):
                c["definition"] = defs[c["id"]]
    con.execute("INSERT INTO codebooks VALUES (?,?,?,?,?)", (topic, ver + 1, json.dumps(new, ensure_ascii=False),
                f"automatic revision of: {', '.join(trouble) or 'nothing'}", C.now()))
    con.commit()
    return ver + 1, new


def read_with(con, topic, rows, ver, cb, mat):
    S1s, S2s = struct_schema(cb), struct_schema(cb, second=True)

    def ask_struct(row):
        facts, text, _ = mat(row)
        return enforce(topic, C.chat(struct_prompt(topic, cb, facts, text), S1s, num_predict=500, step="pilot struct"))

    def ask_second(row):
        facts, text, _ = mat(row)
        return C.chat(second_prompt(topic, cb, facts, text), S2s, num_predict=200, step="pilot second")

    tag = f" (codebook v{ver})" if ver > 1 else ""
    run_step(con, topic, rows, sname("struct", ver), ask_struct, f"2/4 Structured read, {topic}{tag}")
    run_step(con, topic, rows, sname("second", ver), ask_second, f"3/4 Second reading, {topic}{tag}")
    O, S1 = reads(con, topic, "open"), reads(con, topic, sname("struct", ver))
    both = [r for r in rows if (O.get(r) or {}).get("reason") and (S1.get(r) or {}).get("reason")]

    def ask_same(row):
        return C.chat(f"""Two readers wrote down a hiker's reason for what they did about {topic}.
Do they give the same reason? "yes", "partly" (overlapping but one adds or misses a part), or "no".
A: {O[row]['reason']}
B: {S1[row]['reason']}""", REASON_SAME, num_predict=20, step="pilot reason")

    run_step(con, topic, both, sname("reason_same", ver), ask_same, f"4/4 Reasons compared, {topic}{tag}")


def set_precedence(con, topic, dim, labels=None):
    """Add an order to a dimension's categories (most serious or specific first): when more than one fits, the first
    wins. Given by the research team (labels, in order) or, as the second automatic retry, proposed by the model."""
    ver, cb = latest_codebook(con, topic)
    cats = [c for c in cb["dimensions"][dim] if c["id"] not in ("other", "not said")]
    by_label = {c["label"].lower(): c["id"] for c in cats}
    if labels:
        order = []
        for lb in labels:
            if lb.lower() not in by_label:
                raise SystemExit(f"STOP: no {dim} category called '{lb}' (categories: {', '.join(by_label)})")
            order.append(by_label[lb.lower()])
        order += [c["id"] for c in cats if c["id"] not in order]
        origin = f"precedence for {dim} set by the research team"
    else:
        listing = "\n".join(f"  {c['id']}: {c['label']}: {c['definition']}" for c in cats)
        out = C.chat(f"""TOPIC: {topic}. The {dim} categories below overlap: some accounts fit two. Put ALL the ids in
order of precedence for a trail manager: the most serious or most specific first, so that when two fit, the first wins.

{listing}""", {"type": "object", "properties": {"order": {"type": "array", "items": {"type": "string", "enum": [c["id"] for c in cats]}}},
               "required": ["order"]}, num_predict=200, step=f"pilot precedence {topic}")
        order = list(dict.fromkeys(out["order"])) + [c["id"] for c in cats if c["id"] not in out["order"]]
        origin = f"precedence for {dim} proposed automatically"
    new = dict(cb, precedence={**(cb.get("precedence") or {}), dim: order})
    con.execute("INSERT INTO codebooks VALUES (?,?,?,?,?)", (topic, ver + 1, json.dumps(new, ensure_ascii=False),
                                                              origin, C.now()))
    con.commit()
    lab = {c["id"]: c["label"] for c in cats}
    print(f"Codebook v{ver + 1} for {topic}: {dim} order " + " > ".join(lab[i] for i in order))
    return ver + 1, new


def define(con, topic, dim, pairs, why):
    """The research team rewrites category definitions (label=definition): one new codebook version."""
    ver, cb = latest_codebook(con, topic)
    new = json.loads(json.dumps(cb))
    by_label = {c["label"].lower(): c for c in new["dimensions"][dim]}
    for p in pairs:
        label, _, text = p.partition("=")
        c = by_label.get(label.strip().lower())
        if not c or not text.strip():
            raise SystemExit(f"STOP: give label=definition with a {dim} label of {topic}: {', '.join(by_label)}")
        c["definition"] = text.strip()
    con.execute("INSERT INTO codebooks VALUES (?,?,?,?,?)", (topic, ver + 1, json.dumps(new, ensure_ascii=False),
                f"definitions set by the research team ({why})", C.now()))
    con.commit()
    print(f"Codebook v{ver + 1} for {topic}: new definitions for " + ", ".join(p.partition("=")[0] for p in pairs))


def focus_check(topic, states, match, n):
    """A targeted look before an on-demand read: n entries in these states that match `match` (e.g. the rule's own
    words), read with the latest codebook. The trail-wide pilot can hold none of them (the canister lesson, Dec 3).
    Writes focus_<topic>.md with each account's categories, for the research team to read."""
    C.TRACE["off"] = True
    with closing(db()) as con, closing(C.base()) as B0:
        ver, cb = latest_codebook(con, topic)
        rx, mx = re.compile(SPEC[topic]["rx"], re.I), re.compile(match, re.I)
        pool = [r["row"] for r in B0.execute(
            f"SELECT e.row, t.text FROM entries e JOIN entry_text t USING(row) WHERE e.year BETWEEN ? AND ? "
            f"AND e.state IN ({','.join('?' * len(states))}) ORDER BY e.row", (*YEARS, *states)) if mx.search(r["text"] or "")]
        rows = random.Random(f"focus:{topic}:{match}").sample(pool, min(n, len(pool)))
        step = f"focus:{match}@{ver}"
        schema = struct_schema(cb)

        def ask(row):
            facts, text, _ = material(C.base_local(), row, rx)
            return enforce(topic, C.chat(struct_prompt(topic, cb, facts, text), schema, num_predict=500, step="focus"))

        run_step(con, topic, rows, step, ask, f"Focus check, {topic}: {match}")
        A = reads(con, topic, step)
        lab = {d: {c["id"]: c["label"] for c in cats} for d, cats in cb["dimensions"].items()}
        L = [f"# Focus check: {topic}, {len(rows)} of {len(pool)} entries in {', '.join(states)} matching '{match}' "
             f"(codebook v{ver}, {C.now()})", ""]
        for d in cb["dimensions"]:
            L.append(f"**{d}**: " + ", ".join(f"{lab[d].get(k, k)} {v}" for k, v in
                                              Counter(a.get(d) for a in A.values() if "error" not in a).most_common()))
        L += ["", "## Accounts"]
        for row in rows:
            a = A.get(row) or {}
            L.append(f"- entry {row} ({a.get('kind')}): {a.get('summary', '')} [" +
                     "; ".join(f"{d}: {lab[d].get(a.get(d), a.get(d))}" for d in cb["dimensions"]) +
                     f"; reason: {a.get('reason') or '-'}]")
        path = os.path.join(C.APP, f"focus_{topic.replace(' ', '_')}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")
        print("\n".join(L[:6]) + f"\n\nWritten: {path}")


def full_read(topic, states=None):
    """The precompute: every 2011-2025 entry that mentions the topic, newest first, read once with the latest codebook
    (the pilot's structured read). Stored in readings; resumable; waits while the queue is busy."""
    C.TRACE["off"] = True
    with closing(db()) as con, closing(C.base()) as B0:
        con.executescript("""CREATE TABLE IF NOT EXISTS readings (topic TEXT, row INTEGER, year INTEGER, region TEXT,
            codebook INTEGER, answer TEXT, model TEXT, time TEXT, PRIMARY KEY(topic,row));""")
        ver, cb = latest_codebook(con, topic)
        if not cb:
            raise SystemExit(f"STOP: no codebook for {topic}: run the pilot first.")
        rx = re.compile(SPEC[topic]["rx"], re.I)
        print(f"[{C.now()}] Finding the entries that mention {topic} (a few minutes, nothing else shows)...", flush=True)
        in_states = {r[0] for r in B0.execute(f"SELECT row FROM entries WHERE state IN ({','.join('?' * len(states))})",
                                              states)} if states else set()
        done = {r[0] for r in con.execute("SELECT row FROM readings WHERE topic=? AND codebook=? AND answer NOT LIKE "
                                          "'{\"error%'", (topic, ver))}
        rows = [(r["row"], r["year"], r["region"]) for r in B0.execute(
            "SELECT e.row, e.year, e.region, t.text FROM entries e JOIN entry_text t USING(row) WHERE e.year BETWEEN ? AND ? "
            "ORDER BY e.year DESC, e.row", YEARS) if rx.search(r["text"] or "") and r["row"] not in done
            and (not states or r["row"] in in_states)]
        print(f"[{C.now()}] {VERSION}: full read of {topic} with codebook v{ver}: {len(rows):,} entries to read "
              f"({len(done):,} done).", flush=True)
        schema = struct_schema(cb)

        def one(item):
            row = item[0]
            facts, text, _ = material(C.base_local(), row, rx)
            try:
                return item, enforce(topic, C.chat(struct_prompt(topic, cb, facts, text), schema, num_predict=500,
                                                   step=f"read {topic}"))
            except RuntimeError as ex:
                return item, {"error": str(ex)}

        bar = tqdm(total=len(rows), desc=f"Reading {topic}", unit="entry", dynamic_ncols=True, smoothing=0.05)
        failed = 0
        with ThreadPoolExecutor(C.WORKERS) as pool:
            for k in range(0, len(rows), 60):
                wait_turn()
                for (row, year, region), ans in pool.map(one, rows[k:k + 60]):
                    failed += "error" in ans
                    con.execute("INSERT OR REPLACE INTO readings VALUES (?,?,?,?,?,?,?,?)",
                                (topic, row, year, region, ver, json.dumps(ans, ensure_ascii=False), C.CHAT_MODEL, C.now()))
                con.commit()
                bar.update(len(rows[k:k + 60]))
        bar.close()
        kinds = Counter(json.loads(a).get("kind", "error") for (a,) in
                        con.execute("SELECT answer FROM readings WHERE topic=?", (topic,)))
        print(f"[{C.now()}] Done: {topic}, " + ", ".join(f"{k} {v:,}" for k, v in kinds.most_common()) +
              (f". {failed} failed this run: run again to retry them." if failed else "."))


def pilot(topic):
    if topic not in SPEC:
        raise SystemExit(f"No such topic: {topic} (topics: {', '.join(SPEC)})")
    C.TRACE["off"] = True
    with closing(db()) as con, closing(C.base()) as B0:
        rows = sample(con, B0, topic)
        print(f"[{C.now()}] {VERSION}: pilot for {topic}, {len(rows)} entries.", flush=True)
        rx = re.compile(SPEC[topic]["rx"], re.I)

        def mat(row):
            return material(C.base_local(), row, rx)

        def ask_open(row):
            facts, text, _ = mat(row)
            return C.chat(open_prompt(topic, facts, text), OPEN_SCHEMA, num_predict=350, step="pilot open")

        run_step(con, topic, rows, "open", ask_open, f"1/4 Open read, {topic}")
        build_codebook(con, topic)
        ver, cb = latest_codebook(con, topic)
        print(f"[{C.now()}] Codebook v{ver}: " + "; ".join(f"{d}: {len(c) - 2} categories" for d, c in cb["dimensions"].items()))
        read_with(con, topic, rows, ver, cb, mat)
        g = gates(con, topic, cb, ver)
        history = ""
        if not all(g["pass"].values()) and ver == 1:            # one automatic retry (managers' problems stop here)
            failed = [k for k, v in g["pass"].items() if not v]
            print(f"[{C.now()}] Gates failed ({', '.join(failed)}): revising the codebook and reading again.", flush=True)
            history = (f"Attempt 1 (codebook v1) failed: {', '.join(failed)}. Agreement " +
                       "; ".join(f"{d} {100 * v:.0f}%" for d, v in g["dims"].items()) +
                       f"; overlap {100 * g['overlap']:.0f}%; reasons {100 * g['reason']:.0f}%. The codebook was revised "
                       "automatically and the same entries read again; this report is attempt 2.")
            ver, cb = revise_codebook(con, topic, cb, ver, g)
            read_with(con, topic, rows, ver, cb, mat)
            g = gates(con, topic, cb, ver)
            prim = SPEC[topic]["primary"]
            if not g["pass"]["overlap"] and prim not in (cb.get("precedence") or {}):
                print(f"[{C.now()}] Still overlapping: adding a precedence order and reading again.", flush=True)
                history += " Categories still overlapped, so a precedence order was added (attempt 3)."
                ver, cb = set_precedence(con, topic, prim)
                read_with(con, topic, rows, ver, cb, mat)
        report(con, topic, history)


def main():
    ap = argparse.ArgumentParser(description=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("pilot"); a.add_argument("topic")
    a = sub.add_parser("report"); a.add_argument("topic")
    a = sub.add_parser("precedence"); a.add_argument("topic"); a.add_argument("dim")
    a.add_argument("order", nargs="?", help='labels most serious first, separated by ">"')
    a = sub.add_parser("read"); a.add_argument("topic")
    a.add_argument("--states", nargs="*", help="read only entries in these states (on-demand topics), e.g. GA")
    a = sub.add_parser("focus"); a.add_argument("topic"); a.add_argument("--states", nargs="+", required=True)
    a.add_argument("--match", required=True); a.add_argument("--n", type=int, default=24)
    a = sub.add_parser("define"); a.add_argument("topic"); a.add_argument("dim")
    a.add_argument("--set", action="append", required=True, help='"label=definition"; repeat for more')
    a.add_argument("--why", default="tightened after the accuracy check")
    args = ap.parse_args()
    print(VERSION, flush=True)
    if args.cmd == "pilot":
        C.preflight((C.CHAT_MODEL,))
        pilot(args.topic)
    elif args.cmd == "read":
        C.preflight((C.CHAT_MODEL,))
        full_read(args.topic, args.states)
    elif args.cmd == "focus":
        C.preflight((C.CHAT_MODEL,))
        focus_check(args.topic, args.states, args.match, args.n)
    elif args.cmd == "define":
        with closing(db()) as con:
            define(con, args.topic, args.dim, args.set, args.why)
    elif args.cmd == "precedence":
        with closing(db()) as con:
            set_precedence(con, args.topic, args.dim,
                           [x.strip() for x in args.order.split(">")] if args.order else None)
    else:
        with closing(db()) as con:
            report(con, args.topic)


if __name__ == "__main__":
    sys.exit(main())
