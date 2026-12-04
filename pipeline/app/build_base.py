"""build_base.py: build the shared base (Stage 0) as one SQLite database for TrailTensions. No GPU.

Version 1.4 (2026-11-26): moments carry interventions: their own (labels_dm/interventions_dm.jsonl, label_iv_dm.py),
or, for a moment that is the same decision as a v2 behavior, that behavior's (labels_rt). iv_source says which.
1.3: moments carry v2_bid (the same decision as a v2 behavior).
1.2: entries come from both label files (a few hundred entries are only in the decision-moments
file); stores each entry's journal text (entry_text), so the app needs no other file.
Inputs (in --data):  labels_v2/labels_v2.jsonl, labels_rt/labels_rt.jsonl, labels_dm/labels_dm_clean.jsonl,
                     embeddings/row_pairs.csv, geo/cb_2018_us_state_20m.zip
                     labels_dm/interventions_dm.jsonl (optional: until label_iv_dm.py has run, only linked
                     moments have interventions)
Output:              --db (default <data>/../app/trailtensions.db), rebuilt from scratch every run

Tables
  meta       base version, build time, input files (size, modified time), counts
  entry_text the journal text of each entry (as in the notebook's entries_with_body; part offsets refer to it)
  entries    one row per journal entry with kept text: journal key, scrape, year, date, title, places,
             coordinates, state, region, place_source, number of parts, characters of kept text
  behaviors  v2 behaviors whose quote is in kept text, with reason types and interventions (labels_rt)
  moments    decision moments from labels_dm_clean (2011-2025), with the norm fields and interventions
  behaviors_fts, moments_fts   full-text indexes (description, reason, evidence, ...) for wide selection

Place: state from coordinates (in one of the 14 AT states); else a place name seen elsewhere with coordinates;
else a state named in the start or destination text; else the paired new-scrape copy of an old entry; else
the same journal's entries just before and after, when both are in the same state; else unknown.
Regions are the ATC's four regional offices.

Usage:  py -3.13 -X utf8 build_base.py
"""
import argparse, csv, io, json, os, re, sqlite3, time, zipfile
from collections import Counter, defaultdict

import contextlib
import shapefile   # pip install pyshp

VERSION = "build_base 1.4"
ap = argparse.ArgumentParser()
ap.add_argument("--data", default=os.environ.get("TT_DATA", "data"))
ap.add_argument("--db", default=None)
ap.add_argument("--no-text", action="store_true", help="skip the journal text (quick test builds)")
args = ap.parse_args()
D = args.data
DB = args.db or os.path.join(os.path.dirname(D.rstrip("/\\")), "app", "trailtensions.db")
INPUTS = {"v2": "labels_v2/labels_v2.jsonl", "rt": "labels_rt/labels_rt.jsonl", "dm": "labels_dm/labels_dm_clean.jsonl",
          "pairs": "embeddings/row_pairs.csv", "states": "geo/cb_2018_us_state_20m.zip"}
OPTIONAL = {"iv": "labels_dm/interventions_dm.jsonl"}
print(VERSION)
for k, p in INPUTS.items():
    if not os.path.exists(os.path.join(D, p)):
        raise SystemExit(f"STOP: input missing: {os.path.join(D, p)}")

AT_STATES = {"GA": "Georgia", "NC": "North Carolina", "TN": "Tennessee", "VA": "Virginia", "WV": "West Virginia",
             "MD": "Maryland", "PA": "Pennsylvania", "NJ": "New Jersey", "NY": "New York", "CT": "Connecticut",
             "MA": "Massachusetts", "VT": "Vermont", "NH": "New Hampshire", "ME": "Maine"}
REGION = {**dict.fromkeys(["GA", "NC", "TN"], "Southeast"), "VA": "Virginia",
          **dict.fromkeys(["WV", "MD", "PA", "NJ", "NY"], "Mid-Atlantic"),
          **dict.fromkeys(["CT", "MA", "VT", "NH", "ME"], "New England")}


def jl(rel):
    with open(os.path.join(D, rel), encoding="utf-8") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                pass


def s(v):
    v = "" if v is None else str(v).strip()
    return "" if v.lower() in ("nan", "none") else v


def num(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


# ── State polygons (14 AT states) ──
with zipfile.ZipFile(os.path.join(D, INPUTS["states"])) as z:
    names = z.namelist()
    shp = [n for n in names if n.endswith(".shp")][0]
    rd = shapefile.Reader(shp=io.BytesIO(z.read(shp)), shx=io.BytesIO(z.read(shp[:-4] + ".shx")),
                          dbf=io.BytesIO(z.read(shp[:-4] + ".dbf")))
POLY = []                                   # (abbr, bbox, [rings])
fields = [f[0] for f in rd.fields[1:]]
for sr in rd.shapeRecords():
    ab = dict(zip(fields, sr.record))["STUSPS"]
    if ab not in AT_STATES:
        continue
    pts, parts = sr.shape.points, list(sr.shape.parts) + [len(sr.shape.points)]
    rings = [pts[parts[i]:parts[i + 1]] for i in range(len(parts) - 1)]
    POLY.append((ab, sr.shape.bbox, rings))


def in_ring(x, y, ring):
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def state_at(lat, lon):
    if lat is None or lon is None:
        return None
    for ab, (x0, y0, x1, y1), rings in POLY:
        if x0 <= lon <= x1 and y0 <= lat <= y1 and sum(in_ring(lon, lat, r) for r in rings) % 2 == 1:
            return ab
    return None


# ── Entries from the v2 file (it holds every entry part with kept text) ──
t0 = time.time()
E = {}
beh_raw = []


def add_entry(x):
    r = int(x["row"])
    e = E.get(r)
    a, b = int(x.get("char_start") or 0), int(x.get("char_end") or 0)
    if e is None:
        link = s(x.get("entry_link"))
        m = re.search(r"/entries/(\d+)", link)
        author = s(x.get("author_old_scrape"))
        E[r] = e = {"row": r, "journal_key": ("tj:" + m.group(1)) if m else ("author:" + author.lower() if author else None),
                    "scrape": "new" if link else "old", "year": int(x["year"]) if s(x.get("year")).isdigit() else None,
                    "entry_date": s(x.get("entry_date")), "title": s(x.get("entry_title")), "entry_link": link,
                    "start_location": s(x.get("start_location")), "destination": s(x.get("destination")),
                    "lat": num(x.get("latitude")), "lon": num(x.get("longitude")), "n_parts": int(x.get("n_parts") or 1),
                    "text_chars": 0}
    e["text_chars"] += max(0, b - a)
    return r, e


for x in jl(INPUTS["v2"]):
    r, e = add_entry(x)
    for i, bh in enumerate(x.get("behaviors") or []):
        if bh.get("in_kept_text") is True:
            beh_raw.append((r, int(x["part"]), i, e["year"], bh))
n_v2 = len(E)
seen_parts = set()
for x in jl(INPUTS["dm"]):                       # entries only in the decision-moments file
    r = int(x["row"])
    if r not in E or r in seen_parts:              # a new entry, or a further part of one added here
        seen_parts.add(r)
        add_entry(x)
print(f"{len(E)} entries ({len(E) - n_v2} only in the decision-moments file), {len(beh_raw)} v2 behaviors in kept "
      f"text ({time.time() - t0:.0f} s)")

# ── Place ──
NORMP = re.compile(r"[^a-z0-9]+")


def pname(v):
    v = NORMP.sub(" ", v.lower()).strip()
    return v if len(v) >= 4 else ""


STATE_PAT = re.compile(r"(?:^|[\s,(/-])(" + "|".join(AT_STATES) + r")(?=$|[\s,.)/-])|\b("
                       + "|".join(AT_STATES.values()) + r")\b")
FULL2AB = {v.lower(): k for k, v in AT_STATES.items()}


def state_in_text(t):
    """The LAST state named (abbreviation in capitals, or full name): in "A, TN to B, NC" that is where the day ended.
    Region-level agreement with coordinates: 95%."""
    out = None
    for m in STATE_PAT.finditer(s(t)):
        out = m.group(1) or FULL2AB[m.group(2).lower()]
    return out


src = Counter()
for e in E.values():
    st = state_at(e["lat"], e["lon"])
    e["state"], e["place_source"] = (st, "coordinates") if st else (None, None)
# gazetteer: place names whose coordinates agree on one state
votes = defaultdict(Counter)
for e in E.values():
    if e["state"] == e["state"] and e["place_source"] == "coordinates":
        for k in ("destination", "start_location"):
            n = pname(e[k])
            if n:
                votes[n][e["state"]] += 1
GAZ = {n: c.most_common(1)[0][0] for n, c in votes.items()
       if sum(c.values()) >= 2 and c.most_common(1)[0][1] / sum(c.values()) >= 0.8}
for e in E.values():
    if e["state"]:
        continue
    for k in ("destination", "start_location"):
        n = pname(e[k])
        if n in GAZ:
            e["state"], e["place_source"] = GAZ[n], "place name"
            break
    if not e["state"]:
        for k in ("destination", "title", "start_location"):
            st = state_in_text(e[k])
            if st:
                e["state"], e["place_source"] = st, "state named in text"
                break
# old entries paired with a new-scrape copy
with open(os.path.join(D, INPUTS["pairs"]), encoding="utf-8") as f:
    for p in csv.DictReader(f):
        hi, lo = int(p["row_high"]), int(p["row_low"])
        for a, b in ((hi, lo), (lo, hi)):
            ea, eb = E.get(a), E.get(b)
            if ea and eb and eb["state"] is None and ea["state"] and ea["place_source"] != "paired copy":
                eb["state"], eb["place_source"] = ea["state"], "paired copy"
# same journal, neighbours on both sides in the same state
MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def date_key(e):
    t = e["entry_date"].lower()
    m = re.search(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", t) or None
    if m and m.group(1) in MON:
        return (int(m.group(3)), MON[m.group(1)], int(m.group(2)))
    m = re.search(r"day\s+(\d{1,2})\s+of\s+([a-z]{3})[a-z]*,?\s+(\d{4})", t)
    if m and m.group(2) in MON:
        return (int(m.group(3)), MON[m.group(2)], int(m.group(1)))
    return (e["year"] or 0, 0, 0)


byj = defaultdict(list)
for e in E.values():
    if e["journal_key"]:
        byj[e["journal_key"]].append(e)
for es in byj.values():
    es.sort(key=lambda e: (date_key(e), e["row"]))
    known = [i for i, e in enumerate(es) if e["state"] and e["place_source"] != "journal neighbours"]
    for a, b in zip(known, known[1:]):
        if b - a > 1 and b - a <= 4 and es[a]["state"] == es[b]["state"]:
            for i in range(a + 1, b):
                if not es[i]["state"]:
                    es[i]["state"], es[i]["place_source"] = es[a]["state"], "journal neighbours"
for e in E.values():
    if not e["state"]:
        e["place_source"] = "unknown"
    e["region"] = REGION.get(e["state"], "Region unknown")
    src[e["place_source"]] += 1
print("place sources:", dict(src))

# ── Database ──
os.makedirs(os.path.dirname(DB), exist_ok=True)
tmp = DB + ".building"
if os.path.exists(tmp):
    os.remove(tmp)
con = sqlite3.connect(tmp)
con.executescript("""
PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE entries (row INTEGER PRIMARY KEY, journal_key TEXT, scrape TEXT, year INTEGER, entry_date TEXT,
  title TEXT, entry_link TEXT, start_location TEXT, destination TEXT, lat REAL, lon REAL, state TEXT, region TEXT,
  place_source TEXT, n_parts INTEGER, text_chars INTEGER);
CREATE TABLE entry_text (row INTEGER PRIMARY KEY, text TEXT);
CREATE TABLE behaviors (bid TEXT PRIMARY KEY, row INTEGER, part INTEGER, idx INTEGER, year INTEGER,
  topic TEXT, closest_code TEXT, kind TEXT, description TEXT, evidence TEXT, actor TEXT, action TEXT,
  observed_type TEXT, norm_side TEXT, rule_awareness TEXT, stance TEXT, reason TEXT, reason_basis TEXT,
  reason_source TEXT, time_reference TEXT, damage_level TEXT, damage_target TEXT, damage_description TEXT,
  location TEXT, time_of_day TEXT, weather TEXT, trail_condition TEXT, crowding TEXT, hiker_state TEXT,
  environment_driver TEXT, environment_detail TEXT, other_conditions TEXT, conditions_source TEXT,
  evidence_check TEXT, reason_types TEXT, interventions TEXT);
CREATE TABLE moments (mid TEXT PRIMARY KEY, row INTEGER, part INTEGER, year INTEGER, topic_area TEXT,
  topic_detail TEXT, description TEXT, evidence TEXT, options TEXT, choice TEXT, actor TEXT, action TEXT,
  conditions TEXT, reason TEXT, reason_basis TEXT, outcome TEXT, time_reference TEXT, stance TEXT,
  involves_rule_or_norm TEXT, norm_side TEXT, norm_status TEXT, norm_use INTEGER, norm_side_final TEXT,
  norm_code_final TEXT, v2_code TEXT, v2_norm_side TEXT, recheck TEXT, evidence_check TEXT,
  v2_bid TEXT,            -- the v2 behavior that is the same decision (shared quote), if any
  interventions TEXT,     -- JSON list, same fields as behaviors.interventions; NULL = not labeled yet
  iv_source TEXT);        -- 'moment' (label_iv_dm) or 'v2 behavior' (taken from the linked behavior)
""")
con.executemany("INSERT INTO entries VALUES (:row,:journal_key,:scrape,:year,:entry_date,:title,:entry_link,"
                ":start_location,:destination,:lat,:lon,:state,:region,:place_source,:n_parts,:text_chars)",
                E.values())

# ── Journal text, from the same entry list the labeling scripts used ──
n_text = 0
if not args.no_text:
    nbp = os.path.join(D, "chunk_classify.ipynb")
    if not os.path.exists(nbp):
        raise SystemExit(f"STOP: {nbp} not found (needed for the journal text; use --no-text to skip)")
    nb = json.load(open(nbp, encoding="utf-8"))
    src_cells = {c["id"]: "".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"}
    g = {}
    print("loading journal text (a few minutes)...")
    cwd = os.getcwd()
    os.chdir(D)
    with contextlib.redirect_stdout(io.StringIO()):
        exec(src_cells["config"], g)
        exec(src_cells["load-data"], g)
    os.chdir(cwd)
    ents = g["entries_with_body"]
    batch = []
    for r in E:
        t = s(ents[r].get("Journal Story"))
        batch.append((r, t))
        n_text += bool(t)
        if len(batch) >= 20000:
            con.executemany("INSERT INTO entry_text VALUES (?,?)", batch)
            batch = []
    con.executemany("INSERT INTO entry_text VALUES (?,?)", batch)
    del ents, g
    print(f"journal text stored for {n_text} entries")

RT = {}
for x in jl(INPUTS["rt"]):
    RT[(int(x["row"]), int(x["part"]), int(x["idx"]))] = x
BCOLS = ["topic", "closest_code", "kind", "description", "evidence", "actor", "action", "observed_type", "norm_side",
         "rule_awareness", "stance", "reason", "reason_basis", "reason_source", "time_reference", "damage_level",
         "damage_target", "damage_description", "location", "time_of_day", "weather", "trail_condition", "crowding",
         "hiker_state", "environment_driver", "environment_detail", "other_conditions", "conditions_source",
         "evidence_check"]
n_rt = 0
rows = []
for r, part, i, year, bh in beh_raw:
    rt = RT.get((r, part, i))
    n_rt += rt is not None
    rows.append([f"v2:{r}:{part}:{i}", r, part, i, year] + [s(bh.get(c)) for c in BCOLS] +
                [json.dumps(rt["reason_types"], ensure_ascii=False) if rt else None,
                 json.dumps(rt["interventions"], ensure_ascii=False) if rt else None])
con.executemany(f"INSERT INTO behaviors VALUES ({','.join('?' * (5 + len(BCOLS) + 2))})", rows)
print(f"behaviors: {len(rows)}, with reason types / interventions: {n_rt}")

import hashlib
IV = {}
if os.path.exists(os.path.join(D, OPTIONAL["iv"])):
    for x in jl(OPTIONAL["iv"]):
        IV[(int(x["row"]), int(x["part"]), x["key"])] = x["interventions"]      # last line wins
else:
    print(f"note: {OPTIONAL['iv']} not found; only moments linked to a v2 behavior get interventions")
BIV = {f"v2:{r}:{p}:{i}": rt["interventions"] for (r, p, i), rt in RT.items()}
n_iv = Counter()
MCOLS = ["topic_area", "topic_detail", "description", "evidence", "options", "choice", "actor", "action", "conditions",
         "reason", "reason_basis", "outcome", "time_reference", "stance", "involves_rule_or_norm", "norm_side",
         "norm_status"]
rows, seen = [], set()
for x in jl(INPUTS["dm"]):
    for m in x.get("moments", []):
        key = hashlib.sha1((s(m.get("description")) + "|" + s(m.get("evidence"))).encode("utf-8")).hexdigest()[:12]
        mid = f"dm:{x['row']}:{x['part']}:{key}"
        if mid in seen:
            continue
        seen.add(mid)
        bid = s(m.get("v2_bid")) or None
        if bid and bid in BIV:                          # one decision, one set: the linked behavior's
            ivs, ivsrc = BIV[bid], "v2 behavior"
        elif (int(x["row"]), int(x["part"]), key) in IV:
            ivs, ivsrc = IV[(int(x["row"]), int(x["part"]), key)], "moment"
        else:
            ivs, ivsrc = None, None
        n_iv[ivsrc or "not labeled"] += 1
        rows.append([mid, int(x["row"]), int(x["part"]), x.get("year")] + [s(m.get(c)) for c in MCOLS] +
                    [int(bool(m.get("norm_use"))), s(m.get("norm_side_final")), s(m.get("norm_code_final")),
                     s(m.get("v2_code")), s(m.get("v2_norm_side")),
                     json.dumps(m.get("recheck"), ensure_ascii=False) if m.get("recheck") else None,
                     s(m.get("evidence_check")), bid,
                     json.dumps(ivs, ensure_ascii=False) if ivs is not None else None, ivsrc])
con.executemany(f"INSERT INTO moments VALUES ({','.join('?' * len(rows[0]))})", rows)
print(f"moments: {len(rows)}; interventions from: {dict(n_iv)}")

con.executescript("""
CREATE INDEX b_row ON behaviors(row); CREATE INDEX m_row ON moments(row); CREATE INDEX m_v2 ON moments(v2_bid);
CREATE INDEX e_year ON entries(year); CREATE INDEX e_region ON entries(region);
CREATE VIRTUAL TABLE behaviors_fts USING fts5(bid UNINDEXED, description, reason, evidence, location, tokenize='porter');
INSERT INTO behaviors_fts SELECT bid, description, reason, evidence, location FROM behaviors;
CREATE VIRTUAL TABLE moments_fts USING fts5(mid UNINDEXED, description, options, reason, evidence, topic_detail, tokenize='porter');
INSERT INTO moments_fts SELECT mid, description, options, reason, evidence, topic_detail FROM moments;
""")
meta = {"script": VERSION, "built": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base_version": "base-" + time.strftime("%Y%m%d-%H%M"), "regions": json.dumps(REGION),
        "counts": json.dumps({"entries": len(E), "entries_with_text": n_text, "behaviors": len(beh_raw), "moments": len(rows),
                              "place_sources": dict(src), "moment_interventions": dict(n_iv)}),
        "inputs": json.dumps({k: {"path": p, "bytes": os.path.getsize(os.path.join(D, p)),
                                  "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(os.path.join(D, p))))}
                              for k, p in {**INPUTS, **OPTIONAL}.items() if os.path.exists(os.path.join(D, p))})}
con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
con.commit()
con.close()
if os.path.exists(DB):
    os.replace(DB, DB + ".previous")
os.replace(tmp, DB)
print(f"-> {DB}  ({os.path.getsize(DB) / 1e6:.0f} MB, {time.time() - t0:.0f} s), {meta['base_version']}")
