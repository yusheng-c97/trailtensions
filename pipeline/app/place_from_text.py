"""place_from_text.py: find where an entry was from the place names in its own text (base pass, no model, no GPU).

Version 1.0 (2026-11-29). build_base places an entry from coordinates, the start/destination fields, a state named
in the title, a paired copy, or its journal neighbours. It never reads the entry text, so "lunch at the Clarendon
shelter" left the entry "place unknown". This pass:
  1. builds a list of named places (shelters, lean-tos, huts, gaps, campsites, hostels, notches, ...) from the
     start/destination fields of entries placed by COORDINATES, keeping a name only when at least 3 such entries
     agree on one state for it (85%+), so names shared between states (Woods Hole) are left out;
  2. checks itself first: on entries that HAVE coordinates, it places them from their text alone and reports how
     often that agrees with the coordinates (state and region). Nothing is written if region agreement < 90%;
  3. places each unknown entry from the names in its title, start, destination and text, when 75%+ of the named
     places point to one region (the state is the most named state in it);
  4. fills the journal-neighbour gaps again, wider (up to 6 entries between two entries in the same state);
  5. updates the accounts already in results.db (problems run before this pass) to the new places.
Run it after rebuild_base (the rebuild drops it). Close the app and queue first: it writes to trailtensions.db.

Usage (app folder):  py -3.13 -X utf8 place_from_text.py [--dry-run]
"""
import argparse, json, os, re, sqlite3, time
from collections import Counter, defaultdict

VERSION = "place_from_text 1.0"
APP = os.path.dirname(os.path.abspath(__file__))
REGION = {**dict.fromkeys(["GA", "NC", "TN"], "Southeast"), "VA": "Virginia",
          **dict.fromkeys(["WV", "MD", "PA", "NJ", "NY"], "Mid-Atlantic"),
          **dict.fromkeys(["CT", "MA", "VT", "NH", "ME"], "New England")}
KEY = (r"shelter|lean[\s-]?to|hut|gap|campsite|camp\s?site|tent\s?site|campground|hostel|notch|state\s+park|"
       r"falls|pond|knob|bald|mountain|mtn|mt|peak|road|rd|hwy|highway|trailhead|inn|lodge|motel|outfitters?")
KEY_RX = re.compile(r"\b(" + KEY + r")\b", re.I)
WORD_RX = re.compile(r"[A-Za-z][A-Za-z'’.]*")
STOP = set("""a an the at to from of in on near past by before after into onto for and or with toward towards next
last first second third this that our my his her their its another other same old new big little small upper lower
north south east west nb sb nobo sobo hike hiked hiking walk walked lunch dinner breakfast camp camped camping stay
stayed staying slept sleep reached reach arrived got made make passed pass up down over around through about
mile miles mi day days today tonight yesterday tomorrow morning night evening afternoon is was were be been""".split())
MIN_VOTES, MIN_SHARE, ENTRY_SHARE, CHECK_MIN = 3, 0.85, 0.75, 0.90


def norm(w):
    return re.sub(r"[^a-z0-9]+", "", w.lower())


def names_in(text):
    """Candidate place names: 1-3 words before a place word ("Clarendon Shelter", "Lake Tiorati", "Gooch Mountain
    Shelter"), normalised. Each is (name, position)."""
    out = []
    for m in KEY_RX.finditer(text or ""):
        before = WORD_RX.findall(text[max(0, m.start() - 60):m.start()])[-3:]
        key = norm(re.sub(r"\s+", "", m.group(1)))
        key = {"mtn": "mountain", "mt": "mountain", "rd": "road", "highway": "hwy", "leanto": "leanto",
               "camp site": "campsite", "campsite": "campsite", "tentsite": "campsite", "outfitter": "outfitters"}.get(key, key)
        for k in range(1, len(before) + 1):              # suffixes: "clarendon shelter", "the clarendon shelter", ...
            words = [norm(w) for w in before[-k:]]
            if not all(words) or words[0] in STOP:
                continue
            if k == 1 and len(words[0]) < 3:
                continue
            out.append((" ".join(words + [key]), m.start()))
    return out


def build_gazetteer(B):
    votes = defaultdict(Counter)
    for e in B.execute("SELECT start_location, destination, state FROM entries WHERE place_source='coordinates'"):
        for f in (e[0], e[1]):
            for n, _ in names_in(f or ""):
                votes[n][e[2]] += 1
    gaz = {}
    for n, c in votes.items():
        st, k = c.most_common(1)[0]
        tot = sum(c.values())
        if tot >= MIN_VOTES and k / tot >= MIN_SHARE:
            gaz[n] = st
    return gaz


def place_of(gaz, title, start, dest, text):
    """(state, region, names used) or None. Field names count twice: they say where the day was."""
    c = Counter()
    used = []
    for f, wgt in ((title, 2), (start, 2), (dest, 2), (text, 1)):
        seen = set()
        for n, _ in names_in(f or ""):
            if n in gaz and n not in seen:
                seen.add(n)
                c[gaz[n]] += wgt
                used.append(n)
    if not c:
        return None
    reg = Counter()
    for st, k in c.items():
        reg[REGION[st]] += k
    r, k = reg.most_common(1)[0]
    if k / sum(reg.values()) < ENTRY_SHARE:
        return None
    st = max((s for s in c if REGION[s] == r), key=lambda s: c[s])
    return st, r, used


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ap.add_argument("--base", default=os.path.join(APP, "trailtensions.db"))
    ap.add_argument("--results", default=os.path.join(APP, "results.db"))
    a = ap.parse_args()
    t0 = time.time()
    B = sqlite3.connect(a.base, timeout=60)
    B.row_factory = sqlite3.Row
    gaz = build_gazetteer(B)
    print(f"{VERSION}: {len(gaz)} place names with one state (from entries placed by coordinates)")
    # 2. self-check on entries with coordinates, text only (no fields: they built the list)
    n = ok_s = ok_r = tried = 0
    for e in B.execute("SELECT e.row, e.state, e.title, t.text FROM entries e JOIN entry_text t USING(row) "
                       "WHERE e.place_source='coordinates' AND e.row % 7 = 0"):
        tried += 1
        p = place_of(gaz, None, None, None, e["text"])
        if p:
            n += 1
            ok_s += p[0] == e["state"]
            ok_r += p[1] == REGION.get(e["state"])
    cov = n / max(1, tried)
    acc_r, acc_s = ok_r / max(1, n), ok_s / max(1, n)
    print(f"self-check on {tried} entries with coordinates: text alone gave a place for {n} ({cov:.0%}); "
          f"region agrees {acc_r:.1%}, state agrees {acc_s:.1%}")
    if acc_r < CHECK_MIN:
        raise SystemExit(f"STOP: region agreement {acc_r:.1%} is under {CHECK_MIN:.0%}; nothing written. Tell Claude.")
    # 3. unknown entries
    upd, examples = [], []
    for e in B.execute("SELECT e.row, e.title, e.start_location, e.destination, t.text FROM entries e JOIN entry_text t "
                       "USING(row) WHERE e.place_source='unknown'"):
        p = place_of(gaz, e["title"], e["start_location"], e["destination"], e["text"])
        if p:
            upd.append((p[0], p[1], "name in text", e["row"]))
            if len(examples) < 12:
                examples.append((e["row"], p[0], ", ".join(sorted(set(p[2]))[:4])))
    total_unknown = B.execute("SELECT COUNT(*) FROM entries WHERE place_source='unknown'").fetchone()[0]
    print(f"unknown entries: {total_unknown}; placed from names in their text: {len(upd)}")
    for r, st, ns in examples:
        print(f"  row {r}: {st} from {ns}")
    if a.dry_run:
        print("Dry run: nothing written.")
        return
    B.executemany("UPDATE entries SET state=?, region=?, place_source=? WHERE row=?", upd)
    B.commit()
    # 4. journal neighbours, wider
    es = defaultdict(list)
    for e in B.execute("SELECT row, journal_key, entry_date, year, state, place_source FROM entries WHERE journal_key IS NOT NULL"):
        es[e["journal_key"]].append(dict(e))
    fill = []
    from datetime import datetime

    def key(e):
        for f in ("%A, %B %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%m/%d/%Y"):
            try:
                return (datetime.strptime((e["entry_date"] or "").strip(), f), e["row"])
            except ValueError:
                pass
        return (datetime(e["year"] or 1900, 1, 1), e["row"])

    for L in es.values():
        L.sort(key=key)
        known = [i for i, e in enumerate(L) if e["state"] and e["place_source"] != "unknown"]
        for i, j in zip(known, known[1:]):
            if 1 < j - i <= 7 and L[i]["state"] == L[j]["state"]:
                for k in range(i + 1, j):
                    if L[k]["place_source"] == "unknown":
                        fill.append((L[i]["state"], REGION[L[i]["state"]], "journal neighbours", L[k]["row"]))
    B.executemany("UPDATE entries SET state=?, region=?, place_source=? WHERE row=? AND place_source='unknown'", fill)
    left = B.execute("SELECT COUNT(*) FROM entries WHERE place_source='unknown'").fetchone()[0]
    B.execute("INSERT OR REPLACE INTO meta VALUES ('place_from_text', ?)", (json.dumps({
        "script": VERSION, "run": time.strftime("%Y-%m-%d %H:%M"), "names": len(gaz), "placed_from_text": len(upd),
        "placed_by_neighbours": len(fill), "unknown_before": total_unknown, "unknown_after": left,
        "self_check": {"entries": tried, "coverage": round(cov, 3), "region_agrees": round(acc_r, 3),
                       "state_agrees": round(acc_s, 3)}}),))
    B.commit()
    print(f"journal neighbours filled: {len(fill)}; unknown now {left} (was {total_unknown})")
    # 5. accounts already in results.db
    if os.path.exists(a.results):
        R = sqlite3.connect(a.results, timeout=60)
        place = {r[0]: (r[1], r[2], r[3]) for r in B.execute("SELECT row, state, region, place_source FROM entries")}
        rows = [(*place[r[0]], r[0]) for r in R.execute("SELECT DISTINCT row FROM mentions WHERE kind NOT LIKE 'pass%'")
                if r[0] in place]
        R.executemany("UPDATE mentions SET state=?, region=?, place_source=? WHERE row=? AND kind NOT LIKE 'pass%'", rows)
        R.commit()
        print(f"accounts in results.db updated for {len(rows)} entries")
    print(f"Done in {(time.time() - t0) / 60:.1f} min.")


if __name__ == "__main__":
    main()
