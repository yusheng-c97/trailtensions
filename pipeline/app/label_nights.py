"""label_nights.py: a night record for every journal entry 2011-2025 (base pass): where the hiker slept, and what
kind of place it was. Stored once in nights.db, so every manager problem uses the same facts instead of guessing
them again (pipeline 1.8 shows them to the model and checks its choices against them).

Version 1.1 (2026-11-29): "named spot" (a named gap or creek, campsite not said) apart from "stealth", after the
pilot read "Sassafras Gap" and "Big Cedar" as stealth. Entries read by an older version are read again.
Version 1.0 (2026-11-29).
Site types (one per entry):
  shelter area       a shelter, lean-to or hut, or the tent sites at one (designated)
  campsite           a named or designated campsite or tent site that is not at a shelter, or a campground
  named spot         a named gap, creek, summit or bald where the entry does not say whether it is a campsite
  stealth            off any site: the entry says stealth or dispersed, or a spot they found or made
  lodging            hostel, hotel, motel, inn, cabin, lodge, a trail angel's house
  home               the hiker's own home or a friend's, off the trail
  not hiking         no night on or near the trail (zero day at home, before or after the hike)
  unclear            the entry does not say where they slept
Rules first (no model): a destination that names a shelter, lean-to, hut, campsite, campground, hostel, hotel,
motel, inn, cabin, lodge or "home" settles it. The model reads the rest (short answer, temperature 0).

Order: entries already used by a problem first, then newest first. Resumable: run it again and it continues. It gives the GPU to the queue: while a problem is
queued or running (or a manager's explanation is being tested) it waits.

Usage (app folder):
  py -3.13 -X utf8 label_nights.py --pilot 200   time 200 model reads, write nights_pilot.txt to check them
  py -3.13 -X utf8 label_nights.py --used-only   only entries already used by a problem (hours)
  py -3.13 -X utf8 label_nights.py               the full pass (days; stop with Ctrl+C any time and run again)
  py -3.13 -X utf8 label_nights.py --status
"""
import argparse, json, os, random, re, sqlite3, time
from concurrent.futures import ThreadPoolExecutor

from tqdm import tqdm

import common as C

VERSION = "label_nights 1.1"
NIGHTS_DB = os.path.join(C.APP, "nights.db")
YEARS = (2011, 2025)
TYPES = ["shelter area", "campsite", "named spot", "stealth", "lodging", "home", "not hiking", "unclear"]
RULES = [  # destination field -> site type; first match wins
    (re.compile(r"\bstealth|dispersed\b", re.I), "stealth"),
    (re.compile(r"\bshelter|lean[\s-]?to|\bhut\b", re.I), "shelter area"),
    (re.compile(r"camp\s?site|tent\s?site|campground|camping area", re.I), "campsite"),
    (re.compile(r"hostel|hotel|motel|\binn\b|cabin|lodge|b\s?&\s?b\b|bed and breakfast", re.I), "lodging"),
    (re.compile(r"^\s*home\b|\bmy home\b|\bat home\b", re.I), "home"),
]
SCHEMA = {"type": "object", "properties": {
    "slept_at": {"type": "string"},
    "site_type": {"type": "string", "enum": TYPES},
    "evidence": {"type": "string"}}, "required": ["slept_at", "site_type", "evidence"]}
TEXT_HEAD, TEXT_TAIL = 2500, 4500


def db():
    con = sqlite3.connect(NIGHTS_DB, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS nights (row INTEGER PRIMARY KEY, year INTEGER, slept_at TEXT, site_type TEXT,
      source TEXT, evidence TEXT, evidence_check TEXT, model TEXT, time TEXT);
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);""")
    return con


def rule_type(dest):
    for rx, t in RULES:
        if dest and rx.search(dest):
            return t
    return None


def prompt(e):
    t = e["text"] or ""
    if len(t) > TEXT_HEAD + TEXT_TAIL:                  # the night is usually told at the end of the day's entry
        t = t[:TEXT_HEAD] + "\n[...]\n" + t[-TEXT_TAIL:]
    return f"""One Appalachian Trail journal entry. Where did the WRITER (and their own group) sleep the night this
entry ends with?
- slept_at: the place, a few words as written ("Clarendon Shelter", "a flat spot past the gap", "Mountain Crossings
  hostel"), or "" if not said.
- site_type: one of
  "shelter area": a shelter, lean-to or hut, including tenting at the shelter's tent sites;
  "campsite": a campsite or tent site the entry names or calls a campsite (not at a shelter), or a campground;
  "named spot": a named gap, creek, summit or bald ("Sassafras Gap", "Justus Creek") when the entry does not say
     whether they used a campsite there;
  "stealth": the entry shows they were off any site: stealth or dispersed camping, a spot they found or made;
  "lodging": hostel, hotel, motel, inn, cabin, lodge, or a trail angel's house;
  "home": their own or a friend's home, off the trail;
  "not hiking": no night on or near the trail in this entry (before or after the hike, a day at home);
  "unclear": the entry does not say where they slept.
  Choose only what the entry shows. Stopping "short of the shelter" without saying where is "unclear".
- evidence: one EXACT sentence from the entry that shows it ("" for unclear).

Title: {e['title'] or ''}
Day: {e['start_location'] or '?'} -> {e['destination'] or '?'} ({e['entry_date'] or e['year']})
<entry>
{t}
</entry>"""


def busy():
    """The queue or a manager comes first."""
    if os.path.exists(os.path.join(C.APP, "manager_job.busy")) and \
            time.time() - os.path.getmtime(os.path.join(C.APP, "manager_job.busy")) < 300:
        return True
    try:
        with C.results() as R:
            return bool(R.execute("SELECT COUNT(*) FROM problems WHERE status IN ('queued','running')").fetchone()[0])
    except Exception:
        return False


def one(e):
    try:
        a = C.chat(prompt(e), SCHEMA, num_predict=220, step="nights", aid=f"row:{e['row']}")
    except RuntimeError as ex:
        return e, None, str(ex)
    a["evidence_check"] = C.words_check(a["evidence"], e["text"] or "") if a["evidence"] else ""
    return e, a, None


def todo_rows(N, B, limit=None, sample=None, used_only=False):
    done = {r[0] for r in N.execute("SELECT row FROM nights WHERE source='destination' OR model LIKE ?",
                                    (f"%{VERSION}",))}
    q = ("SELECT e.row, e.year, e.entry_date, e.title, e.start_location, e.destination FROM entries e "
         "WHERE e.year BETWEEN ? AND ? ORDER BY e.year DESC, e.row DESC")
    rows = [dict(r) for r in B.execute(q, YEARS) if r["row"] not in done]
    try:                                              # entries already in a problem go first (they are used now)
        with C.results() as R:
            used = {r[0] for r in R.execute("SELECT DISTINCT row FROM mentions")}
        rows.sort(key=lambda r: r["row"] not in used)  # stable: newest first within each part
        if used_only:
            rows = [r for r in rows if r["row"] in used]
    except Exception:
        pass
    if sample:
        random.Random(7).shuffle(rows)
        rows = rows[:sample]
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pilot", type=int, default=0)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--used-only", action="store_true", help="only entries already used by a problem (hours, not days)")
    a = ap.parse_args()
    C.TRACE["off"] = True
    N, B = db(), C.base()
    total = B.execute("SELECT COUNT(*) FROM entries WHERE year BETWEEN ? AND ?", YEARS).fetchone()[0]
    if a.status:
        c = dict(N.execute("SELECT source, COUNT(*) FROM nights GROUP BY 1").fetchall())
        t = dict(N.execute("SELECT site_type, COUNT(*) FROM nights GROUP BY 1").fetchall())
        print(f"{sum(c.values())} of {total} entries ({YEARS[0]}-{YEARS[1]}) have a night record: {c}\n{t}")
        return
    # 1. rules (instant)
    rows = todo_rows(N, B, used_only=a.used_only)
    ruled = [(r["row"], r["year"], (r["destination"] or "").strip(), rule_type(r["destination"]), "destination", None,
              None, None, C.now()) for r in rows if rule_type(r["destination"])]
    if not a.pilot and ruled:
        N.executemany("INSERT OR REPLACE INTO nights VALUES (?,?,?,?,?,?,?,?,?)", ruled)
        N.commit()
        print(f"{len(ruled)} entries settled by their destination field")
    ruled_rows = {r[0] for r in ruled}
    rows = [r for r in rows if r["row"] not in ruled_rows]
    if a.pilot:
        random.Random(7).shuffle(rows)
        rows = rows[:a.pilot]
    C.preflight()
    print(f"{VERSION}: {len(rows)} entries for the model ({'pilot' if a.pilot else 'full pass'}), newest first")
    t0, n, errors, out = time.time(), 0, 0, []
    bar = tqdm(total=len(rows), desc="Night records", unit="entry", dynamic_ncols=True, smoothing=0.05)
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(rows), 60):
            said = False
            while not a.pilot and busy():
                if not said:
                    tqdm.write(f"[{C.now()}] Waiting: the queue has a problem to run (it goes first).")
                    said = True
                time.sleep(60)
            batch = []
            for r in rows[k:k + 60]:
                t = B.execute("SELECT text FROM entry_text WHERE row=?", (r["row"],)).fetchone()
                batch.append(r | {"text": t["text"] if t else ""})
            done = list(pool.map(one, batch))
            bar.update(len(done))
            for e, res, err in done:
                if res is None:
                    errors += 1
                    continue
                n += 1
                N.execute("INSERT OR REPLACE INTO nights VALUES (?,?,?,?,?,?,?,?,?)",
                          (e["row"], e["year"], res["slept_at"].strip(), res["site_type"], "model", res["evidence"],
                           res["evidence_check"], f"{C.CHAT_MODEL} {VERSION}", C.now()))
                out.append((e, res))
            N.commit()
            el = time.time() - t0
            rate = el / max(1, n)
            bar.set_postfix_str(f"{rate:.1f} s each, {errors} failed")
    bar.close()
    if a.pilot:
        rate = (time.time() - t0) / max(1, n)
        full = len(todo_rows(N, B)) - len([1 for r in todo_rows(N, B) if rule_type(r["destination"])])
        with open(os.path.join(C.APP, "nights_pilot.txt"), "w", encoding="utf-8") as f:
            f.write(f"{VERSION} pilot: {n} entries, {rate:.1f} s each; the full pass (~{full} model entries) would take "
                    f"about {rate * full / 3600:.0f} hours\n\n")
            for e, r in out:
                f.write(f"row {e['row']} {e['year']} | {e['start_location']} -> {e['destination']}\n  {r['site_type']}"
                        f" | {r['slept_at']} | {r['evidence'][:200]} ({r['evidence_check']})\n")
        print(f"Pilot: {rate:.1f} s per entry; full pass about {rate * full / 3600:.0f} hours. Wrote nights_pilot.txt.")
    N.execute("INSERT OR REPLACE INTO meta VALUES ('last_run', ?)", (json.dumps({"script": VERSION, "time": C.now(),
              "read": n, "failed": errors}),))
    N.commit()


if __name__ == "__main__":
    main()
