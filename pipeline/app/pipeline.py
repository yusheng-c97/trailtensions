"""pipeline.py: the TrailTensions problem pipeline (guideline stages 1-3) with a first-come-first-served queue.

Version 1.7 (2026-11-29), after the Blood Mountain review:
- Pass-through mode for problems tied to one stretch of trail and a season (the definition has a "situation":
  places inside, nearby places, places with similar names elsewhere, season, first year). Stage 2 starts from
  every hiker whose journal route reaches the stretch in season (entry start/destination fields), one account per
  hiker pass, read with all their entries around it: did they spend a night inside (and with a canister, food
  stored another way, or not said) or stay outside (because of the rule, for other reasons = the alternative, or
  no reason). The rule-in-force season and place come from the selection, so off-season, pre-rule and
  same-name places elsewhere (Woods Hole Hostel, VA) are not counted. Command: situation PID file.json.
- Every account gets a plain summary of the entry (what the hiker did and why); views show it in place of quote
  fragments. The judged reason is the reason for THIS decision ("" when none), not the labeling pass's reason.
- One entry, one choice: several accounts of the writer in one entry are merged; when they disagree, the whole
  entry is read once more and its final choice kept. Accounts are "about" the problem only when the decision
  itself shows, not just the place.
- Assign no longer copies quote fragments; summaries of explanations are written from account summaries.
Version 1.7.1 (2026-11-29): "passed" means the hike came to the section (walking through without stopping counts;
  so do stopping just before it, slack-packing or skipping it by car); a seventh group, stayed outside because of
  the risk the rule is about (bear activity, closures), counted on the kept side; command reread.
Version 1.8 (2026-11-29), for accuracy on any manager's problem:
- The model sees each entry's stored night record (label_nights.py: where the hiker slept and what kind of place)
  and its place found from the text (place_from_text.py). It chooses an option only when the passage shows it.
- Consistency check: options are tagged with the kinds of night they fit; an account whose choice contradicts its
  entry's night record (e.g. "stealth camp" for a night at a shelter) is read again with the conflict pointed out.
- Accuracy check: a second, differently worded reading of up to 30 accounts per option; the page shows how many
  agree, and warns under 80%. Command: audit PID. Command rejudge PID OPTIONS re-reads chosen options.
Version 1.8.1: the check for pass-through problems asks three plain questions (slept inside or outside; kept the
  rule; why) and maps them to a group; the first version listed the group labels bare, and its second reading put
  Neels Gap hostel nights "inside" or "none", so it disagreed for the wrong reason. The general check now gets the
  problem's full definition.
Version 1.9 (2026-11-29): pass-through problems also read every entry elsewhere on the trail that mentions the
  equipment (bear canisters): whether the hiker used one, did without, or gave a view, and why. These accounts feed
  the explanations and are shown marked with their region, but are never counted in the section's numbers.
Version 1.10 (2026-11-29): for problems with regions, accounts placed in another region are kept (no longer left
  out): judged after the in-region ones, used in explanations after them, shown marked "Elsewhere: <region>",
  and never counted (bars, splits, accuracy check).
Version 1.11 (2026-11-29): other regions are an OPTION per problem ("include_elsewhere", a box on the problem form;
  command elsewhere PID turns it on later); off, they are left out as before 1.10. Raw-entry fallback: when the
  pre-made labels give fewer than 300 accounts (before options are found) or fewer than 100 hikers' own accounts
  about the decision (after judging), every entry's own text is searched (the 3-sentence window embeddings by
  meaning, plus the keywords) and up to 2,000 entries are judged as accounts marked "raw"; the page says so.

Version 1.6.2 (2026-11-29): database writes happen after each batch's model calls, not during them, so the web
server is never kept waiting (it froze while a problem ran).
Version 1.6 (2026-11-28): after assigning, each explanation gets a short plain summary of what its hikers say
(no numbers: counts are shown beside it) and three typical quotes, so a long list of similar accounts can be read
at a glance. Command: summarize PID (for problems finished before 1.6).
Version 1.5.1 (2026-11-28): the problem's "Since" year is applied at selection (it was only stored), and the
queue window prints what it is doing (problem picked up, finished, waiting, errors).
Version 1.5 (2026-11-28): the judge also says whether the rule played a part in the choice (rule_part). After
judging, an option is split in two when both parts are sizeable: keeping to the rule -> "... because of the rule"
/ "... no sign the rule played a part" (Blood Mountain: hikers who planned around the canister zone vs hikers
who stopped at Neels Gap anyway); breaking it -> "... knowing the rule" / "... no sign they knew the rule". Command: split PID (asks the rule question for older runs, then splits).
Version 1.4 (2026-11-26): when the problem has regions, accounts placed in other regions are left out at selection
(they were never shown, only judged); accounts with no known place stay in, marked, and come after known-place
accounts in the selection cap, the judging order within a year, option discovery and the stage 3 sample.
New command: reset PID (clears a problem's results and queues it again). Revise refers to draft explanations by
number and, for more than 35 drafts, merges them in parts first (the first real run proposed 103 and the single
revise answer ran past its length limit). Every model call is written to
traces/problem_<pid>.jsonl (prompt, raw answer, outcome, seconds); reset keeps the old trace as .reset-<time>. Version 1.1 (2026-11-26): the manager's own explanation is optional at stage 1; managers usually enter it after
reading hikers' explanations (view 3). Each hypothesis records when it was entered.
Version 1.2: the manager gives no options (that would frame the data); stage 2 finds the hikers' options in the
journals before judging. Version 1.3: one account per decision: a v2 behavior and the decision moment(s) linked
to it by a shared quote are merged into one account (the moment, which has the options and choice). Stage 1 asks only for the problem, region and since-year (both optional), what is out of
scope, and optionally the manager's own explanation. Base: trailtensions.db (read only). Results: results.db (kept across base rebuilds).

  Stage 1  draft   the manager's words -> a written problem definition (the manager edits and confirms it)
  Stage 2  mentions: select wide (search terms + nearest neighbours), then one judgment per account against the
           problem: about it? which option? does a rule apply there? A second judgment for uncertain answers.
  Stage 3  explanations: propose from stated own-experience reasons on a sample balanced by option and period,
           in rounds until three rounds add nothing; revise (one list, split, merge, drop); assign 0-2 per stated
           account with the hiker's words; tag toolbox trays as "could address".
Every judgment keeps its words and a check that they are in the entry. Every step is resumable.

Usage
  py -3.13 -X utf8 pipeline.py draft "Why do hikers camp off designated sites?"    stage 1 draft (prints its pid)
  py -3.13 -X utf8 pipeline.py add problem.json      add a written definition straight to the queue
  py -3.13 -X utf8 pipeline.py queue <pid>           confirm a draft: put it in the queue
  py -3.13 -X utf8 pipeline.py run                   work through the queue, oldest first, until it is empty
  py -3.13 -X utf8 pipeline.py run --watch           the same, then keep waiting for new problems (used by the app)
  py -3.13 -X utf8 pipeline.py status                list problems
  py -3.13 -X utf8 pipeline.py reset <pid>           clear a problem's results and queue it again
  py -3.13 -X utf8 pipeline.py split <pid>           older runs: ask whether the rule played a part, split options
  py -3.13 -X utf8 pipeline.py situation <pid> f.json  pass-through mode for a stretch of trail and a season (then reset)
  py -3.13 -X utf8 pipeline.py reread <pid> no,out_alt [f.json]  read some passes again, redo explanations (queued)
  py -3.13 -X utf8 pipeline.py rejudge <pid> b,c,unclear  judge some options' accounts again (queued)
  py -3.13 -X utf8 pipeline.py audit <pid>         the accuracy check again, now
  py -3.13 -X utf8 pipeline.py elsewhere <pid>     pass-through: add accounts from elsewhere, redo explanations (queued)
  py -3.13 -X utf8 pipeline.py trace <pid> --aid m:123     every model call for one account (asked and answered)
  py -3.13 -X utf8 pipeline.py trace <pid> --step options  option discovery rounds (also: judge, propose, revise, assign)
  py -3.13 -X utf8 pipeline.py trace <pid> --last 20 > out.txt   the last 20 calls, saved to a text file
"""
import argparse, json, os, random, re, sqlite3, sys, time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from tqdm import tqdm

import common as C

VERSION = "pipeline 2.1.1"
MAX_SELECT = int(os.environ.get("TT_MAX_SELECT", 30000))     # wide-selection cap; when hit, the run says so
NN_PER_QUERY = int(os.environ.get("TT_NN", 3000))             # nearest neighbours per search sentence
ROUND_SIZE = 30             # accounts read per proposal round
STOP_AFTER = 3              # rounds in a row with nothing new
MAX_ROUNDS = 60
TRAYS = ["infrastructure", "education", "regulation"]
REASON_TYPES = ["Fatigue or pace", "Weather", "Crowding or space", "Comfort or preference", "Cost or money",
                "Safety or fear", "Did not know the rule or place", "Disagreed with the rule", "Social or group",
                "Schedule or time", "Gear or equipment", "Water or food", "Health or injury", "Rule or official guidance",
                "Convenience", "Scenery or experience", "Wildlife", "Trail or terrain", "Advice from others",
                "Facility condition"]


def log(R, pid, stage, msg):
    R.execute("INSERT INTO log VALUES (?,?,?,?)", (pid, C.now(), stage, msg))
    R.commit()
    tqdm.write(f"[{C.now()}] problem {pid} {stage}: {msg}")


LOCK = os.path.join(C.APP, "worker.lock")
MANAGER_BUSY = os.path.join(C.APP, "manager_job.busy")    # written by the web server while it tests a manager's explanation


def manager_pause():
    """A manager is waiting on their own explanation: let it have the GPU, then carry on."""
    said = False
    while os.path.exists(MANAGER_BUSY) and time.time() - os.path.getmtime(MANAGER_BUSY) < 300:
        if not said:
            tqdm.write(f"[{C.now()}] Paused: a manager's explanation is being tested first.")
            said = True
        heartbeat()
        time.sleep(10)
    if said:
        tqdm.write(f"[{C.now()}] Resuming.")


def heartbeat():
    try:
        os.utime(LOCK, None)
    except OSError:
        pass


def _pid_alive(pid):
    """Is a process with this id running? (Windows: OpenProcess + exit code; elsewhere: signal 0.)"""
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return bool(ok) and code.value == 259          # STILL_ACTIVE
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def lock_is_live():
    """The lock belongs to a running worker: touched in the last 3 minutes AND its process still exists.
    A window closed with X leaves the file behind; its process is gone, so the lock no longer counts."""
    if not os.path.exists(LOCK) or time.time() - os.path.getmtime(LOCK) >= 180:
        return False
    try:
        pid = int(open(LOCK).read().split()[0])
    except (OSError, ValueError, IndexError):
        return True
    return pid == os.getpid() or _pid_alive(pid)


def take_lock():
    """Only one queue worker at a time. A lock from a closed window or crash (process gone, or untouched for 3
    minutes) is taken over."""
    if lock_is_live():
        raise SystemExit("Another queue worker is already running (worker.lock). Nothing to do in this window.")
    with open(LOCK, "w") as f:
        f.write(f"{os.getpid()} {C.now()}")
    import atexit
    atexit.register(lambda: os.path.exists(LOCK) and os.remove(LOCK))


def setp(R, pid, **kw):
    R.execute(f"UPDATE problems SET {', '.join(k + '=?' for k in kw)} WHERE pid=?", (*kw.values(), pid))
    R.commit()
    heartbeat()


# ═════════════════════════ Stage 1: problem definition ═════════════════════════
REGION_CHOICES = ["whole trail", "Southeast", "Virginia", "Mid-Atlantic", "New England"]
DEF_SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string"},
    "decision": {"type": "string"},
    "region": {"type": "string", "enum": REGION_CHOICES},
    "since": {"type": "string"},
    "out_of_scope": {"type": "array", "items": {"type": "string"}},
    "manager_explanation": {"type": "string"},
    "questions_for_manager": {"type": "array", "items": {"type": "string"}},
    "one_stretch": {"type": "boolean"},
    "stretch": {"type": "object", "properties": {
        "description": {"type": "string"}, "inside": {"type": "array", "items": {"type": "string"}},
        "outside": {"type": "array", "items": {"type": "string"}}, "elsewhere": {"type": "array", "items": {"type": "string"}},
        "season_from": {"type": "string"}, "season_to": {"type": "string"}, "comply": {"type": "string"},
        "depart": {"type": "string"}, "topic": {"type": "string"}, "equipment": {"type": "string"},
        "risk": {"type": "string"}},
        "required": ["description", "inside", "outside", "elsewhere", "season_from", "season_to", "comply", "depart",
                     "topic", "equipment", "risk"]}},
    "required": ["title", "decision", "region", "since", "out_of_scope", "manager_explanation",
                 "questions_for_manager", "one_stretch", "stretch"]}


def draft_definition(text):
    prompt = f"""A trail manager described a problem in their own words (inside <manager>). Write it as a problem
definition with these fields. Use plain words a manager would use. Do not add facts the manager did not give;
when something is missing, leave the field short and add a question for the manager instead.

- title: a short name for the problem
- decision: the decision hikers face, in one sentence (e.g. "where to camp when a designated site is required")
  Describe the decision neutrally: do NOT list or suggest the choices hikers make (those are found in the journals).
- region: "whole trail" unless the manager's place is clearly in one ATC region: Southeast (GA, NC, TN), Virginia,
  Mid-Atlantic (WV, MD, PA, NJ, NY), New England (CT, MA, VT, NH, ME)
- since: the year the rule or concern began, only if the manager gave it (e.g. "2012"); otherwise ""
- out_of_scope: things that look similar but are not this problem (e.g. fuel canisters for a bear canister problem)
- manager_explanation: ONLY if the manager already gave their own explanation of why hikers do this, copy it in
  their words; otherwise "". It is optional: most managers form their explanation later, after reading hikers'
  explanations. Never ask for it.
- questions_for_manager: what you need the manager to confirm or fill in (not their explanation)
- one_stretch: true ONLY if the problem is about one named stretch of trail with a rule that applies there (e.g.
  a section where a bear canister is required); false for a behavior anywhere on the trail.
- stretch (fill only when one_stretch is true; otherwise empty strings and lists):
  description: the stretch and its rule in one sentence; inside: place names inside the stretch as hikers write
  them (gaps, shelters, campsites, summits; include common misspellings); outside: nearby places just before and
  after it, and the town or hostel stops next to it; elsewhere: places elsewhere with the same or similar names;
  season_from / season_to: when the rule applies, as MM-DD ("01-01" and "12-31" if all year); comply: what keeping
  the rule inside looks like ("kept their food in a bear canister"); depart: what departing looks like ("stored
  food another way"); topic: what it is about in two words ("food storage"); equipment: what the rule needs a
  hiker to carry, or ""; risk: the danger the rule is about, in a few words ("bear activity").
  Only names you are confident about: the manager checks these.

<manager>
{text}
</manager>"""
    d = C.chat(prompt, DEF_SCHEMA, num_predict=1800, step="stage 1 draft")
    st = d.pop("stretch", None) or {}
    if d.pop("one_stretch", False) and st.get("inside"):
        d["situation"] = {"description": st["description"], "inside": st["inside"], "outside": st.get("outside") or [],
                          "elsewhere": st.get("elsewhere") or [], "states": [],
                          "season": {"from": st.get("season_from") or "01-01", "to": st.get("season_to") or "12-31"},
                          "since": since_of(d) or "", "comply": st.get("comply", ""), "depart": st.get("depart", ""),
                          "topic": st.get("topic", ""), "equipment": st.get("equipment", ""), "risk": st.get("risk", "")}
    return d


def since_of(d):
    m = re.search(r"(19|20)\d{2}", str(d.get("since") or (d.get("rule") or {}).get("since") or ""))
    return int(m.group(0)) if m else None


def regions_of(d):
    """The regions the manager chose (several allowed); [] means the whole trail."""
    r = d.get("regions")
    if r is None:
        r = d.get("region") or (d.get("filters") or {}).get("region") or "whole trail"
        r = [r]
    r = [x for x in r if x in REGION_CHOICES[1:]]
    return r


def region_of(d):
    r = regions_of(d)
    return ", ".join(r) if r else "whole trail"


def definition_text(d):
    opts = "\n".join(f"  ({o['id']}) {o['label']}" + (" [keeps to the rule or guidance]" if o.get("keeps_norm") else "")
                     for o in d.get("options") or [])
    old = (d.get("rule") or {}).get("where_applies")
    return (f"PROBLEM: {d['title']}\nDECISION HIKERS FACE: {d['decision']}\n"
            + (f"OPTIONS HIKERS TOOK (found in the journals):\n{opts}\n" if opts else "")
            + f"WHERE: {region_of(d)}" + (f" ({old})" if old else "")
            + f"; SINCE: {since_of(d) or 'not given'}\n"
            f"OUT OF SCOPE: {'; '.join(d.get('out_of_scope') or []) or 'nothing named'}")


def check_definition(d):
    for k in ("title", "decision"):
        if not str(d.get(k, "")).strip():
            raise SystemExit(f"STOP: the definition has no {k}.")
    if d.get("situation"):
        S = d["situation"]
        miss = [k for k in SITUATION_KEYS if not S.get(k)]
        if miss:
            raise SystemExit("STOP: for one stretch of trail, fill in: " + ", ".join(miss) + ".")
        return
    ids = [o["id"] for o in d.get("options") or []]
    if ids and (not 2 <= len(ids) <= 4 or len(set(ids)) != len(ids)):
        raise SystemExit("STOP: options, when given, must be 2 to 4 with different ids.")


# ═════════════════════════ Stage 2: mentions ═════════════════════════
TERMS_SCHEMA = {"type": "object", "properties": {
    "keywords": {"type": "array", "minItems": 5, "maxItems": 30, "items": {"type": "string"}},
    "sentences": {"type": "array", "minItems": 3, "maxItems": 8, "items": {"type": "string"}}},
    "required": ["keywords", "sentences"]}


def search_terms(d):
    prompt = f"""{definition_text(d)}

Write search terms to find, in hikers' journals, every account of a hiker facing this decision, whichever option
they took. Be wide: a missed account cannot be recovered later.
- keywords: 5 to 30 words or short phrases hikers would actually write (include everyday words and trail slang,
  e.g. "stealth site", "tent pad", "bear box"). Avoid words that mostly mean something else.
- sentences: 3 to 8 short descriptions of such accounts, one per option or situation, written like
  "The hiker camped ... because ..."."""
    return C.chat(prompt, TERMS_SCHEMA, num_predict=900, step="stage 2 search terms")


def fts_query(kw):
    toks = [re.sub(r'[^A-Za-z0-9 \'-]', ' ', k).strip() for k in kw]
    return " OR ".join(f'"{t}"' for t in toks if t)


def select_wide(R, pid, d, only_elsewhere=False):
    """only_elsewhere: add, to a problem already selected, the accounts placed in other regions (cmd_elsewhere)."""
    if not only_elsewhere and R.execute("SELECT COUNT(*) FROM mentions WHERE pid=?", (pid,)).fetchone()[0]:
        return                                              # already selected (resume)
    t = search_terms(d)
    B = C.base()
    found = defaultdict(set)
    q = fts_query(t["keywords"])
    for kind, tbl, idc in (("behavior", "behaviors_fts", "bid"), ("moment", "moments_fts", "mid")):
        for (i,) in B.execute(f"SELECT {idc} FROM {tbl} WHERE {tbl} MATCH ?", (q,)):
            found[i].add("keywords")
    R.execute("INSERT INTO search VALUES (?,?,?,?)", (pid, "keywords", json.dumps(t["keywords"]), len(found)))
    C.unload(C.CHAT_MODEL)
    vecs = C.embed_queries(t["sentences"])
    C.unload(C.EMB_MODEL)
    for s, hits in zip(t["sentences"], C.nearest(vecs, NN_PER_QUERY)):
        for i, _ in hits:
            found[i].add("meaning")
        R.execute("INSERT INTO search VALUES (?,?,?,?)", (pid, "sentence", s, len(hits)))
    all_ids, best = C.similarity(vecs)
    sim = {i: float(best[k]) for k, i in enumerate(all_ids) if i in found}
    # ── one account per decision: merge a v2 behavior with the moment(s) that are the same decision ──
    groups = defaultdict(set)                         # v2 behavior id -> linked moment ids (found or not)
    fm = [i for i in found if not i.startswith("v2:")]
    for k in range(0, len(fm), 900):
        chunk = fm[k:k + 900]
        for mid, bid in B.execute(f"SELECT mid, v2_bid FROM moments WHERE v2_bid IS NOT NULL AND mid IN "
                                  f"({','.join('?' * len(chunk))})", chunk):
            groups[bid].add(mid)
    fb = [i for i in found if i.startswith("v2:")]
    for k in range(0, len(fb), 900):
        chunk = fb[k:k + 900]
        for mid, bid in B.execute(f"SELECT mid, v2_bid FROM moments WHERE v2_bid IN ({','.join('?' * len(chunk))})", chunk):
            groups[bid].add(mid)
    merged = 0
    for bid, mids in groups.items():
        keep = min(mids)                              # the moment stands for the decision
        how = set(found.pop(bid, set()))
        merged += bool(how)
        for m_ in mids:
            if m_ != keep and m_ in found:
                how |= found.pop(m_)
                merged += 1
        found[keep] = found.get(keep, set()) | how
        sim[keep] = max([sim.get(keep, -1.0)] + [sim.get(x, -1.0) for x in mids] + [sim.get(bid, -1.0)])
    if merged:
        log(R, pid, "stage 2", f"merged {merged} duplicate records: the same decision in both label sets")
    # The views' time filter is NOT applied here: the mention set covers every year from the problem's "Since" on
    # (views re-count by year). "Since" and the problem's regions ARE applied: earlier years and accounts placed in
    # another region are left out (views never show them); accounts with no known place stay in, after the others.
    regs = set(regions_of(d))
    info = {}
    for i in found:
        if i.startswith("v2:"):
            a = B.execute("SELECT b.row, b.year, b.actor, b.reason_basis, b.reason, e.region, e.state, e.place_source "
                          "FROM behaviors b LEFT JOIN entries e USING(row) WHERE bid=?", (i,)).fetchone()
        else:
            a = B.execute("SELECT m.row, m.year, m.actor, m.reason_basis, m.reason, e.region, e.state, e.place_source "
                          "FROM moments m LEFT JOIN entries e USING(row) WHERE mid=?", (i,)).fetchone()
        if a is not None:                               # None: id not in this base (embeddings from another build)
            info[i] = a
    # 1.10: accounts placed in another region are kept, marked "elsewhere": read and shown with their region, never
    # counted (previously left out)
    elsewhere = {i for i, a in info.items() if regs and C.place_known(a["region"]) and a["region"] not in regs}
    if elsewhere and only_elsewhere:
        have = {r[0] for r in R.execute("SELECT aid FROM mentions WHERE pid=?", (pid,))}
        info = {i: a for i, a in info.items() if i in elsewhere and i not in have}
    elif elsewhere and d.get("include_elsewhere"):
        log(R, pid, "stage 2", f"{len(elsewhere)} accounts are placed outside {', '.join(sorted(regs))}: kept, shown "
                               f"marked as elsewhere, never counted (the problem asks for other regions)")
    elif elsewhere:
        for i in elsewhere:
            del info[i]
        log(R, pid, "stage 2", f"left out {len(elsewhere)} accounts placed outside {', '.join(sorted(regs))} "
                               f"(other regions not asked for)")
        elsewhere = set()
    since = since_of(d)                    # the manager's "Since": journals before that year are not read at all
    older = [i for i, a in info.items() if since and (a["year"] or 0) < since]
    for i in older:
        del info[i]
    if older:
        log(R, pid, "stage 2", f"left out {len(older)} accounts from before {since}")
    ids = list(info)
    capped = len(ids) > MAX_SELECT
    if capped:      # found both ways first; then known place before unknown (when regions are set); then closest
        ids.sort(key=lambda i: (i in elsewhere, -len(found[i]), bool(regs) and not C.place_known(info[i]["region"]),
                                -sim.get(i, -1.0), i))
        ids = ids[:MAX_SELECT]
    rows = []
    for i in ids:
        kind = "elsewhere" if i in elsewhere else ("behavior" if i.startswith("v2:") else "moment")
        a = info[i]
        rows.append((pid, i, kind, a["row"], a["year"], a["region"], a["state"], a["place_source"],
                     "+".join(sorted(found[i])), int(a["actor"] in ("self", "own group")),
                     int(a["reason_basis"] == "stated"), a["reason"]))
    R.executemany("INSERT INTO mentions (pid, aid, kind, row, year, region, state, place_source, found_by, "
                  "own_experience, reason_stated, reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    R.commit()
    n_unk = sum(not C.place_known(r[5]) for r in rows)
    log(R, pid, "stage 2", f"selected {len(rows)} accounts (keywords {sum('keywords' in found[i] for i in ids)}, "
                           f"meaning {sum('meaning' in found[i] for i in ids)}; place unknown {n_unk})" +
        (f"; CAPPED at {MAX_SELECT} of {len(info)}" if capped else ""))


# ── Raw-entry fallback (general problems): when the pre-made labels hold few accounts of the decision ──
RAW_EMB_DIR = os.path.abspath(os.path.join(C.APP, "..", "data", "embeddings"))   # 3-sentence windows of every entry
RAW_TRIGGER_FOUND = 300     # fewer labeled accounts found than this: search the raw text before finding options
RAW_TRIGGER_ABOUT = 100     # fewer own accounts about the problem after judging: search the raw text then
RAW_MAX = 2000              # raw entries added at most (best first)
RAW_WIDTH = 900


def _search_terms_saved(R, pid):
    kw, sents = [], []
    for kind, text in R.execute("SELECT kind, text FROM search WHERE pid=?", (pid,)):
        if kind == "keywords":
            kw = json.loads(text)
        elif kind == "sentence":
            sents.append(text)
    return kw, sents


def raw_window_search(qvecs, top_entries):
    """Best window score per entry over every saved block (streams ~15 GB; a few minutes). {row: (score, start, end)}."""
    import glob
    import numpy as np
    best = {}
    files = sorted(glob.glob(os.path.join(RAW_EMB_DIR, "block_*.npz")))
    Q = qvecs.astype(np.float32).T
    for f in tqdm(files, desc="Raw journal text, by meaning", unit="block", dynamic_ncols=True):
        z = np.load(f)
        if not len(z["rows"]):
            continue
        sc = (z["emb"].astype(np.float32) @ Q).max(axis=1)
        keep = np.argsort(-sc)[:top_entries * 3]
        for k in keep:
            r = int(z["rows"][k])
            if r not in best or sc[k] > best[r][0]:
                best[r] = (float(sc[k]), int(z["starts"][k]), int(z["ends"][k]))
    return dict(sorted(best.items(), key=lambda x: -x[1][0])[:top_entries])


def select_raw(R, pid, d, why):
    """Add entries from the raw journal text (not in the labels) as accounts to judge, marked kind 'raw'."""
    if R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND aid LIKE 'raw:%'", (pid,)).fetchone()[0]:
        return False
    kw, sents = _search_terms_saved(R, pid)
    if not sents or not kw:
        t = search_terms(d)
        kw, sents = kw or t["keywords"], sents or t["sentences"]
    log(R, pid, "stage 2", f"raw text: {why}; searching every journal entry's own text")
    B = C.base()
    have = {r[0] for r in R.execute("SELECT DISTINCT row FROM mentions WHERE pid=?", (pid,))}
    found = {}
    if os.path.isdir(RAW_EMB_DIR):
        C.unload(C.CHAT_MODEL)
        vecs = C.embed_queries(sents)
        C.unload(C.EMB_MODEL)
        for r, v in raw_window_search(vecs, RAW_MAX).items():
            found[r] = {"how": {"meaning"}, "score": v[0], "start": v[1], "end": v[2]}
    else:
        log(R, pid, "stage 2", f"raw text: no window embeddings at {RAW_EMB_DIR}; keywords only")
    kx = re.compile("|".join(r"\b" + re.escape(k.strip()) + r"\b" for k in kw if k.strip()), re.I) if kw else None
    if kx:
        for row, text in B.execute("SELECT row, text FROM entry_text"):
            m = kx.search(text or "")
            if m:
                x = found.setdefault(row, {"how": set(), "score": 0.0, "start": m.start(), "end": m.end()})
                x["how"].add("keywords")
    since, regs = since_of(d), set(regions_of(d))
    include = d.get("include_elsewhere", False)
    rows, n_away, n_old = [], 0, 0
    order = sorted(found.items(), key=lambda x: (-len(x[1]["how"]), -x[1]["score"]))
    for row, x in order:
        if row in have:
            continue
        e = B.execute("SELECT year, region, state, place_source FROM entries WHERE row=?", (row,)).fetchone()
        if not e:
            continue
        if since and (e["year"] or 0) < since:
            n_old += 1
            continue
        away = bool(regs) and C.place_known(e["region"]) and e["region"] not in regs
        if away and not include:
            n_away += 1
            continue
        rows.append((pid, f"raw:{pid}:{row}", "elsewhere" if away else "raw", row, e["year"], e["region"], e["state"],
                     e["place_source"], "raw " + "+".join(sorted(x["how"])), 1, 0, None,
                     json.dumps({"start": x["start"], "end": x["end"], "score": round(x["score"], 4)})))
        if len(rows) >= RAW_MAX:
            break
    R.executemany("INSERT INTO mentions (pid, aid, kind, row, year, region, state, place_source, found_by, "
                  "own_experience, reason_stated, reason, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    d["raw_fallback"] = {"why": why, "added": len(rows), "time": C.now()}
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
    R.commit()
    log(R, pid, "stage 2", f"raw text: added {len(rows)} entries to judge (left out: {n_old} before the Since year"
                           + (f", {n_away} in other regions" if n_away else "") + ")")
    return bool(rows)


def raw_block(B, aid, width=RAW_WIDTH):
    """A raw-text account: no labels, just the entry around the best-matching window."""
    with closing(C.results()) as r:
        m = r.execute("SELECT row, detail FROM mentions WHERE aid=?", (aid,)).fetchone()
    det = json.loads(m["detail"] or "{}")
    e = B.execute("SELECT e.year, e.entry_date, e.start_location, e.destination, e.state, t.text FROM entries e "
                  "JOIN entry_text t USING(row) WHERE row=?", (m["row"],)).fetchone()
    text = e["text"] or ""
    a, b = max(0, det.get("start", 0) - width), min(len(text), det.get("end", 0) + width)
    rec = "From the raw journal text (this entry has no pre-made label for this decision)."
    where = " to ".join(x for x in (e["start_location"], e["destination"]) if x) or "not given"
    meta = f"Year: {e['year']}; place: {where}; state: {e['state'] or 'unknown'}"
    n = C.night_of(m["row"])
    if n and n["site_type"] != "unclear":
        meta += (f"\nStored night record for this entry (the night it ends with): {n['site_type']}"
                 f"{' at ' + n['slept_at'] if n['slept_at'] else ''}")
    return rec, meta, text[a:b], text


def own_about(R, pid):
    return R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND final_about='yes' AND own_experience=1 AND "
                     "COALESCE(kind,'')!='elsewhere'", (pid,)).fetchone()[0]



# ═════════════════════════ v2 lens: a manager's frame applied to stored topic readings (topics.py) ═════════════════════════
TOPICS_DB = os.path.join(C.APP, "topics.db")
LENS_MIN_OPTION = 15                 # categories with fewer accounts in the frame are joined as "another way (other)"


def is_lens_mode(d):
    return bool(d.get("lens"))


def _topics():
    con = sqlite3.connect(f"file:{TOPICS_DB}?mode=ro", uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def _codebook(T, topic):
    r = T.execute("SELECT version, codebook FROM codebooks WHERE topic=? ORDER BY version DESC LIMIT 1", (topic,)).fetchone()
    if not r:
        raise RuntimeError(f"no topic readings for {topic}: run topics.py pilot and read first")
    return r["version"], json.loads(r["codebook"])


def _in_frame(L, e):
    """The lens frame, decided in code: states, season (month-day of the entry date), years."""
    if L.get("states") and (e["state"] or "") not in L["states"]:
        return False
    if L.get("since") and (e["year"] or 0) < int(L["since"]):
        return False
    if L.get("season"):
        dt = parse_date(e["entry_date"])
        if not dt:
            return False
        md = dt.strftime("%m-%d")
        if not (L["season"][0] <= md <= L["season"][1]):
            return False
    return True


def _in_section(L, e, det):
    rx = names_rx((L.get("section") or {}).get("inside"))
    if not rx:
        return False
    n = C.night_of(e["row"]) or {}
    return bool(rx.search(" ".join(x or "" for x in (e["start_location"], e["destination"], n.get("slept_at"), det.get("where")))))


def lens_options(L, cb, counts):
    """The groups are the topic's categories for the lens dimension (no model): the ones in L["kept"] keep the norm.
    Small categories are joined per side; "other" is left out of the groups (shown as not said or unclear)."""
    dim = L["dim"]
    opts, small = [], {True: [], False: []}
    for c in cb["dimensions"][dim]:
        if c["id"] in ("other", "not said"):
            continue
        kept = c["id"] in L["kept"]
        if counts.get(c["id"], 0) >= LENS_MIN_OPTION:
            opts.append({"id": chr(ord("a") + len(opts)), "label": c["label"][0].upper() + c["label"][1:],
                         "keeps_norm": kept, "categories": [c["id"]], "definition": c["definition"]})
        else:
            small[kept].append(c)
    for kept in (True, False):
        if small[kept]:
            names = ", ".join(c["label"] for c in small[kept])
            opts.append({"id": chr(ord("a") + len(opts)), "keeps_norm": kept, "categories": [c["id"] for c in small[kept]],
                         "label": (names[0].upper() + names[1:]) if len(small[kept]) == 1 else
                         ("Other ways on this side: " + names), "definition": "; ".join(c["definition"] for c in small[kept])})
    return opts


def select_lens(R, pid, d):
    """Accounts = topic readings in the frame (one per entry). Group, reason and summary come from the reading; the frame
    and the section come from code. Side panels (trouble, related topics) are computed here and stored in the definition."""
    L = d["lens"]
    if R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND kind='topic'", (pid,)).fetchone()[0]:
        return d
    B = C.base()
    T = _topics()
    ver, cb = _codebook(T, L["topic"])
    lab = {dm: {c["id"]: c["label"] for c in cats} for dm, cats in cb["dimensions"].items()}
    if L["dim"] not in lab or [k for k in L["kept"] if k not in lab[L["dim"]]]:
        raise RuntimeError(f"the lens names a dimension or category the {L['topic']} codebook (v{ver}) does not have: "
                           f"{L['dim']} {L['kept']} (has: {', '.join(f'{i} {x}' for i, x in lab.get(L['dim'], {}).items())})")
    picked, counts = [], Counter()
    for r in T.execute("SELECT row, answer FROM readings WHERE topic=?", (L["topic"],)):
        a = json.loads(r["answer"])
        if a.get("kind") not in ("own", "others"):
            continue
        e = B.execute("SELECT row, year, entry_date, region, state, start_location, destination FROM entries WHERE row=?",
                      (r["row"],)).fetchone()
        if not e or not _in_frame(L, e):
            continue
        picked.append((e, a))
        if a["kind"] == "own":
            counts[a.get(L["dim"])] += 1
    if not d.get("options"):
        d["options"], d["options_origin"] = lens_options(L, cb, counts), f"the {L['topic']} codebook (v{ver})"
    cat2opt = {c: o["id"] for o in d["options"] for c in o["categories"]}
    rows = []
    for e, a in picked:
        det = {"lens": L["topic"], "codebook": ver, **{dm: lab[dm].get(a.get(dm), a.get(dm)) for dm in cb["dimensions"]},
               "where": a.get("where", ""), "evidence": a.get("evidence", ""), "slept": a.get("slept", "")}
        det["in_section"] = _in_section(L, e, det)
        opt = cat2opt.get(a.get(L["dim"]), "unclear")
        reason = (a.get("reason") or "").strip()
        rows.append((pid, f"topic:{pid}:{e['row']}", "topic", e["row"], e["year"], e["region"], e["state"], "record",
                     f"{L['topic']} reading v{ver}", "yes", opt, "yes", a.get("evidence", ""), "", "", "", "yes", opt,
                     int(a["kind"] == "own"), int(bool(reason)), reason, C.CHAT_MODEL, C.now(), None, None,
                     a.get("summary", ""), json.dumps(det, ensure_ascii=False)))
    R.executemany("INSERT OR REPLACE INTO mentions (pid, aid, kind, row, year, region, state, place_source, found_by, about, "
                  "option, rule_applies, words, words_check, why, second, final_about, final_option, own_experience, "
                  "reason_stated, reason, model, time, rule_part, rule_part_words, summary, detail) VALUES "
                  f"({','.join('?' * 27)})", rows)
    d["panels"] = lens_panels(B, T, L, cb, picked)
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
    R.commit()
    n_sec = sum(1 for r in rows if json.loads(r[-1])["in_section"])
    log(R, pid, "stage 2", f"lens on the {L['topic']} readings (codebook v{ver}): {len(rows)} accounts in the frame "
                           f"({sum(r[18] for r in rows)} the hikers' own; {n_sec} in the rule's section); groups: " +
        "; ".join(f"{o['label']} {sum(1 for r in rows if r[17] == o['id'] and r[18])}" for o in d["options"]))
    return d


def lens_panels(B, T, L, cb, picked, only_rows=None):
    """Shown-only lists for the page: trouble with the topic in the frame, and each related topic in the frame."""
    panels = []
    lab = {c["id"]: c["label"] for c in cb["dimensions"].get("trouble", [])}
    items = []
    for e, a in picked:
        t = a.get("trouble")
        if a["kind"] == "own" and t and t not in ("not said",):
            items.append({"row": e["row"], "year": e["year"], "label": lab.get(t, t), "text": a.get("summary", ""),
                          "in_section": _in_section(L, e, {"where": a.get("where", "")}), "place": a.get("where", "")})
    if items:
        panels.append({"title": f"Trouble with {L['topic']} that hikers wrote about", "counts": Counter(i["label"] for i in items).most_common(),
                       "items": sorted(items, key=lambda i: (-(i["year"] or 0), i["row"]))})
    for rel in L.get("related") or []:
        try:
            rv, rcb = _codebook(T, rel["topic"])
        except RuntimeError:
            continue
        rl = {dm: {c["id"]: c["label"] for c in cats} for dm, cats in rcb["dimensions"].items()}
        items = []
        for r in T.execute("SELECT row, answer FROM readings WHERE topic=?", (rel["topic"],)):
            a = json.loads(r["answer"])
            if a.get("kind") != "own" or (rel.get("only") and a.get(rel["only"][0]) not in rel["only"][1]):
                continue
            if only_rows is not None and r["row"] not in only_rows:
                continue
            e = B.execute("SELECT row, year, entry_date, region, state, start_location, destination FROM entries WHERE row=?",
                          (r["row"],)).fetchone()
            if not e or not _in_frame(L, e):
                continue
            g = rl[rel["by"]].get(a.get(rel["by"]), a.get(rel["by"]))
            items.append({"row": e["row"], "year": e["year"], "label": g, "text": a.get("summary", ""),
                          "in_section": _in_section(L, e, {"where": a.get("where", "")}), "place": a.get("where", "")})
        if items:
            panels.append({"title": rel["title"], "counts": Counter(i["label"] for i in items).most_common(),
                           "items": sorted(items, key=lambda i: (-(i["year"] or 0), i["row"]))})
    return panels


STRETCH_GROUPS = [
    ("in_kept", "Camped inside, used {equipment}", "kept"),
    ("in_dep", "Camped inside, stored food another way", "broke"),
    ("out_rule", "Stayed outside because of the rule", "kept"),
    ("out_alt", "Stayed outside for another reason", "neutral"),
    ("in_none", "Camped inside, food storage not said", "other"),
    ("out_none", "Stayed outside, no reason given", "other"),
]


def stretch_situation(d):
    """The words the pass-style check needs, for a stretch lens."""
    L, S = d["lens"], d["lens"]["stretch"]
    return {"description": S.get("description") or d["decision"], "since": L.get("since") or "",
            "season": {"from": "01-01", "to": "12-31"}, "inside": S["inside"], "outside": S["outside"],
            "comply": f"kept their food in {S.get('equipment') or 'the required equipment'}",
            "depart": "stored their food another way", "risk": S.get("risk") or "bear activity"}


def select_stretch(R, pid, d):
    """v2 lens for a stretch of trail (L["stretch"]): nights at the stretch or the places just outside it, from the
    "where to camp" readings; inside nights take the food storage reading of the same entry. Groups by code:
    inside + the rule's equipment = kept; inside + another method = departed; outside because of a rule = kept side;
    outside for another reason = alternative. One night (entry) counts once."""
    L, S = d["lens"], d["lens"]["stretch"]
    if R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND kind='topic'", (pid,)).fetchone()[0]:
        return d
    B, T = C.base(), _topics()
    wv, wcb = _codebook(T, "where to camp")
    fv, fcb = _codebook(T, L["topic"])
    wl = {dm: {c["id"]: c["label"] for c in cats} for dm, cats in wcb["dimensions"].items()}
    fl = {dm: {c["id"]: c["label"] for c in cats} for dm, cats in fcb["dimensions"].items()}
    rule_ids = set(S.get("rule_drivers") or [k for k, v in wl["driver"].items() if "rule" in v])
    rin, rout = names_rx(S["inside"]), names_rx(S["outside"])
    rfar = names_rx([x for x in (S.get("before") or []) + (S.get("after") or []) if x not in S["outside"]])
    rrule = re.compile(S.get("rule_words") or r"canister|bear[\s-]*can\b|requir|regulat|\brules?\b|\blaws?\b|\bfines?\b|"
                       r"ranger|permit|forest service|allowed|prohibit", re.I)
    lodging = {k for k, v in wl["site"].items() if any(w in v for w in ("town", "lodging", "hostel"))}
    food = {r["row"]: json.loads(r["answer"]) for r in T.execute("SELECT row, answer FROM readings WHERE topic=?", (L["topic"],))}
    eq = S.get("equipment") or "the rule's equipment"
    d["options"] = [{"id": chr(ord("a") + i), "key": k, "label": lab.format(equipment=eq), "side": side,
                     "keeps_norm": side == "kept"} for i, (k, lab, side) in enumerate(STRETCH_GROUPS)]
    d["options_origin"] = "stretch lens (code)"
    gid = {o["key"]: o["id"] for o in d["options"]}
    rows, picked = [], []
    for r in T.execute("SELECT row, answer FROM readings WHERE topic='where to camp'"):
        a = json.loads(r["answer"])
        if a.get("kind") not in ("own", "others"):
            continue
        e = B.execute("SELECT row, year, entry_date, region, state, start_location, destination FROM entries WHERE row=?",
                      (r["row"],)).fetchone()
        if not e or not _in_frame(L, e):
            continue
        n = C.night_of(e["row"]) or {}
        place = " ".join(x or "" for x in (a.get("where"), n.get("slept_at"), e["destination"]))
        if rout and rout.search(place):
            where = "outside"                     # the ends first: "Blood Mountain Cabins" at Neels Gap is outside
        elif rfar and rfar.search(place):
            continue                              # further along: not next to the stretch
        elif rin and rin.search(place):
            where = "outside" if a.get("site") in lodging else "inside"   # no hostel or town inside the stretch
        else:
            continue
        f = food.get(e["row"]) or {}
        if where == "inside":
            m = f.get(L["dim"]) if f.get("kind") in ("own", "others") else None
            key = "in_none" if not m or m in ("not said", "other") else ("in_kept" if m in L["kept"] else "in_dep")
            reason = (f.get("reason") or a.get("reason") or "").strip()
        else:
            dr = a.get("driver")
            said = " ".join((a.get("reason") or "", a.get("evidence") or ""))
            if dr in rule_ids and not rrule.search(said):
                dr = "other"                      # "rules and legality" also covers costs: the rule must be named
            key = "out_rule" if dr in rule_ids else ("out_none" if dr in (None, "not said") else "out_alt")
            reason = (a.get("reason") or "").strip()
        det = {"lens": "where to camp", "codebook": wv, "where": a.get("where", ""), "evidence": a.get("evidence", ""),
               "site": wl["site"].get(a.get("site"), a.get("site")), "driver": wl["driver"].get(a.get("driver"), a.get("driver")),
               "in_section": where == "inside", "slept": a.get("slept", "")}
        if f.get("kind") in ("own", "others"):
            det.update({"food storage": fl[L["dim"]].get(f.get(L["dim"]), f.get(L["dim"])),
                        "food trouble": fl.get("trouble", {}).get(f.get("trouble"), f.get("trouble"))})
        summary = a.get("summary", "") + (f" Food: {det['food storage']}." if det.get("food storage") not in (None, "not said") else "")
        words = a.get("evidence", "")
        if where == "inside" and key != "in_none" and f.get("evidence"):
            words, det["lens"] = f["evidence"], L["topic"]      # the check reads the part about food storage
        opt = gid[key]
        rows.append((pid, f"topic:{pid}:{e['row']}", "topic", e["row"], e["year"], e["region"], e["state"], "record",
                     f"where to camp v{wv} + {L['topic']} v{fv}", "yes", opt, "yes", words, "", "", "",
                     "yes", opt, int(a["kind"] == "own"), int(bool(reason)), reason, C.CHAT_MODEL, C.now(), None, None,
                     summary.strip(), json.dumps(det, ensure_ascii=False)))
        picked.append((e, f))
    R.executemany("INSERT OR REPLACE INTO mentions (pid, aid, kind, row, year, region, state, place_source, found_by, about, "
                  "option, rule_applies, words, words_check, why, second, final_about, final_option, own_experience, "
                  "reason_stated, reason, model, time, rule_part, rule_part_words, summary, detail) VALUES "
                  f"({','.join('?' * 27)})", rows)
    d["panels"] = lens_panels(B, T, L, fcb, [(e, f) for e, f in picked if f.get("kind") == "own"],
                              only_rows={e["row"] for e, _ in picked})
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
    R.commit()
    log(R, pid, "stage 2", f"stretch lens on where to camp v{wv} and {L['topic']} v{fv}: {len(rows)} nights at or next to "
                           "the stretch; " + "; ".join(f"{o['label']} {sum(1 for r in rows if r[17] == o['id'] and r[18])}"
                                                      for o in d["options"]))
    return d


def topic_block(B, aid, width=900):
    """A lens account: what the topic reading found, and the entry around the hiker's words."""
    with closing(C.results()) as r:
        m = r.execute("SELECT row, detail, reason, words FROM mentions WHERE aid=?", (aid,)).fetchone()
    det = json.loads(m["detail"] or "{}")
    e = B.execute("SELECT e.year, e.entry_date, e.start_location, e.destination, e.state, t.text FROM entries e "
                  "JOIN entry_text t USING(row) WHERE row=?", (m["row"],)).fetchone()
    text = e["text"] or ""
    i = text.find((m["words"] or "")[:60]) if m["words"] else -1
    if i >= 0:
        passage = text[max(0, i - width):min(len(text), i + width)]
    else:                              # the quoted words were reworded: show the parts around the topic's words
        import topics as TP
        spec = TP.SPEC.get(det.get("lens"))
        passage = TP.trim(text, re.compile(spec["rx"], re.I), 2 * width) if spec else text[:2 * width]
    found = "; ".join(f"{k}: {v}" for k, v in det.items() if k not in ("lens", "codebook", "evidence", "in_section") and v)
    rec = f"What the {det.get('lens', 'topic')} reading found: {found}. Reason given: {m['reason'] or '-'}"
    where = " to ".join(x for x in (e["start_location"], e["destination"]) if x) or "not given"
    meta = f"Year: {e['year']}; place: {where}; state: {e['state'] or 'unknown'}"
    n = C.night_of(m["row"])
    if n and n["site_type"] != "unclear":
        meta += f"\nStored night record: {n['site_type']}{' at ' + n['slept_at'] if n['slept_at'] else ''}"
    return rec, meta, passage, text


def cmd_lens(args):
    """Submit a lens problem from a JSON file: {"title", "decision", "lens": {...}}. It runs in the queue."""
    with open(args.file, encoding="utf-8") as f:
        d = json.load(f)
    for k in ("title", "decision", "lens"):
        if k not in d:
            raise SystemExit(f"STOP: the file needs '{k}'.")
    L = d["lens"]
    for k in ("topic", "dim", "kept"):
        if k not in L:
            raise SystemExit(f"STOP: lens needs '{k}'.")
    d.setdefault("regions", [])
    d.setdefault("since", str(L.get("since") or ""))
    R = C.results()
    cur = R.execute("INSERT INTO problems (created, submitted_by, raw_text, definition, status, queued_at, source) VALUES "
                    "(?,?,?,?, 'queued', ?, 'lens')", (C.now(), args.by, d.get("raw_text", d["title"]),
                                                        json.dumps(d, ensure_ascii=False), C.now()))
    R.commit()
    print(f"Queued problem {cur.lastrowid}: {d['title']} (lens on the {L['topic']} readings).")


OPTIONS_SCHEMA = {"type": "object", "properties": {
    "options": {"type": "array", "minItems": 2, "maxItems": 4, "items": {"type": "object", "properties": {
        "label": {"type": "string"}, "keeps_norm": {"type": "boolean"}}, "required": ["label", "keeps_norm"]}},
    "changed": {"type": "boolean"}},
    "required": ["options", "changed"]}
OPTION_ROUNDS, OPTION_BATCH = 5, 40


def discover_options(R, pid, d):
    """Find, in the journals, the 2-4 choices hikers made when facing this decision (the manager gives none)."""
    if d.get("options"):
        return d
    cand = [r["aid"] for r in R.execute("SELECT aid FROM mentions WHERE pid=? ORDER BY kind='elsewhere', "
                                        "found_by='keywords+meaning' DESC, (region IS NULL OR region='Region unknown'), aid", (pid,))]
    rng = random.Random(pid)
    top, rest = cand[:2000], cand[2000:]
    rng.shuffle(top); rng.shuffle(rest)
    pool = top + rest
    B = C.base_local()
    opts, quiet, hist = [], 0, []
    for k in range(OPTION_ROUNDS):
        batch = pool[k * OPTION_BATCH:(k + 1) * OPTION_BATCH]
        if not batch:
            break
        recs = "\n".join(f"[{i + 1}] " + account_block(B, a)[0].replace("\n", " | ") for i, a in enumerate(batch))
        cur = "\n".join(f"- {o['label']}" for o in opts) or "(none yet)"
        prompt = f"""{definition_text(d)}

From hikers' own accounts, find the CHOICES hikers actually made when facing this decision. Some accounts below
are not about this decision: ignore those. Return the full list of 2 to 4 choices, in plain neutral words,
covering what hikers did (including ways of avoiding the decision, e.g. planning around it). Do not judge or
explain. The choices must not overlap: each hiker's account fits exactly ONE of them. When the decision is about
where to spend the night, a choice is WHERE THEY ENDED UP (e.g. shelter, stealth site, lodging); how they got
there (pushed on, stopped early, changed plans) is a reason, not a choice. keeps_norm = true when the choice keeps to the rule or Leave No Trace guidance.
Keep the current list's wording when it still fits; set changed = true only if this batch needed a new or
different choice.

CURRENT LIST
{cur}

ACCOUNTS
{recs}"""
        out = C.chat(prompt, OPTIONS_SCHEMA, num_predict=600, step=f"stage 2 options round {k + 1}")
        new = [{"label": o["label"].strip(), "keeps_norm": bool(o["keeps_norm"])} for o in out["options"]]
        changed = [C.norm(o["label"]) for o in new] != [C.norm(o["label"]) for o in opts]
        hist.append({"round": k + 1, "options": new, "changed": changed})
        opts = new
        quiet = 0 if changed else quiet + 1
        if quiet >= 2:
            break
    if len(opts) < 2:
        raise RuntimeError("could not find at least two choices in the journals")
    d = dict(d, options=[{"id": "abcd"[i], **o} for i, o in enumerate(opts)], options_origin="found in hikers' journals")
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
    R.execute("INSERT INTO log VALUES (?,?,?,?)", (pid, C.now(), "stage 2 options", json.dumps(hist, ensure_ascii=False)))
    R.commit()
    log(R, pid, "stage 2", "options found in the journals: " + "; ".join(o["label"] for o in d["options"]))
    return d


def account_block(B, aid, width=700):
    """The account as the model sees it: the labeled record plus the entry text around the quote."""
    if aid.startswith("pass:"):
        return pass_block(B, aid, width)
    if aid.startswith("else:"):
        return else_block(B, aid, width)
    if aid.startswith("raw:"):
        return raw_block(B, aid)
    if aid.startswith("topic:"):
        return topic_block(B, aid)
    if aid.startswith("v2:"):
        a = B.execute("SELECT * FROM behaviors WHERE bid=?", (aid,)).fetchone()
        rec = (f"What happened: {a['description']}\nWho: {a['actor']}\n"
               f"Reason given ({a['reason_basis'] or 'none'}): {a['reason'] or '-'}\nHiker's words: \"{a['evidence']}\"")
    else:
        a = B.execute("SELECT * FROM moments WHERE mid=?", (aid,)).fetchone()
        rec = (f"What happened: {a['description']}\nOptions they had: {a['options']}\nWhat they chose: {a['choice']}\n"
               f"Who: {a['actor']}\nReason given ({a['reason_basis'] or 'none'}): {a['reason'] or '-'}\n"
               f"Hiker's words: \"{a['evidence']}\"")
    e = B.execute("SELECT e.year, e.state, e.region, e.place_source, e.start_location, e.destination, t.text "
                  "FROM entries e JOIN entry_text t USING(row) WHERE row=?", (a["row"],)).fetchone()
    where = " to ".join(x for x in (e["start_location"], e["destination"]) if x) or "not given"
    meta = f"Year: {e['year']}; place: {where}; state: {e['state'] or 'unknown'}"
    n = C.night_of(a["row"])
    if n and n["site_type"] not in ("unclear",):
        meta += (f"\nStored night record for this entry (the night it ends with): {n['site_type']}"
                 f"{' at ' + n['slept_at'] if n['slept_at'] else ''}")
    return rec, meta, C.context_around(e["text"], a["evidence"], width), e["text"]


def judge_schema(d):
    return {"type": "object", "properties": {
        "about": {"type": "string", "enum": ["yes", "no", "unsure"]},
        "option": {"type": "string", "enum": [o["id"] for o in d["options"]] + ["none of these", "unclear"]},
        "rule_applies": {"type": "string", "enum": ["yes", "no", "unknown"]},
        "rule_part": {"type": "string", "enum": ["yes", "no"]},
        "reason": {"type": "string"}, "summary": {"type": "string"},
        "words": {"type": "string"}, "why": {"type": "string"}},
        "required": ["about", "option", "rule_applies", "rule_part", "reason", "summary", "words", "why"]}


def judge_prompt(d, rec, meta, ctx, second=False):
    extra = ("\nThis is a second look: an earlier answer was unsure. Read the whole passage carefully."
             if second else "")
    return f"""{definition_text(d)}

Judge one hiker account (the labeled record and the journal passage it comes from).{extra}
1. about: is this account about a hiker (the writer, their group, or someone they saw) facing THIS decision?
   "yes" only if the decision itself shows in the passage; being at the right place, or doing something that
   only looks like one of the options for another reason, is not enough. "no" for anything in OUT OF SCOPE or a
   different decision that only shares words. "unsure" only if the text really cannot tell.
2. option: which option did they take (its id), "none of these" if they did something else, "unclear" if the text
   does not say. Judge what they actually did, and choose an option only when the passage shows it: never infer it
   from what they did NOT do (not sleeping inside a shelter is not stealth camping: tenting at a shelter's tent
   sites or a named campsite is staying at a designated site; stopping "short of the shelter" without saying where
   is "unclear"). A stored night record, when given, is a fact about the night the entry ends with.
3. rule_applies: does a rule for this decision apply where and when this happened, as far as the passage, place
   and year show ("unknown" when they do not tell)?
4. rule_part: did the rule (its requirement, the restricted area, or the risk it is about) play a part in what
   they did, as the passage shows? "yes" only if the passage connects the choice to it (e.g. "pushed on to Neels
   Gap because we had no canister"); "no" if nothing shows it did (e.g. "stopped at the hostel for a shower").
   If they broke the rule, "yes" means the passage shows they knew about it.
5. reason: the hiker's own reason for THIS choice, in plain words (at most 20 words); "" if the passage gives
   none. {REASON_GUIDE} Only what the hiker says, never a guess; a reason for something else they did does not count.
6. summary: 1 or 2 plain sentences for a trail manager: what the hiker did about this decision and why, only
   from the passage. Say "the hiker" (or "the hiker's group", or who they saw). No quotation marks.
7. words: one EXACT phrase or sentence from the passage (at most 40 words) that best shows the choice and reason.
8. why: at most 15 words.

RECORD
{rec}
{meta}

<passage>
{ctx}
</passage>"""


def judge_all(R, pid, d):
    todo = [r["aid"] for r in R.execute("SELECT aid FROM mentions WHERE pid=? AND about IS NULL "
                                        "ORDER BY kind='elsewhere', year DESC, (region IS NULL OR region='Region unknown'), aid", (pid,))]   # in-region first; newest first; known place first
    if not todo:
        return
    log(R, pid, "stage 2", f"judging {len(todo)} accounts")
    schema = judge_schema(d)

    def one(aid):
        B = C.base_local()
        rec, meta, ctx, text = account_block(B, aid)
        try:
            a = C.chat(judge_prompt(d, rec, meta, ctx), schema, num_predict=300, step="stage 2 judge", aid=aid)
        except RuntimeError as ex:
            return aid, None, str(ex)
        s = None
        if a["about"] == "unsure" or (a["about"] == "yes" and a["option"] == "unclear"):
            rec2, meta2, ctx2, _ = account_block(B, aid, width=2500)
            try:
                s = C.chat(judge_prompt(d, rec2, meta2, ctx2, second=True), schema, num_predict=300,
                           step="stage 2 second judgment", aid=aid)
                s["words_check"] = C.words_check(s["words"], text)
            except RuntimeError:
                s = None
        a["words_check"] = C.words_check(a["words"], text)
        return aid, (a, s), None

    bar = tqdm(total=len(todo), desc=f"Stage 2, problem {pid}", unit="account", dynamic_ncols=True)
    errors = 0
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 60):
            manager_pause()
            done_batch = list(pool.map(one, todo[k:k + 60]))   # all model calls first: the write below takes ms,
            for aid, res, err in done_batch:                     # so the web server is never kept waiting
                bar.update(1)
                if res is None:
                    errors += 1
                    continue
                a, s = res
                f = s or a
                final_about = f["about"] if f["about"] != "unsure" else "unsure"
                reason = (f.get("reason") or "").strip()      # the reason for THIS decision, judged here
                R.execute("UPDATE mentions SET about=?, option=?, rule_applies=?, rule_part=?, words=?, words_check=?, "
                          "why=?, second=?, final_about=?, final_option=?, model=?, time=?, summary=?, reason=?, "
                          "reason_stated=? WHERE pid=? AND aid=?",
                          (a["about"], a["option"], f["rule_applies"], f.get("rule_part"), f["words"], f["words_check"],
                           f["why"], json.dumps(s) if s else None, final_about,
                           f["option"] if final_about == "yes" else None, C.CHAT_MODEL, C.now(),
                           (f.get("summary") or "").strip() or None, reason or None, int(bool(reason)), pid, aid))
            R.commit()
            setp(R, pid, progress=f"stage 2: {bar.n} of {len(todo)} judged")
    bar.close()
    if errors:
        log(R, pid, "stage 2", f"{errors} judgments failed (left for the next run)")


def stage2_summary(R, pid):
    c = Counter((r["final_about"], r["final_option"]) for r in
                R.execute("SELECT final_about, final_option FROM mentions WHERE pid=? AND about IS NOT NULL", (pid,)))
    n = sum(c.values())
    yes = sum(v for (a, _), v in c.items() if a == "yes")
    log(R, pid, "stage 2", f"{n} judged: {yes} about the problem ({100 * yes / max(n, 1):.0f}%), "
                           f"rejected {sum(v for (a, _), v in c.items() if a == 'no')}, "
                           f"still unsure {sum(v for (a, _), v in c.items() if a == 'unsure')}; options "
                           + ", ".join(f"{o}: {v}" for (a, o), v in sorted(c.items(), key=str) if a == "yes"))


# ── One entry, one choice (general mode) ──
ENTRY_SCHEMA_KEYS = ("option", "reason", "summary")


def one_per_entry(R, pid, d):
    """Several accounts of the writer (or of the same person they saw) in one entry are one decision: keep one.
    Same choice: keep the one with a stated reason and the fullest summary. Different choices for the writer: read
    the whole entry once more and keep its final choice. The others are marked final_about='dup' (never counted)."""
    if is_pass_mode(d):
        return
    ms = [dict(r) for r in R.execute("SELECT aid, row, own_experience, final_option, reason_stated, summary, reason "
                                     "FROM mentions WHERE pid=? AND final_about='yes'", (pid,))]
    groups = defaultdict(list)
    for m in ms:
        groups[(m["row"], m["own_experience"])].append(m)
    best = lambda L: sorted(L, key=lambda m: (-(m["reason_stated"] or 0), -len(m["summary"] or ""), m["aid"]))
    dups, rejudge = [], []
    for (row, own), L in groups.items():
        if len(L) < 2:
            continue
        if not own:                                       # people the writer saw: one per choice per entry
            by = defaultdict(list)
            for m in L:
                by[m["final_option"]].append(m)
            for v in by.values():
                dups += [m["aid"] for m in best(v)[1:]]
        elif len({m["final_option"] for m in L}) == 1:
            dups += [m["aid"] for m in best(L)[1:]]
        else:
            rejudge.append((row, L))
    if dups:
        R.executemany("UPDATE mentions SET final_about='dup' WHERE pid=? AND aid=?", [(pid, a) for a in dups])
        R.commit()
    if rejudge:
        log(R, pid, "stage 2", f"reading {len(rejudge)} entries again whose accounts gave the writer different choices")
        ids = [o["id"] for o in d["options"]]
        schema = {"type": "object", "properties": {
            "option": {"type": "string", "enum": ids + ["none of these", "unclear"]},
            "reason": {"type": "string"}, "summary": {"type": "string"}}, "required": list(ENTRY_SCHEMA_KEYS)}

        def one(item):
            row, L = item
            e = C.base_local().execute("SELECT t.text FROM entry_text t WHERE row=?", (row,)).fetchone()
            listing = "\n".join(f"- ({m['final_option']}) {m['summary'] or m['reason'] or ''}" for m in L)
            prompt = f"""{definition_text(d)}

This journal entry was read as several accounts of the writer, with different choices:
{listing}
Read the whole entry. Which option did the writer (or their own group) finally take about this decision?
- option: its id; "none of these" or "unclear" if the entry does not show one.
- reason: their own reason for that choice in plain words (at most 20 words), "" if none is given. {REASON_GUIDE}
- summary: 1 or 2 plain sentences for a trail manager: what the hiker did about this decision and why.

<entry>
{(e["text"] if e else "")[:9000]}
</entry>"""
            try:
                return row, L, C.chat(prompt, schema, num_predict=400, step="stage 2 one entry one choice", aid=f"row:{row}")
            except RuntimeError:
                return row, L, None

        with ThreadPoolExecutor(C.WORKERS) as pool:
            done = list(pool.map(one, rejudge))
        for row, L, out in done:
            keep = best(L)[0]
            if out:
                match = [m for m in L if m["final_option"] == out["option"]]
                keep = best(match)[0] if match else keep
                reason = (out["reason"] or "").strip()
                if out["option"] in ("none of these", "unclear") or not match:
                    R.execute("UPDATE mentions SET final_option=? WHERE pid=? AND aid=?", (out["option"], pid, keep["aid"]))
                R.execute("UPDATE mentions SET summary=?, reason=?, reason_stated=? WHERE pid=? AND aid=?",
                          (out["summary"].strip() or keep["summary"], reason or None, int(bool(reason)), pid, keep["aid"]))
            R.executemany("UPDATE mentions SET final_about='dup' WHERE pid=? AND aid=?",
                          [(pid, m["aid"]) for m in L if m["aid"] != keep["aid"]])
        R.commit()
    n = len(dups) + sum(len(L) - 1 for _, L in rejudge)
    if n:
        log(R, pid, "stage 2", f"one entry, one choice: {n} repeated accounts merged")


# ═════════════════════════ Pass-through mode (a stretch of trail and a season) ═════════════════════════
# For a problem tied to one stretch and a season (Blood Mountain: Jarrard Gap to Neels Gap, March 1 to June 1,
# since 2012), the unit is a hiker passing the stretch, found from the route (each entry's start and destination),
# not accounts found by search words. Fixed groups, so comparisons make sense:
def risk_of(S):
    return (S.get("risk") or "the danger the rule is about").strip()


def pass_options(S):
    """The six groups, worded from the situation (comply / depart / topic)."""
    return [
        {"id": "in_ok", "label": f"camped in the section and {S['comply']}", "keeps_norm": True, "side": "kept"},
        {"id": "out_rule", "label": "stayed outside the section because of the rule", "keeps_norm": True, "side": "kept"},
        {"id": "out_risk", "label": f"stayed outside the section because of {risk_of(S)}", "keeps_norm": True,
         "side": "kept"},
        {"id": "in_dep", "label": f"camped in the section and {S['depart']}", "keeps_norm": False, "side": "broke"},
        {"id": "in_none", "label": f"camped in the section; {S['topic']} not mentioned", "keeps_norm": None, "side": "other"},
        {"id": "out_alt", "label": "stayed outside the section for other reasons", "keeps_norm": True, "side": "neutral"},
        {"id": "out_none", "label": "stayed outside the section; no reason given", "keeps_norm": True, "side": "neutral"},
    ]


SITUATION_KEYS = ("description", "inside", "season", "since", "comply", "depart", "topic")


def option_side(o):
    """kept | broke | neutral (the alternative: the rule played no part) | other. Pass-through groups carry their
    side; found options: keeping the rule with no sign it mattered is the alternative."""
    if not o:
        return "other"
    if o.get("side"):
        return o["side"]
    if o.get("keeps_norm") and o.get("rule_part") == "no":
        return "neutral"
    return "kept" if o.get("keeps_norm") else "broke"


PASS_TEXT_LIMIT, PASS_ENTRY_LIMIT, PASS_GAP_DAYS = 12000, 4000, 10
PASS_KEYS = (r"bear|canister|cannister|\bcans?\b|food|hang|hung|\bbag\b|cable|camp|tent|shelter|hostel|cabin|bunk|"
             r"stay|night|rule|require|ranger|fine|permit|zone")
DATE_FORMATS = ("%A, %B %d, %Y", "%B %d, %Y", "%A, %b %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y", "%d %B %Y")


def is_pass_mode(d):
    return bool((d.get("situation") or {}).get("inside"))


def parse_date(s):
    from datetime import datetime
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    return None


def in_season(dt, S):
    a, b = (tuple(int(x) for x in S["season"][k].split("-")) for k in ("from", "to"))
    md = (dt.month, dt.day)
    return a <= md <= b if a <= b else (md >= a or md <= b)     # a season may run over New Year


def names_rx(names):
    """Place names -> one regex, forgiving apostrophes, hyphens and spacing ("Neel's Gap", "Neels gap")."""
    pats = []
    for n in names or []:
        t = re.escape(n.lower()).replace("'", "'?").replace(r"\ ", r"[\s\-]*").replace(r"\-", r"[\s\-]*")
        pats.append(t)
    return re.compile("|".join(pats), re.I) if pats else None


def season_words(S):
    M = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
         "November", "December"]
    w = lambda md: f"{M[int(md.split('-')[0]) - 1]} {int(md.split('-')[1])}"
    a, b = S["season"]["from"], S["season"]["to"]
    return "all year" if (a, b) == ("01-01", "12-31") else f"{w(a)} to {w(b)}"


def situation_text(S):
    return (f"THE SECTION: {S['description']}\n"
            f"Places inside it: {', '.join(S['inside'])}\n"
            f"Nearby, outside it: {', '.join(S.get('outside') or []) or 'not given'}\n"
            f"Places with similar names elsewhere (NOT this section): {', '.join(S.get('elsewhere') or []) or 'none'}\n"
            f"The rule applies: {season_words(S)} each year, from {S['since']} on.\n"
            f"Keeping the rule inside the section: {S['comply']}. Departing from it: {S['depart']}.\n"
            f"The risk the rule is about: {risk_of(S)}.")


def select_passes(R, pid, d):
    """Every hiker whose route reaches the section in season, from the first rule year: one account per pass."""
    if R.execute("SELECT COUNT(*) FROM mentions WHERE pid=?", (pid,)).fetchone()[0]:
        return
    S = d["situation"]
    rin, rout, rel = names_rx(S["inside"]), names_rx(S.get("outside")), names_rx(S.get("elsewhere"))
    B = C.base()
    since = int(S["since"])
    by_j, n_nodate, n_else = defaultdict(list), 0, 0
    for e in B.execute("SELECT row, journal_key, year, entry_date, start_location, destination, region, state "
                       "FROM entries WHERE year >= ?", (since,)):
        dt = parse_date(e["entry_date"])
        route = f"{e['start_location'] or ''} || {e['destination'] or ''}"
        hit = (rin and rin.search(route)) or (rout and rout.search(route))
        if dt is None:
            n_nodate += bool(hit)
            continue
        if not in_season(dt, S):
            continue
        rec = dict(e) | {"dt": dt, "hit": bool(hit)}
        if hit and rel and rel.search(route):           # "Woods Hole Hostel" (VA) is not "Woods Hole Shelter" (GA)
            rec["hit"] = False
            n_else += 1
        by_j[e["journal_key"]].append(rec)
    rows = []
    for jk, es in by_j.items():
        es.sort(key=lambda x: (x["dt"], x["row"]))
        idx = [i for i, x in enumerate(es) if x["hit"]]
        if not idx:
            continue
        runs, cur = [], [idx[0]]                         # one pass per run of matched days (a later return is another)
        for i in idx[1:]:
            if (es[i]["dt"] - es[cur[-1]]["dt"]).days > PASS_GAP_DAYS:
                runs.append(cur); cur = [i]
            else:
                cur.append(i)
        runs.append(cur)
        for run in runs:
            lo, hi = max(0, run[0] - 2), min(len(es), run[-1] + 3)
            route = [[x["row"], x["dt"].strftime("%Y-%m-%d"), x["start_location"] or "", x["destination"] or ""]
                     for x in es[lo:hi]]
            hits = [es[i]["row"] for i in run]
            first = es[run[0]]
            aid = f"pass:{pid}:{jk}:{first['row']}"
            region = (regions_of(d) or [first["region"]])[0]
            rows.append((pid, aid, "pass", first["row"], first["year"], region, (S.get("states") or [first["state"]])[0],
                         "route", "route", 1, 0, None, json.dumps({"rows": hits, "route": route})))
    R.executemany("INSERT INTO mentions (pid, aid, kind, row, year, region, state, place_source, found_by, "
                  "own_experience, reason_stated, reason, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    R.commit()
    log(R, pid, "stage 2", f"selected {len(rows)} hiker passes from {len(by_j)} journals in season since {since}"
                           f" (left out: {n_else} days at same-name places elsewhere, {n_nodate} matching days with no "
                           f"readable date)")


def trim_text(text, rx, limit):
    """Long entries: keep the parts around place names and storage words, so the model reads what matters."""
    t = text or ""
    if len(t) <= limit:
        return t
    hits = sorted({m.start() for m in rx.finditer(t)})
    spans = []
    for h_ in hits:
        a, b = max(0, h_ - 350), min(len(t), h_ + 350)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    out, n = [], 0
    for a, b in spans:
        if n + (b - a) > limit:
            break
        out.append(t[a:b]); n += b - a
    return " [...] ".join(out) if out else t[:limit]


def pass_material(B, d, detail):
    """The route (all days around the pass) and the matched days' text, trimmed to fit."""
    S = d["situation"]
    rx = re.compile("|".join(x for x in (names_rx(S["inside"]).pattern,
                                         names_rx(S.get("outside")).pattern if S.get("outside") else None,
                                         PASS_KEYS) if x), re.I)
    route = "\n".join(f"- {dt}: {a or '?'} -> {b or '?'}" for _, dt, a, b in detail["route"])
    texts, full = [], []
    per = max(1500, min(PASS_ENTRY_LIMIT, PASS_TEXT_LIMIT // max(1, len(detail["rows"]))))
    for k, row in enumerate(detail["rows"], 1):
        e = B.execute("SELECT e.entry_date, e.start_location, e.destination, t.text FROM entries e JOIN entry_text t "
                      "USING(row) WHERE row=?", (row,)).fetchone()
        if not e:
            continue
        full.append(e["text"] or "")
        texts.append(f"[Entry {k}] {e['entry_date']}: {e['start_location'] or '?'} -> {e['destination'] or '?'}\n"
                     f"{trim_text(e['text'], rx, per)}")
    return route, "\n\n".join(texts), "\n".join(full)


def _side(S, place):
    """Which side of the section a place name is on: 'away' (similar name elsewhere), 'in', 'before', 'after'
    (the situation's optional ordered sides), or None (unknown). The sides are checked before the inside names, so
    "Neels Gap (Blood Mountain Cabins)" is a place past the section, not inside it."""
    if not place:
        return None
    for key, side in (("elsewhere", "away"), ("before", "before"), ("after", "after"), ("inside", "in")):
        rx = names_rx(S.get(key))
        if rx and rx.search(place):
            return side
    return None


def route_crossing(S, route):
    """From the route alone: (text, firm) for the day that shows this hike came through the section, or (None, False).
    firm = a walk from one side to the other (unknown places in between allowed): the reading must then say they
    passed. A day at a place inside the section is only a hint. Needs the situation's before/after lists."""
    away = any(_side(S, p) == "away" for _, _, a, b in route for p in (a, b))   # a similar name elsewhere on
    last = None                                     # this route: inside names are not trusted alone
    for _, dt, a, b in route:
        for place in (a, b):
            sd = _side(S, place)
            if sd == "away":
                last = None
            elif sd == "in" and not away:
                return f"{dt}: {a or '?'} -> {b or '?'} (a place inside the section)", False
            elif sd in ("before", "after"):
                if last and last[0] != sd:
                    return (f"{dt}: {a or '?'} -> {b or '?'} (they were on one side of the section on {last[1]} and on "
                            f"the other side by this day, so they walked through it or got around it)"), True
                last = (sd, dt)
    return None, False


REASON_GUIDE = ("A reason can be a plan or a circumstance they state (sites full, others pushing on, wanting a "
                "shower, resupply or a bed, a mail drop, weather, being tired, timing, meeting someone). A bare "
                "statement of what they did (\"stayed at the hostel tonight\") is NOT a reason.")


def _norm_place(p):
    p = re.sub(r"\(.*?\)", "", p or "").strip().lower()
    p = re.sub(r"[^a-z0-9' ]+", " ", p)
    return re.sub(r"\s+", " ", p).strip()


def ensure_sides(R, pid, d, min_votes=3, share=0.8):
    """Pass-through problems: the places on each side of the section, for the route check. Taken from the situation
    when given ("before"/"after"); otherwise learned from the selected hikers' own routes: places hikers were at on
    days before their day inside the section are 'before', places after it 'after' (most hikers go one way). A place
    counts only when at least `min_votes` routes have it and `share` of them agree. Saved in the definition."""
    S = d["situation"]
    if S.get("before") and S.get("after"):
        return d
    rin, rel = names_rx(S["inside"]), names_rx(S.get("elsewhere"))
    votes = defaultdict(lambda: [0, 0])
    for (dj,) in R.execute("SELECT detail FROM mentions WHERE pid=? AND kind='pass'", (pid,)):
        route = json.loads(dj).get("route") or []
        if rel and any(rel.search(x or "") for _, _, a, b in route for x in (a, b)):
            continue                                # a similar name elsewhere: not a route through this section
        idx = [i for i, (_, _, a, b) in enumerate(route) if rin.search(a or "") or rin.search(b or "")]
        if not idx:
            continue
        seen = (set(), set())
        for i, (_, _, a, b) in enumerate(route):
            for half, place in ((0, a), (0.5, b)):
                n = _norm_place(place)
                if len(n) < 4 or rin.search(place or ""):
                    continue
                if i + half < idx[0]:
                    seen[0].add(n)
                elif i + half > idx[-1] + 0.5:
                    seen[1].add(n)
        for k in (0, 1):
            for n in seen[k]:
                votes[n][k] += 1
    side = lambda k: sorted((n for n, v in votes.items() if sum(v) >= min_votes and v[k] / sum(v) >= share),
                            key=lambda n: -sum(votes[n]))
    S = dict(S, before=S.get("before") or side(0), after=S.get("after") or side(1),
             sides_origin="learned from hikers' routes")
    d = dict(d, situation=S)
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
    R.commit()
    log(R, pid, "stage 2", f"route check: {len(S['before'])} places before the section and {len(S['after'])} after it, "
                           f"learned from hikers' routes (e.g. {', '.join(S['before'][:3])} / {', '.join(S['after'][:3])})")
    return d


def pass_schema():
    return {"type": "object", "properties": {
        "passed": {"type": "string", "enum": ["yes", "no", "unclear"]},
        "night": {"type": "string", "enum": ["inside", "outside", "unclear"]},
        "place": {"type": "string"},
        "followed": {"type": "string", "enum": ["yes", "no", "not mentioned"]},
        "how": {"type": "string"},
        "equipped": {"type": "string", "enum": ["yes", "no", "not said"]},
        "reason": {"type": "string"},
        "rule_reason": {"type": "string", "enum": ["yes", "no"]},
        "risk_reason": {"type": "string", "enum": ["yes", "no"]},
        "summary": {"type": "string"},
        "evidence": {"type": "string"},
        "problem": {"type": "string"},
        "others": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "did": {"type": "string", "enum": ["kept", "departed", "outside", "unclear"]},
            "summary": {"type": "string"}}, "required": ["did", "summary"]}}},
        "required": ["passed", "night", "place", "followed", "how", "equipped", "reason", "rule_reason", "risk_reason",
                     "summary", "evidence", "problem", "others"]}


def pass_prompt(d, route, texts, fact=None):
    S = d["situation"]
    fact, firm = fact if isinstance(fact, tuple) else (fact, bool(fact))
    fact_line = ((f"\nROUTE CHECK (from the route): {fact}. So this hike DID bring them to the section: passed is "
                  f"\"yes\"; decide only where they slept and why.\n") if firm else
                 (f"\nROUTE HINT: {fact}. Check the entries: unless that place is a similar name elsewhere, they came to "
                  f"the section.\n") if fact else "")
    return f"""PROBLEM: {d['title']}
DECISION HIKERS FACE: {d['decision']}
{situation_text(S)}
OUT OF SCOPE: {'; '.join(d.get('out_of_scope') or []) or 'nothing named'}

Below is one hiker's route around this section (each day: start -> end, where they slept) and their journal
entries for the days that reach it. Answer about THIS hiker (the writer and their own group).
1. passed: did this hike bring them to the section? "yes" if they walked through it (a day from a place before it
   to a place past it counts, even without stopping inside), slept in it, slack-packed it, skipped it by car or
   shuttle, or stopped just before it because of it. "no" only if they never came to it on this hike: they started
   at or past the far end and walked away from it, the entries are about a place with a similar name elsewhere, or
   they left the trail before reaching the area.
2. night: "inside" if they spent a night inside the section; "outside" if they did not (slept before it, at or
   past the far end, in town or a hostel or cabin, went through in one day, or skipped it by car); "unclear" if
   the entries can't tell.
3. place: where they slept inside the section, or where they slept instead (a few words).
4. followed (inside only, else "not mentioned"): "yes" if that night they {S['comply']}; "no" if they
   {S['depart']}; "not mentioned" if the entries say nothing about {S['topic']}.
5. how: a few words on what they did about {S['topic']}, or "".
6. equipped: {"did they carry " + S['equipment'] + " on this hike" if S.get('equipment') else "do they have what the rule needs"}: "yes", "no", "not said".
7. reason: the hiker's OWN reason for where they spent the night (and, inside, for what they did about
   {S['topic']}), in plain words, at most 20 words. Read ALL the entries, including the days before.
   {REASON_GUIDE} Then "". Only what the hiker says; do not guess.
8. rule_reason: "yes" if the rule, or not having what it needs, is part of that reason (for departing: "yes" if
   the entries show they knew about the rule); otherwise "no".
   risk_reason: "yes" if the risk the rule is about is part of that reason ({risk_of(S)}: e.g. bears seen or
   reported, a warning, a shelter or area closed for it); otherwise "no".
9. summary: 1 or 2 plain sentences for a trail manager: what the hiker did around this section and why, only
   from the entries. Say "the hiker". No quotation marks.
10. evidence: one EXACT sentence copied from the entries that best shows what they did or why.
11. others: up to 3 OTHER hikers or groups the writer describes in the section (not their own group): what they
   did ("kept" the rule inside, "departed" inside, "outside", "unclear") and one plain sentence. [] if none.
12. problem: any trouble the hiker or their group had with {S['topic']} on these days, INSIDE OR OUTSIDE the
   section, wherever they camped (e.g. no trees or limbs to hang food, no bear cables or cables full, equipment
   that did not fit or work, an animal got food, a rule they found hard to follow). One plain sentence that says
   where, at most 25 words; "" if they mention no trouble.

ROUTE
{route}
{fact_line}
<entries>
{texts}
</entries>"""


def pass_option(a):
    if a["passed"] != "yes":
        return None
    if a["night"] == "inside":
        return {"yes": "in_ok", "no": "in_dep"}.get(a["followed"], "in_none")
    if a["night"] == "outside":
        if a["rule_reason"] == "yes" and a["reason"].strip():
            return "out_rule"
        if a.get("risk_reason") == "yes" and a["reason"].strip():
            return "out_risk"
        return "out_alt" if a["reason"].strip() else "out_none"
    return "unclear"


def read_passes(R, pid, d):
    todo = [dict(r) for r in R.execute("SELECT aid, detail FROM mentions WHERE pid=? AND kind='pass' AND about IS NULL "
                                       "ORDER BY year DESC, aid", (pid,))]
    if not todo:
        return
    log(R, pid, "stage 2", f"reading {len(todo)} hiker passes")
    schema = pass_schema()
    obs_map = {"kept": "in_ok", "departed": "in_dep", "outside": "out_none", "unclear": "unclear"}

    def one(m):
        detail = json.loads(m["detail"])
        route, texts, full = pass_material(C.base_local(), d, detail)
        fact, firm = route_crossing(d["situation"], detail["route"])
        try:
            a = C.chat(pass_prompt(d, route, texts, (fact, firm)), schema, num_predict=700, step="stage 2 read pass", aid=m["aid"])
        except RuntimeError as ex:
            return m, None, str(ex), detail
        if firm and a["passed"] != "yes":
            a["passed"] = "yes"                     # the route shows it; the model may not override it
        detail["route_check"] = fact or ""
        a["evidence_check"] = C.words_check(a["evidence"], full)
        return m, a, full, detail

    bar = tqdm(total=len(todo), desc=f"Stage 2, problem {pid}", unit="pass", dynamic_ncols=True)
    errors = 0
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 60):
            manager_pause()
            done = list(pool.map(one, todo[k:k + 60]))
            for m, a, full, detail in done:
                bar.update(1)
                if a is None:
                    errors += 1
                    continue
                opt = pass_option(a)
                about = "yes" if opt else ("no" if a["passed"] == "no" else "unsure")
                reason = a["reason"].strip()
                stated = int(bool(reason) and opt in ("in_ok", "in_dep", "out_rule", "out_risk", "out_alt"))
                detail.update({k_: a.get(k_, "") for k_ in ("night", "place", "followed", "how", "equipped", "risk_reason",
                                                           "problem")})
                R.execute("UPDATE mentions SET about=?, option=?, rule_applies='yes', rule_part=?, words=?, words_check=?, "
                          "why=?, final_about=?, final_option=?, reason=?, reason_stated=?, summary=?, detail=?, model=?, "
                          "time=? WHERE pid=? AND aid=?",
                          (about, opt, a["rule_reason"], a["evidence"], a["evidence_check"], a["place"], about,
                           opt if about == "yes" else None, reason or None, stated, a["summary"].strip(),
                           json.dumps(detail), C.CHAT_MODEL, C.now(), pid, m["aid"]))
                if about == "yes":
                    R.execute("DELETE FROM mentions WHERE pid=? AND aid LIKE ?", (pid, m["aid"] + ":o%"))
                    for j, o in enumerate(a["others"][:3], 1):     # people the writer saw: listed, never counted
                        R.execute("INSERT OR REPLACE INTO mentions (pid, aid, kind, row, year, region, state, place_source, "
                                  "found_by, about, option, rule_applies, final_about, final_option, own_experience, "
                                  "reason_stated, summary, model, time) SELECT pid, ?, 'pass observed', row, year, region, "
                                  "state, place_source, found_by, 'yes', ?, 'yes', 'yes', ?, 0, 0, ?, model, time FROM "
                                  "mentions WHERE pid=? AND aid=?",
                                  (f"{m['aid']}:o{j}", obs_map[o["did"]], obs_map[o["did"]], o["summary"].strip(), pid,
                                   m["aid"]))
            R.commit()
            setp(R, pid, progress=f"stage 2: {bar.n} of {len(todo)} hiker passes read")
    bar.close()
    if errors:
        log(R, pid, "stage 2", f"{errors} passes failed (left for the next run)")


def pass_block(B, aid, width=700):
    """A pass as the model sees it in stage 3: the summary and reason, the route, and the text around the evidence."""
    with closing(C.results()) as r:
        m = r.execute("SELECT summary, reason, words, detail FROM mentions WHERE aid=?", (aid,)).fetchone()
    detail = json.loads(m["detail"] or "{}")
    rec = (f"What happened: {m['summary'] or '-'}\nWhere they slept: {detail.get('place') or '-'}\n"
           f"Reason given: {m['reason'] or '-'}\nHiker's words: \"{m['words'] or ''}\"")
    route = "; ".join(f"{dt}: {a or '?'} -> {b or '?'}" for _, dt, a, b in detail.get("route", []))
    full = "\n".join((B.execute("SELECT text FROM entry_text WHERE row=?", (row,)).fetchone() or [""])[0] or ""
                     for row in detail.get("rows", []))
    return rec, f"Route: {route}", C.context_around(full, m["words"], width), full


def cmd_reread(args):
    """Pass-through problems: read some passes again (after a prompt fix) and redo stage 3, through the queue.
    Groups: 'no' (judged not to have come to the section), 'unclear', or option ids such as out_alt. The situation
    file, when given, replaces the problem's situation first (its groups are re-worded from it)."""
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    d = json.loads(p["definition"])
    if not is_pass_mode(d):
        raise SystemExit("STOP: reread is for pass-through problems.")
    if args.file:
        d["situation"] = json.load(open(args.file, encoding="utf-8"))
    d["options"] = pass_options(d["situation"])
    groups = [g.strip() for g in args.groups.split(",") if g.strip()]
    aids = [r[0] for r in R.execute(
        f"SELECT aid FROM mentions WHERE pid=? AND kind='pass' AND (final_about IN ({','.join('?' * len(groups))}) OR "
        f"final_option IN ({','.join('?' * len(groups))}))", (args.pid, *groups, *groups))]
    for aid in aids:
        R.execute("DELETE FROM mentions WHERE pid=? AND aid LIKE ?", (args.pid, aid + ":o%"))
        R.execute("UPDATE mentions SET about=NULL, final_about=NULL, final_option=NULL, summary=NULL, reason=NULL, "
                  "reason_stated=0 WHERE pid=? AND aid=?", (args.pid, aid))
    for t in ("rounds", "explanations", "assignments", "assigned", "audits"):   # stage 3 is redone from all accounts
        R.execute(f"DELETE FROM {t} WHERE pid=?", (args.pid,))
    R.execute("UPDATE problems SET definition=?, status='queued', queued_at=?, finished=NULL, stage=NULL, progress=NULL, "
              "error=NULL WHERE pid=?", (json.dumps(d, ensure_ascii=False), C.now(), args.pid))
    R.commit()
    log(R, args.pid, "reread", f"{len(aids)} passes ({', '.join(groups)}) to read again; stage 3 redone; queued")
    print(f"Problem {args.pid}: {len(aids)} passes will be read again, then its explanations redone. It is queued: "
          f"the queue runs it after the problem it is working on.")


def cmd_situation(args):
    """Turn on pass-through mode for a problem: add its situation (JSON file) and the fixed groups. Then reset it."""
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    S = json.load(open(args.file, encoding="utf-8"))
    for k in SITUATION_KEYS:
        if not S.get(k):
            raise SystemExit(f"STOP: the situation needs '{k}'.")
    d = json.loads(p["definition"])
    d["situation"], d["options"], d["options_origin"] = S, pass_options(S), "pass-through groups (fixed)"
    d["since"] = str(S["since"])
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d), args.pid))
    R.commit()
    print(f"Problem {args.pid} now uses pass-through mode ({S['description'][:80]}...). Reset it to run again.")


# ── Pass-through problems: accounts from other places on the trail (shown, never counted) ──
ELSE_RX = re.compile(r"bear[\s-]*(?:proof[\s-]*)?(?:canister|cannister|can\b|cans\b|vault|keg)|bearvault|\bbv[\s-]?[45]\d0\b|"
                     r"\b(?:canister|cannister)s?\b(?=[^.!?]{0,80}\b(?:bear|food)\b)|"
                     r"\b(?:bear|food)\b[^.!?]{0,80}\b(?:canister|cannister)s?\b", re.I)
ELSE_OPTIONS = [
    {"id": "else_used", "label": "carried or used one"},
    {"id": "else_not", "label": "did without one (hung food, other storage)"},
    {"id": "else_opinion", "label": "an opinion or advice about them"},
]
ELSE_TEXT_LIMIT = 6000


def select_elsewhere(R, pid, d):
    """Entries that mention bear canisters (the situation's equipment) outside this section's passes."""
    S = d["situation"]
    if R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND kind='elsewhere'", (pid,)).fetchone()[0]:
        return
    if not S.get("equipment"):
        return
    taken = set()
    for (det,) in R.execute("SELECT detail FROM mentions WHERE pid=? AND kind='pass'", (pid,)):
        taken |= set(json.loads(det or "{}").get("rows", []))
    B = C.base()
    rows = []
    for e in B.execute("SELECT e.row, e.year, e.region, e.state, e.place_source, t.text FROM entries e JOIN entry_text t "
                       "USING(row) WHERE e.year >= ?", (int(S["since"]),)):
        if e["row"] in taken or not ELSE_RX.search(e["text"] or ""):
            continue
        rows.append((pid, f"else:{pid}:{e['row']}", "elsewhere", e["row"], e["year"], e["region"], e["state"],
                     e["place_source"], "mentions the equipment", 1, 0))
    R.executemany("INSERT INTO mentions (pid, aid, kind, row, year, region, state, place_source, found_by, "
                  "own_experience, reason_stated) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    R.commit()
    log(R, pid, "stage 2", f"elsewhere: {len(rows)} entries outside the section mention {S['equipment']} "
                           f"(shown with their region, never counted)")


def read_elsewhere(R, pid, d):
    S = d["situation"]
    todo = [dict(r) for r in R.execute("SELECT aid, row FROM mentions WHERE pid=? AND kind='elsewhere' AND about IS NULL "
                                       "ORDER BY year DESC, aid", (pid,))]
    if not todo:
        return
    log(R, pid, "stage 2", f"elsewhere: reading {len(todo)} entries")
    schema = {"type": "object", "properties": {
        "about": {"type": "string", "enum": ["yes", "no"]},
        "own": {"type": "string", "enum": ["yes", "no"]},
        "what": {"type": "string", "enum": ["used", "did without", "opinion", "unclear"]},
        "reason": {"type": "string"}, "summary": {"type": "string"}, "evidence": {"type": "string"}},
        "required": ["about", "own", "what", "reason", "summary", "evidence"]}
    rx = re.compile(ELSE_RX.pattern + "|" + PASS_KEYS, re.I)
    ids = {"used": "else_used", "did without": "else_not", "opinion": "else_opinion", "unclear": "unclear"}

    def one(m):
        t = C.base_local().execute("SELECT text FROM entry_text WHERE row=?", (m["row"],)).fetchone()
        text = t["text"] if t else ""
        prompt = f"""A trail manager is looking at {S['equipment']} on the Appalachian Trail ({d['title']}). This journal
entry is from somewhere else on the trail. Read what it says about {S['equipment']}.
- about: "yes" if it talks about {S['equipment']} for food and bears; "no" for anything else (fuel or gas canisters
  for a stove, a "can" of food, a beer can).
- own: "yes" if it is about the writer (or their own group); "no" if only about other hikers.
- what: "used" (they carried or used one), "did without" (no canister: hung food, cables, a bag, kept it in the
  tent), "opinion" (advice or a view, no choice of their own here), "unclear".
- reason: their reason for that choice or view in plain words, at most 20 words; "" if none. Never a guess.
- summary: 1 or 2 plain sentences for a trail manager on what the writer did or thinks about {S['equipment']} and
  why. Say "the hiker".
- evidence: one EXACT sentence from the entry that shows it.
<entry>
{trim_text(text, rx, ELSE_TEXT_LIMIT)}
</entry>"""
        try:
            a = C.chat(prompt, schema, num_predict=350, step="stage 2 elsewhere", aid=m["aid"])
        except RuntimeError:
            return m, None, text
        return m, a, text

    bar = tqdm(total=len(todo), desc=f"Elsewhere, problem {pid}", unit="entry", dynamic_ncols=True)
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 60):
            manager_pause()
            for m, a, text in pool.map(one, todo[k:k + 60]):
                bar.update(1)
                if a is None:
                    continue
                about = a["about"]
                opt = ids[a["what"]] if about == "yes" else None
                reason = a["reason"].strip()
                R.execute("UPDATE mentions SET about=?, final_about=?, option=?, final_option=?, own_experience=?, "
                          "reason=?, reason_stated=?, summary=?, words=?, words_check=?, model=?, time=? WHERE pid=? AND aid=?",
                          (about, about, opt, opt, int(a["own"] == "yes"), reason or None,
                           int(bool(reason) and about == "yes" and opt != "unclear"), a["summary"].strip(), a["evidence"],
                           C.words_check(a["evidence"], text), C.CHAT_MODEL, C.now(), pid, m["aid"]))
            R.commit()
            setp(R, pid, progress=f"stage 2: {bar.n} of {len(todo)} entries from elsewhere read")
    bar.close()
    n = R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND kind='elsewhere' AND final_about='yes'", (pid,)).fetchone()[0]
    log(R, pid, "stage 2", f"elsewhere: {n} entries are about {S['equipment']}")


def else_block(B, aid, width=700):
    """An account from elsewhere as the model sees it in stage 3."""
    with closing(C.results()) as r:
        m = r.execute("SELECT row, year, region, final_option, summary, reason, words FROM mentions WHERE aid=?",
                      (aid,)).fetchone()
    e = B.execute("SELECT e.entry_date, e.start_location, e.destination, t.text FROM entries e JOIN entry_text t "
                  "USING(row) WHERE row=?", (m["row"],)).fetchone()
    lab = {o["id"]: o["label"] for o in ELSE_OPTIONS}.get(m["final_option"], "unclear")
    rec = (f"Elsewhere on the trail ({m['region'] or 'place unknown'}): {lab}\nWhat happened: {m['summary'] or '-'}\n"
           f"Reason given: {m['reason'] or '-'}\nHiker's words: \"{m['words'] or ''}\"")
    meta = f"Year: {m['year']}; place: {' to '.join(x for x in (e['start_location'], e['destination']) if x) or 'not given'}"
    return rec, meta, C.context_around(e["text"], m["words"], width), e["text"]


def cmd_elsewhere(args):
    """Turn on other regions for a problem: accounts placed elsewhere are added, shown marked, never counted. Then
    its explanations are redone (queued)."""
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    d = json.loads(p["definition"])
    if not is_pass_mode(d) and not regions_of(d):
        raise SystemExit("STOP: this problem covers the whole trail; there are no other regions to add.")
    d["include_elsewhere"] = True
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), args.pid))
    R.commit()
    if not is_pass_mode(d):                     # general: find them now (embedding search), judge them in the queue
        C.preflight()
        select_wide(R, args.pid, d, only_elsewhere=True)
    for t in ("rounds", "explanations", "assignments", "assigned"):
        R.execute(f"DELETE FROM {t} WHERE pid=?", (args.pid,))
    R.execute("UPDATE problems SET status='queued', queued_at=?, finished=NULL, stage=NULL, progress=NULL, error=NULL "
              "WHERE pid=?", (C.now(), args.pid))
    R.commit()
    log(R, args.pid, "elsewhere", "other regions turned on: their accounts are read, shown marked, never counted; "
                                  "explanations redone; queued")
    print(f"Problem {args.pid}: accounts from other regions will be read, then its explanations redone. Queued.")


# ═════════════════════════ Accuracy: consistency with night records, and a second reading ═════════════════════════
AUDIT_N, AUDIT_WARN = 30, 0.80


def tag_options(R, pid, d):
    """Which kinds of night each option fits ("any" when the option is not about where they slept). Once per problem."""
    if all("night_types" in o for o in d.get("options") or []) or is_pass_mode(d):
        return d
    listing = "\n".join(f"- {o['id']}: {o['label']}" for o in d["options"])
    schema = {"type": "object", "properties": {"options": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "string", "enum": [o["id"] for o in d["options"]]},
        "fits": {"type": "array", "items": {"type": "string", "enum": C.NIGHT_TYPES + ["any"]}}},
        "required": ["id", "fits"]}}}, "required": ["options"]}
    out = C.chat(f"""{definition_text(d)}

For each option, which kinds of night are possible for a hiker who took it? Kinds: shelter area (a shelter or its
tent sites), campsite (a campsite or campground), named spot (a named gap or creek, campsite not said), stealth
(off any site), lodging (hostel, hotel, cabin), home, not hiking, unclear. Answer "any" for an option that is not
about where they slept.
OPTIONS
{listing}""", schema, num_predict=500, step="stage 2 option night types")
    fits = {x["id"]: x["fits"] for x in out["options"]}
    for o in d["options"]:
        f = fits.get(o["id"]) or ["any"]
        o["night_types"] = ["any"] if "any" in f else sorted(set(f) | {"unclear", "not hiking"})
    R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
    R.commit()
    log(R, pid, "stage 2", "option night types: " + "; ".join(f"{o['id']}={','.join(o['night_types'])}"
                                                            for o in d["options"]))
    return d


def conflict_check(R, pid, d):
    """Own accounts whose option contradicts their entry's stored night record are read again with the conflict
    pointed out. Done once per account (the result is kept, whatever it is)."""
    if is_pass_mode(d) or not os.path.exists(C.NIGHTS_DB):
        return
    d = tag_options(R, pid, d)
    fits = {o["id"]: o.get("night_types", ["any"]) for o in d["options"]}
    ms = [dict(r) for r in R.execute("SELECT aid, row, final_option, second FROM mentions WHERE pid=? AND "
                                     "final_about='yes' AND own_experience=1", (pid,))]
    todo = []
    for m in ms:
        if (m["second"] or "").startswith('{"conflict"'):
            continue
        f = fits.get(m["final_option"])
        n = C.night_of(m["row"])
        if not f or "any" in f or not n or n["site_type"] in f or n["site_type"] == "named spot":
            continue
        todo.append((m, n))
    if not todo:
        return
    log(R, pid, "stage 2", f"consistency check: {len(todo)} accounts contradict their entry's night record; reading again")
    schema = judge_schema(d)
    label = {o["id"]: o["label"] for o in d["options"]}

    def one(item):
        m, n = item
        rec, meta, ctx, text = account_block(C.base_local(), m["aid"])
        note = (f"\nCHECK: an earlier answer chose option {m['final_option']} ({label.get(m['final_option'])}), but the "
                f"entry's stored night record says the writer slept at a {n['site_type']}"
                f"{' (' + n['slept_at'] + ')' if n['slept_at'] else ''}. Read again. Keep the earlier option only if "
                f"the passage clearly shows it (e.g. it is about another night).")
        try:
            a = C.chat(judge_prompt(d, rec, meta + note, ctx, second=True), schema, num_predict=700,
                       step="stage 2 consistency", aid=m["aid"])
        except RuntimeError:
            return m, n, None
        a["words_check"] = C.words_check(a["words"], text)
        return m, n, a

    changed = 0
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 60):
            manager_pause()
            done = list(pool.map(one, todo[k:k + 60]))
            for m, n, a in done:
                if not a:
                    continue
                fa = a["about"] if a["about"] != "unsure" else "unsure"
                reason = (a.get("reason") or "").strip()
                changed += (a["option"] != m["final_option"]) or fa != "yes"
                R.execute("UPDATE mentions SET final_about=?, final_option=?, rule_part=?, summary=?, reason=?, "
                          "reason_stated=?, words=?, words_check=?, second=? WHERE pid=? AND aid=?",
                          (fa, a["option"] if fa == "yes" else None, a.get("rule_part"), a["summary"].strip() or None,
                           reason or None, int(bool(reason)), a["words"], a["words_check"],
                           json.dumps({"conflict": n, "before": m["final_option"]}), pid, m["aid"]))
            R.commit()
    log(R, pid, "stage 2", f"consistency check: {changed} of {len(todo)} accounts changed after a second reading")


def audit_prompt(d, groups, material):
    listing = "\n".join(f"- {g['id']}: {g['label']}" for g in groups)
    return f"""A trail manager's question: {d['title']}. The decision hikers face: {d['decision']}.
{definition_text(d)}
Read the journal material below and decide which ONE option the writer (with their own group) took. Use only
what the text shows; if it does not show any of these, answer "none".
OPTIONS
{listing}

{material}"""


PASS_AUDIT_SCHEMA = {"type": "object", "properties": {
    "slept": {"type": "string", "enum": ["inside", "outside", "unclear"]},
    "kept_rule": {"type": "string", "enum": ["yes", "no", "not said"]},
    "why": {"type": "string", "enum": ["the rule", "the risk", "another reason", "no reason given"]}},
    "required": ["slept", "kept_rule", "why"]}


def pass_audit_prompt(d, material):
    """Pass-through check: three plain questions, worded apart from the first reading, then mapped to a group."""
    S = d["situation"]
    return f"""The stretch of trail: {S['description']}. Rule season: {season_words(S)}, from {S['since']}.
Inside it: {', '.join(S['inside'][:12])}. Outside it, at or past either end or in town: {', '.join((S.get('outside') or [])[:14])}.
A night at a hostel, cabin or town at either end, or anywhere past the ends, is OUTSIDE.

Read this hiker's route and journal entries, then answer three questions about the writer and their own group:
1. slept: on the night they were at this stretch, did they sleep inside it or outside it? "unclear" if not shown.
2. kept_rule: only if they slept inside: did they {S['comply']} ("yes"), {S['depart']} ("no"), or "not said"?
   If they slept outside, answer "not said".
3. why: the reason they give for where they slept: "the rule" (the rule itself, or not having what it needs),
   "the risk" ({risk_of(S)}), "another reason" (any other reason they give), or "no reason given".
   Read all the entries, including the days before. {REASON_GUIDE}

{material}"""


def pass_audit_group(a):
    if a["slept"] == "inside":
        return {"yes": "in_ok", "no": "in_dep"}.get(a["kept_rule"], "in_none")
    if a["slept"] == "outside":
        return {"the rule": "out_rule", "the risk": "out_risk", "another reason": "out_alt"}.get(a["why"], "out_none")
    return "unclear"


def audit(R, pid, d, force=False):
    """A second, differently worded reading of up to AUDIT_N own accounts per option (place-known first, newest
    first). Stores agreement; the views show it."""
    if not force and R.execute("SELECT COUNT(*) FROM audits WHERE pid=?", (pid,)).fetchone()[0]:
        return
    R.execute("DELETE FROM audits WHERE pid=?", (pid,))
    groups = [{"id": o["id"], "label": o["label"]} for o in d["options"]]
    schema = {"type": "object", "properties": {"group": {"type": "string", "enum": [g["id"] for g in groups] + ["none"]}},
              "required": ["group"]}
    pick = []
    for g in groups:
        L = [dict(r) for r in R.execute(
            "SELECT aid, row, year, region, detail FROM mentions WHERE pid=? AND final_about='yes' AND own_experience=1 "
            "AND COALESCE(kind,'')!='elsewhere' AND final_option=? ORDER BY (region IS NULL OR region='Region unknown'), year DESC, aid", (pid, g["id"]))]
        random.Random(pid).shuffle(L)
        pick += [(g["id"], m) for m in L[:AUDIT_N]]
    if not pick:
        return
    log(R, pid, "check", f"accuracy check: reading {len(pick)} accounts a second time")

    def one(item):
        gid, m = item
        B = C.base_local()
        try:
            if is_lens_mode(d) and d["lens"].get("stretch"):
                rec, meta, ctx, _ = account_block(B, m["aid"])
                material = f"{meta}\n<entry>\n{ctx}\n</entry>"
                a = C.chat(pass_audit_prompt({"situation": stretch_situation(d)}, material), PASS_AUDIT_SCHEMA,
                           num_predict=80, step="check", aid=m["aid"])
                key = {"in_ok": "in_kept", "out_risk": "out_alt"}.get(pass_audit_group(a), pass_audit_group(a))
                return gid, m, {o.get("key"): o["id"] for o in d["options"]}.get(key, "none")
            if is_pass_mode(d):
                route, texts, _ = pass_material(B, d, json.loads(m["detail"]))
                material = f"ROUTE (each day: start -> where they slept)\n{route}\n\n<entries>\n{texts}\n</entries>"
                a = C.chat(pass_audit_prompt(d, material), PASS_AUDIT_SCHEMA, num_predict=80, step="check", aid=m["aid"])
                return gid, m, pass_audit_group(a)
            rec, meta, ctx, _ = account_block(B, m["aid"])
            material = f"{meta}\n<passage>\n{ctx}\n</passage>"
            a = C.chat(audit_prompt(d, groups, material), schema, num_predict=60, step="check", aid=m["aid"])
        except RuntimeError:
            return gid, m, None
        return gid, m, a["group"]

    bar = tqdm(total=len(pick), desc=f"Accuracy check, problem {pid}", unit="account", dynamic_ncols=True)
    with ThreadPoolExecutor(C.WORKERS) as pool:
        done = []
        for x in pool.map(one, pick):
            done.append(x)
            bar.update(1)
    bar.close()
    R.executemany("INSERT OR REPLACE INTO audits VALUES (?,?,?,?,?,?,?)",
                  [(pid, m["aid"], gid, g, int(g == gid), C.CHAT_MODEL, C.now()) for gid, m, g in done if g])
    R.commit()
    res = defaultdict(lambda: [0, 0])
    for gid, m, g in done:
        if g:
            res[gid][0] += 1
            res[gid][1] += g == gid
    low = [k for k, (n_, a_) in res.items() if n_ >= 5 and a_ / n_ < AUDIT_WARN]
    log(R, pid, "check", "accuracy check: " + "; ".join(f"{k} {a_}/{n_}" for k, (n_, a_) in res.items())
        + (f" (under {AUDIT_WARN:.0%}: {', '.join(low)})" if low else ""))


def cmd_audit(args):
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    C.preflight((C.CHAT_MODEL,))
    C.TRACE["pid"] = args.pid
    audit(R, args.pid, json.loads(p["definition"]), force=True)
    for r in R.execute("SELECT message FROM log WHERE pid=? AND stage='check' ORDER BY rowid DESC LIMIT 1", (args.pid,)):
        print(r[0])


def cmd_rejudge(args):
    """General problems: judge again the accounts with these options (e.g. b,c,unclear), with pipeline 1.8's
    rules, then redo stage 3 and the accuracy check. Queued (runs after the problem the queue is on)."""
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    d = json.loads(p["definition"])
    if is_pass_mode(d):
        raise SystemExit("STOP: use reread for pass-through problems.")
    opts = [x.strip() for x in args.options.split(",") if x.strip()]
    ids = {o["id"] for o in d["options"]} | {"unclear", "none of these"}
    bad = [o for o in opts if o not in ids]
    if bad:
        raise SystemExit(f"STOP: no such option: {', '.join(bad)} (options: {', '.join(sorted(ids))})")
    base_ids = {o.get("split_of", o["id"]) for o in d["options"] if o["id"] in opts}
    drop = [x.strip() for x in (args.drop or "").split(",") if x.strip()]
    if drop:
        if [x for x in drop if x not in opts]:
            raise SystemExit("STOP: an option to drop must also be in the list to judge again.")
        gone = {o["id"] for o in d["options"] if o["id"] in drop or o.get("split_of") in drop}
        keep = [o for o in d["options"] if o["id"] not in gone]
        if len({o.get("split_of", o["id"]) for o in keep}) < 2:
            raise SystemExit("STOP: at least two choices must remain.")
        d = dict(d, options=keep, dropped_options=d.get("dropped_options", []) +
                 [o for o in d["options"] if o["id"] in gone])
        R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), args.pid))
        opts = sorted(set(opts) | gone)
        log(R, args.pid, "rejudge", "removed choice(s): " + "; ".join(o.get("label", o["id"]) for o in d["dropped_options"]
                                                                    if o["id"] in gone))
    n = R.execute(f"UPDATE mentions SET about=NULL, final_about=NULL, final_option=NULL, second=NULL WHERE pid=? AND "
                  f"(final_option IN ({','.join('?' * len(opts))}) OR (final_about='dup' AND option IN "
                  f"({','.join('?' * len(base_ids))})))", (args.pid, *opts, *base_ids)).rowcount
    for t in ("rounds", "explanations", "assignments", "assigned", "audits"):
        R.execute(f"DELETE FROM {t} WHERE pid=?", (args.pid,))
    R.execute("UPDATE problems SET status='queued', queued_at=?, finished=NULL, stage=NULL, progress=NULL, error=NULL "
              "WHERE pid=?", (C.now(), args.pid))
    R.commit()
    log(R, args.pid, "rejudge", f"{n} accounts ({', '.join(opts)}) to judge again; stage 3 and the check redone; queued")
    print(f"Problem {args.pid}: {n} accounts will be judged again, then explanations redone. Queued.")


# ── Splitting an option by whether the rule played a part ──
SPLIT_MIN_SHARE, SPLIT_MIN_N = 0.15, 30     # each part at least 15% of the option and 30 accounts
RULE_PART_SCHEMA = {"type": "object", "properties": {
    "rule_part": {"type": "string", "enum": ["yes", "no"]}, "words": {"type": "string"}},
    "required": ["rule_part", "words"]}


def rule_part_pass(R, pid, d):
    """For runs judged before pipeline 1.5: ask only the rule question, for accounts about the problem."""
    todo = [r["aid"] for r in R.execute("SELECT aid FROM mentions WHERE pid=? AND final_about='yes' AND rule_part IS "
                                        "NULL ORDER BY year DESC, aid", (pid,))]
    if not todo:
        return
    log(R, pid, "stage 2", f"asking whether the rule played a part, for {len(todo)} accounts")

    def one(aid):
        rec, meta, ctx, text = account_block(C.base_local(), aid)
        prompt = f"""{definition_text(d)}

This hiker account is about the decision above. rule_part: did the rule (its requirement, the restricted area, or the risk it is about) play a part in what
   they did, as the passage shows? "yes" only if the passage connects the choice to it (e.g. "pushed on to Neels
   Gap because we had no canister"); "no" if nothing shows it did (e.g. "stopped at the hostel for a shower").
   If they broke the rule, "yes" means the passage shows they knew about it.
words: the shortest EXACT phrase from the passage (at most 25 words) that shows the rule's part, or "" for "no".

RECORD
{rec}
{meta}

<passage>
{ctx}
</passage>"""
        try:
            return aid, C.chat(prompt, RULE_PART_SCHEMA, num_predict=150, step="stage 2 rule part", aid=aid)
        except RuntimeError:
            return aid, None

    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 60):
            done_batch = list(pool.map(one, todo[k:k + 60]))  # model calls first, then a short write
            for aid, out in done_batch:
                if out:
                    R.execute("UPDATE mentions SET rule_part=?, rule_part_words=? WHERE pid=? AND aid=?",
                              (out["rule_part"], out["words"], pid, aid))
            R.commit()
            tqdm.write(f"[{C.now()}] rule part: {min(k + 60, len(todo))} of {len(todo)}")


def split_options(R, pid, d):
    """Split options by whether the rule played a part, when both parts are sizeable:
    an option that keeps to the rule -> "because of the rule" / "with no sign the rule played a part";
    an option that breaks it -> "knowing the rule" / "with no sign they knew the rule" (enforcement vs education).
    Changes the definition's options and the accounts' final_option."""
    opts, changed = [], []
    for o in d.get("options") or []:
        if o.get("split_of"):
            opts.append(o)
            continue
        c = Counter(r[0] for r in R.execute("SELECT rule_part FROM mentions WHERE pid=? AND final_about='yes' AND COALESCE(kind,'')!='elsewhere' AND "
                                            "final_option=?", (pid, o["id"])))
        n, yes = sum(c.values()), c.get("yes", 0)
        no = n - yes
        if min(yes, no) < SPLIT_MIN_N or min(yes, no) < SPLIT_MIN_SHARE * n:
            opts.append(o)
            continue
        keeps = bool(o.get("keeps_norm"))
        o1 = {"id": o["id"] + "1", "keeps_norm": keeps, "split_of": o["id"], "rule_part": "yes",
              "label": o["label"] + (", because of the rule" if keeps else ", knowing the rule")}
        o2 = {"id": o["id"] + "2", "keeps_norm": keeps, "split_of": o["id"], "rule_part": "no",
              "label": o["label"] + (", with no sign the rule played a part" if keeps else
                                     ", with no sign they knew the rule")}
        R.execute("UPDATE mentions SET final_option=? WHERE pid=? AND final_option=? AND rule_part='yes'",
                  (o1["id"], pid, o["id"]))
        R.execute("UPDATE mentions SET final_option=? WHERE pid=? AND final_option=?", (o2["id"], pid, o["id"]))
        opts += [o1, o2]
        changed.append(f"{o['id']} -> {o1['id']} ({yes}) and {o2['id']} ({no})")
    if changed:
        d["options"] = opts
        R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
        R.commit()
        log(R, pid, "stage 2", "split by whether the rule played a part: " + "; ".join(changed))
    return d


def cmd_split(args):
    """Ask the rule question for an older run and split its options; explanations already found are kept."""
    C.preflight((C.CHAT_MODEL,))
    take_lock()
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    C.TRACE["pid"] = args.pid
    d = json.loads(p["definition"])
    rule_part_pass(R, args.pid, d)
    split_options(R, args.pid, d)
    stage2_summary(R, args.pid)
    print("Done. Options now: " + "; ".join(f"{o['id']}: {o['label']}" for o in d["options"]))


# ═════════════════════════ Stage 3: explanations ═════════════════════════
PROPOSE_SCHEMA = {"type": "object", "properties": {
    "new": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "description": {"type": "string"},
        "accounts": {"type": "array", "items": {"type": "string"}}},
        "required": ["name", "description", "accounts"]}}},
    "required": ["new"]}

def revise_schema(n_max, numbers):
    """Draft explanations are referred to by number: short answers, so a long draft list still fits."""
    return {"type": "object", "properties": {
        "explanations": {"type": "array", "maxItems": n_max, "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "description": {"type": "string"},
            "from": {"type": "array", "items": {"type": "integer", "enum": numbers}},
            "trays": {"type": "array", "items": {"type": "string", "enum": TRAYS}}},
            "required": ["name", "description", "from", "trays"]}},
        "dropped": {"type": "array", "items": {"type": "object", "properties": {
            "number": {"type": "integer", "enum": numbers}, "why": {"type": "string"}},
            "required": ["number", "why"]}}},
        "required": ["explanations", "dropped"]}


def eligible(R, pid, own_only):
    sql = ("SELECT aid, year, region, final_option, reason, kind FROM mentions WHERE pid=? AND final_about='yes' AND reason_stated=1 "
           "AND final_option NOT IN ('none of these','unclear')" + (" AND own_experience=1" if own_only else ""))
    return [dict(r) for r in R.execute(sql, (pid,))]


def balanced_order(items, seed, known_first=False):
    """Round-robin over (option, period) cells, each cell shuffled: a sample balanced by option and period.
    known_first (problems with regions): inside each cell, accounts with a known place come first, so accounts
    with no known place are used only after the known ones in that cell run out."""
    rng = random.Random(seed)
    cells = defaultdict(list)
    for it in items:
        cells[(it["final_option"], C.period(it["year"]))].append(it)
    for v in cells.values():
        rng.shuffle(v)
        if known_first:                                   # pop() takes from the end: in-region known ones go last
            v.sort(key=lambda it: (it.get("kind") != "elsewhere", C.place_known(it.get("region"))))
    keys, out = sorted(cells), []
    while any(cells[k] for k in keys):
        for k in keys:
            if cells[k]:
                out.append(cells[k].pop())
    return out


def propose(R, pid, d):
    done_rounds = R.execute("SELECT COUNT(*), COALESCE(SUM(n_new),0) FROM rounds WHERE pid=?", (pid,)).fetchone()
    if R.execute("SELECT COUNT(*) FROM explanations WHERE pid=? AND origin='revised'", (pid,)).fetchone()[0]:
        return
    kf = bool(regions_of(d))
    pool = balanced_order(eligible(R, pid, own_only=True), seed=pid, known_first=kf)
    if len(pool) < 20:
        pool = balanced_order(eligible(R, pid, own_only=False), seed=pid, known_first=kf)
    opt = {o["id"]: o["label"] for o in d["options"]}
    opt.update({o["id"]: "elsewhere on the trail: " + o["label"] for o in ELSE_OPTIONS})
    found = [dict(r) for r in R.execute("SELECT name, description FROM explanations WHERE pid=? AND origin='proposed' "
                                        "ORDER BY sort", (pid,))]
    rounds = [dict(r) for r in R.execute("SELECT * FROM rounds WHERE pid=? ORDER BY round", (pid,))]
    quiet = 0
    for r in reversed(rounds):
        if r["n_new"]:
            break
        quiet += 1
    rnd = len(rounds)
    log(R, pid, "stage 3", f"proposing from {len(pool)} stated accounts (round {rnd + 1} on)")
    while quiet < STOP_AFTER and rnd < MAX_ROUNDS and rnd * ROUND_SIZE < len(pool):
        manager_pause()
        sample = pool[rnd * ROUND_SIZE:(rnd + 1) * ROUND_SIZE]
        listing = "\n".join(f"- {e['name']}: {e['description']}" for e in found) or "(none yet)"
        accts = "\n".join(f"[{i + 1}] option ({s['final_option']}) {opt.get(s['final_option'], '')}: reason: {s['reason']}"
                          for i, s in enumerate(sample))
        prompt = f"""{definition_text(d)}

We are building ONE list of hikers' explanations for this decision, shared by all options: the reasons hikers
give for the choice they made. Below are the explanations found so far, then a new batch of hikers' stated reasons.

Return only NEW explanations that some reasons in this batch need and that the list does not already cover.
- An explanation is a reason for the choice (e.g. "too tired to reach the designated site"), not a situation,
  a place, or a description of what happened.
- Make two explanations separate only if they would call for a different management response.
- For each new one give a short plain name, one-sentence description, and the batch numbers that show it.
- An empty list is the right answer when the batch adds nothing new.
General reason types you may use as a vocabulary (not as the answer): {", ".join(REASON_TYPES)}

EXPLANATIONS SO FAR
{listing}

BATCH
{accts}"""
        try:
            out = C.chat(prompt, PROPOSE_SCHEMA, num_predict=1200, step=f"stage 3 propose round {rnd + 1}")
        except RuntimeError as ex:
            log(R, pid, "stage 3", f"round {rnd + 1} failed ({ex}); retrying next run")
            return
        have = {C.norm(e["name"]) for e in found}
        new = [e for e in out["new"] if C.norm(e["name"]) not in have and e["accounts"]]
        for e in new:
            found.append({"name": e["name"].strip(), "description": e["description"].strip()})
            R.execute("INSERT OR REPLACE INTO explanations (pid, eid, name, description, trays, origin, status, sort) VALUES (?,?,?,?,?,?,?,?)",
                      (pid, f"p{len(found)}", e["name"].strip(), e["description"].strip(), "[]", "proposed", "draft",
                       len(found)))
        rnd += 1
        quiet = 0 if new else quiet + 1
        R.execute("INSERT INTO rounds VALUES (?,?,?,?,?,?)",
                  (pid, rnd, json.dumps([s["aid"] for s in sample]), json.dumps(new), len(new), C.now()))
        R.commit()
        setp(R, pid, progress=f"stage 3: round {rnd}, {len(found)} explanations, {quiet} quiet rounds")
    why = ("saturated" if quiet >= STOP_AFTER else "read every eligible account" if rnd * ROUND_SIZE >= len(pool)
           else "hit the round limit")
    log(R, pid, "stage 3", f"proposal finished after {rnd} rounds ({why}): {len(found)} explanations")
    if not found:
        log(R, pid, "stage 3", "no explanations found: the stated reasons gave nothing to group (reported as such)")
        R.execute("INSERT OR REPLACE INTO explanations (pid, eid, name, description, trays, origin, status, sort) VALUES (?,?,?,?,?,?,?,?)",
                  (pid, "none", "No explanations found", "", "[]", "revised", "empty", 0))
        R.commit()
        return
    revise(R, pid, d, found)


REVISE_CHUNK = 35          # longer draft lists are merged in parts first, then revised together


def _revise_call(d, items, n_max, final, step):
    """items: [{"name", "description", "src": [original draft names]}]. Returns the same shape plus trays,
    and the dropped items with reasons."""
    numbers = list(range(1, len(items) + 1))
    listing = "\n".join(f"[{k}] {e['name']}: {e['description']}" for k, e in zip(numbers, items))
    task = ("Revise it into the final list" if final else
            "This is one part of a longer draft. Merge it into a shorter list (the parts are combined afterwards)")
    prompt = f"""{definition_text(d)}

Below is a draft list of hikers' explanations for this decision, numbered. {task}:
- ONE list for all options (do not repeat an explanation per option).
- Merge duplicates and near-duplicates, and fold rare, very specific reasons into the broader explanation they
  belong to (e.g. "needed to charge a phone" and "wanted a shower" into one about town or hostel comforts).
  Split one only when its parts call for different management responses (e.g. "pack too heavy" vs "doesn't own
  a canister").
- Drop anything that is not a reason for the choice (situations, places, outcomes); give its number and why in
  "dropped".
- Keep the hikers' meaning; plain words; at most {n_max} explanations. Every draft number goes either in exactly
  one explanation's "from" or in "dropped".
- trays: the management toolbox trays that COULD address it (infrastructure, education, regulation); can be empty.
Answer compactly.

DRAFT
{listing}"""
    out = C.chat(prompt, revise_schema(n_max, numbers), num_predict=3500, step=step,
                 check=lambda o: None if o["explanations"] else "no explanations")
    merged = []
    for e in out["explanations"]:
        src = sorted({nm for k in e["from"] if 1 <= k <= len(items) for nm in items[k - 1]["src"]})
        merged.append({"name": e["name"].strip(), "description": e["description"].strip(), "src": src,
                       "trays": sorted(set(e["trays"]))})
    dropped = [{"name": items[x["number"] - 1]["name"], "why": x["why"]} for x in out["dropped"]
               if 1 <= x["number"] <= len(items)]
    return merged, dropped


def revise(R, pid, d, found):
    items = [{"name": e["name"], "description": e["description"], "src": [e["name"]]} for e in found]
    dropped = []
    if len(items) > REVISE_CHUNK:              # merge in parts first, so no single answer gets too long
        k = -(-len(items) // REVISE_CHUNK)
        size = -(-len(items) // k)
        parts = []
        for i in range(k):
            m, dr = _revise_call(d, items[i * size:(i + 1) * size], 12, False, f"stage 3 revise part {i + 1}")
            parts += m
            dropped += dr
        log(R, pid, "stage 3", f"merged {len(items)} draft explanations in {k} parts into {len(parts)}")
        items = parts
    final, dr = _revise_call(d, items, 15, True, "stage 3 revise")
    dropped += dr
    R.execute("DELETE FROM explanations WHERE pid=? AND origin='revised'", (pid,))
    for k, e in enumerate(final, 1):
        R.execute("INSERT INTO explanations (pid, eid, name, description, trays, origin, status, sort) VALUES (?,?,?,?,?,?,?,?)",
                  (pid, f"e{k}", e["name"], e["description"], json.dumps(e["trays"]), "revised", "final", k))
    R.execute("INSERT INTO log VALUES (?,?,?,?)", (pid, C.now(), "stage 3 revise",
                                                    json.dumps({"from": [e["src"] for e in final],
                                                                "dropped": dropped}, ensure_ascii=False)))
    R.commit()
    log(R, pid, "stage 3", f"revised to {len(final)} explanations; dropped {len(dropped)}")


ASSIGN_WIDTH = 500


def assign_prompt(d, listing, rec, meta, ctx):
    return f"""{definition_text(d)}

HIKERS' EXPLANATIONS
{listing}

Which of these explanations does this hiker give for their choice? Give 0, 1 or 2 ids (main one first). An
empty list is a normal answer when none fits. Never invent a reason the hiker did not give.

RECORD
{rec}
{meta}

<passage>
{ctx}
</passage>"""


SUMMARY_SAMPLE = 60


def summarize_explanations(R, pid, d, redo=False):
    """For each final explanation: 2-3 plain sentences on what its hikers say, and up to 3 typical quotes."""
    ex = [dict(r) for r in R.execute("SELECT eid, name, description, summary FROM explanations WHERE pid=? AND "
                                     "origin='revised' AND status='final' ORDER BY sort", (pid,))]
    todo = [e for e in ex if redo or not e["summary"]]
    if not todo:
        return
    keeps = {o["id"]: o for o in d.get("options") or []}

    def side(opt):
        if (opt or "").startswith("else_"):
            return "elsewhere on the trail (not counted)"
        k = option_side(keeps.get(opt))
        return {"kept": "kept the rule", "broke": "broke the rule", "neutral": "alternative: the rule played no part",
                "other": "unclear"}[k]

    log(R, pid, "stage 3", f"summarizing {len(todo)} explanations")
    for e in todo:
        accs = [dict(r) for r in R.execute(
            "SELECT a.aid, COALESCE(m.summary, a.words) AS words, m.final_option, m.year FROM assignments a JOIN "
            "mentions m ON m.pid=a.pid AND m.aid=a.aid WHERE a.pid=? AND a.eid=? AND a.words_check!='not_found' AND "
            "m.final_about='yes' ORDER BY m.year DESC, a.aid", (pid, e["eid"]))]
        if not accs:
            continue
        rng = random.Random(f"{pid}:{e['eid']}")
        groups = defaultdict(list)
        for a in accs:
            groups[side(a["final_option"])].append(a)
        sample = []
        while len(sample) < min(SUMMARY_SAMPLE, len(accs)):       # round-robin over sides: every side is heard
            for g in list(groups.values()):
                if g:
                    sample.append(g.pop(rng.randrange(len(g))))
        listing = "\n".join(f"[{k}] ({side(a['final_option'])}, {a['year']}) \"{a['words']}\""
                             for k, a in enumerate(sample, 1))
        prompt = f"""{definition_text(d)}

HIKERS' EXPLANATION: {e['name']}: {e['description']}

Below are short accounts of what hikers wrote for this explanation, each marked with what they did. Write for a
trail manager:
- summary: 2 or 3 plain sentences on what these hikers say, and how those who kept the rule and those who broke
  it differ, if they do. Use no numbers or percentages (counts are shown next to it). Do not add anything the
  accounts do not say.
- typical: the numbers of up to 3 accounts that are most typical (from different sides when there are several).

ACCOUNTS
{listing}"""
        schema = {"type": "object", "properties": {
            "summary": {"type": "string"},
            "typical": {"type": "array", "maxItems": 3, "items": {"type": "integer",
                                                                 "enum": list(range(1, len(sample) + 1))}}},
            "required": ["summary", "typical"]}
        try:
            out = C.chat(prompt, schema, num_predict=500, step="stage 3 summary", aid=e["eid"],
                         check=lambda o: "it used numbers" if re.search(r"\d", o["summary"]) else
                         (None if o["summary"].strip() else "empty summary"))
        except RuntimeError as ex_:
            log(R, pid, "stage 3", f"summary for {e['eid']} failed: {ex_}")
            continue
        typical = [sample[k - 1]["aid"] for k in out["typical"] if 1 <= k <= len(sample)]
        R.execute("UPDATE explanations SET summary=?, typical=? WHERE pid=? AND eid=? AND origin='revised'",
                  (out["summary"].strip(), json.dumps(list(dict.fromkeys(typical))), pid, e["eid"]))
        R.commit()


def cmd_summarize(args):
    """Write the explanation summaries for a problem that finished before pipeline 1.6 (or again with --redo).
    A few short calls, so it may run while the queue worker is busy with another problem (no lock taken)."""
    C.preflight((C.CHAT_MODEL,))
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    C.TRACE["pid"] = args.pid
    summarize_explanations(R, args.pid, json.loads(p["definition"]), redo=args.redo)
    for r in R.execute("SELECT eid, name, summary FROM explanations WHERE pid=? AND origin='revised' ORDER BY sort",
                       (args.pid,)):
        print(f"\n{r['eid']} {r['name']}\n  {r['summary']}")


def assign_all(R, pid, d):
    ex = [dict(r) for r in R.execute("SELECT eid, name, description FROM explanations WHERE pid=? AND origin='revised' "
                                     "AND status='final' ORDER BY sort", (pid,))]
    eids = [e["eid"] for e in ex]
    todo = [r["aid"] for r in R.execute(
        "SELECT m.aid FROM mentions m LEFT JOIN assigned a ON a.pid=m.pid AND a.aid=m.aid WHERE m.pid=? AND "
        "m.final_about='yes' AND m.reason_stated=1 AND a.aid IS NULL ORDER BY m.year DESC, m.aid", (pid,))]
    if not todo:
        return
    if not ex:                                          # nothing to assign: every stated account gets none
        R.executemany("INSERT OR REPLACE INTO assigned VALUES (?,?,0)", [(pid, a) for a in todo])
        R.commit()
        return
    log(R, pid, "stage 3", f"assigning explanations to {len(todo)} stated accounts")
    schema = {"type": "object", "properties": {"explanations": {"type": "array", "maxItems": 2, "items": {
        "type": "string", "enum": eids}}}, "required": ["explanations"]}
    listing = "\n".join(f"- {e['eid']}: {e['name']}: {e['description']}" for e in ex)

    def one(aid):
        rec, meta, ctx, text = account_block(C.base_local(), aid, width=ASSIGN_WIDTH)
        prompt = assign_prompt(d, listing, rec, meta, ctx)
        try:
            out = C.chat(prompt, schema, num_predict=300, step="stage 3 assign", aid=aid)
        except RuntimeError:
            return aid, None, text
        return aid, out["explanations"], text

    bar = tqdm(total=len(todo), desc=f"Stage 3, problem {pid}", unit="account", dynamic_ncols=True)
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 60):
            manager_pause()
            done_batch = list(pool.map(one, todo[k:k + 60]))   # model calls first, then a short write
            for aid, exs, text in done_batch:
                bar.update(1)
                if exs is None:
                    continue
                seen = []
                for e in exs:                 # 1.7: no quote fragments; views show the account's entry summary
                    if e not in seen:
                        seen.append(e)
                        R.execute("INSERT OR REPLACE INTO assignments VALUES (?,?,?,?,?,?,?,?)",
                                  (pid, aid, len(seen), e, "", "summary", C.CHAT_MODEL, C.now()))
                R.execute("INSERT OR REPLACE INTO assigned VALUES (?,?,?)", (pid, aid, len(seen)))
            R.commit()
            setp(R, pid, progress=f"stage 3: {bar.n} of {len(todo)} assigned")
    bar.close()


# ═════════════════════════ Queue ═════════════════════════
def run_problem(R, p):
    pid, d = p["pid"], json.loads(p["definition"])
    C.TRACE["pid"] = pid                              # every model call for this problem -> traces/problem_<pid>.jsonl
    setp(R, pid, status="running", started=p["started"] or C.now(), stage="stage 2", error=None,
         base_version=C.base_version(), pipeline_version=VERSION)
    if is_lens_mode(d) and d["lens"].get("stretch"):  # v2: a stretch, from where-to-camp + the topic readings
        d = select_stretch(R, pid, d)
    elif is_lens_mode(d):                             # v2: the manager's frame on stored topic readings
        d = select_lens(R, pid, d)
    elif is_pass_mode(d):                             # a stretch of trail and a season: start from hiker passes
        if not d.get("options"):
            d["options"], d["options_origin"] = pass_options(d["situation"]), "pass-through groups (fixed)"
            d["since"] = str(d["situation"]["since"])
            R.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
            R.commit()
        select_passes(R, pid, d)
        d = ensure_sides(R, pid, d)
        read_passes(R, pid, d)
        if d.get("include_elsewhere") and d["situation"].get("equipment"):   # asked for: shown marked, never counted
            select_elsewhere(R, pid, d)
            read_elsewhere(R, pid, d)
    else:
        select_wide(R, pid, d)
        n_found = R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND kind IN ('behavior','moment')", (pid,)).fetchone()[0]
        if n_found < RAW_TRIGGER_FOUND and not d.get("options"):
            select_raw(R, pid, d, f"the pre-made labels gave only {n_found} accounts")
        d = discover_options(R, pid, d)
        judge_all(R, pid, d)
        if own_about(R, pid) < RAW_TRIGGER_ABOUT and not d.get("raw_fallback"):
            if select_raw(R, pid, d, f"only {own_about(R, pid)} hikers' own accounts in the labels are about this decision"):
                judge_all(R, pid, d)
        conflict_check(R, pid, d)
        one_per_entry(R, pid, d)
        rule_part_pass(R, pid, d)                     # only for accounts judged before pipeline 1.5
        d = split_options(R, pid, d)
    stage2_summary(R, pid)
    setp(R, pid, stage="stage 3")
    propose(R, pid, d)
    assign_all(R, pid, d)
    summarize_explanations(R, pid, d)
    audit(R, pid, d)
    left = R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND about IS NULL", (pid,)).fetchone()[0]
    left += R.execute("SELECT COUNT(*) FROM mentions m LEFT JOIN assigned a ON a.pid=m.pid AND a.aid=m.aid WHERE "
                      "m.pid=? AND m.final_about='yes' AND m.reason_stated=1 AND a.aid IS NULL", (pid,)).fetchone()[0]
    if left:
        raise RuntimeError(f"{left} accounts still to do after this pass")
    setp(R, pid, status="done", finished=C.now(), stage="done", progress="done")
    log(R, pid, "done", "results ready")


def say(msg):
    """A progress line in the queue window, with the time."""
    tqdm.write(f"[{C.now()}] {msg}")


def cmd_run(args):
    C.preflight()
    take_lock()
    R = C.results()
    say(f"Queue worker started ({VERSION}). Ollama is up. " +
        ("Checking for new problems every 30 seconds." if args.watch else "Working through the queue once."))
    idle_since = None
    while True:
        p = R.execute("SELECT * FROM problems WHERE status IN ('running','queued','failed') AND "
                      "(status!='failed' OR ?) ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, queued_at, pid "
                      "LIMIT 1", (int(args.retry_failed),)).fetchone()
        if not p:
            if not args.watch:
                say("Queue empty.")
                return
            now = time.time()
            if idle_since is None:
                say("Queue empty. Waiting for new problems...")
                idle_since = last_note = now
            elif now - last_note >= 1800:      # a reminder every 30 minutes that it is alive
                say(f"Still waiting: no problems in the queue (idle {int((now - idle_since) / 60)} min).")
                last_note = now
            heartbeat()
            time.sleep(30)                     # --watch: keep waiting for new problems
            continue
        idle_since = None
        d = json.loads(p["definition"])
        waiting = R.execute("SELECT COUNT(*) FROM problems WHERE status='queued' AND pid!=?", (p["pid"],)).fetchone()[0]
        say(f"{'Resuming' if p['status'] == 'running' else 'Picked up'} problem {p['pid']}: \"{d.get('title', '')}\" "
            f"(submitted by {p['submitted_by'] or '?'}, queued {p['queued_at'] or '?'}). {waiting} more waiting.")
        t0 = time.time()
        tries = 0
        while True:
            try:
                run_problem(R, p)
                n = R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND final_about='yes'", (p["pid"],)).fetchone()[0]
                e = R.execute("SELECT COUNT(*) FROM explanations WHERE pid=? AND origin='revised'", (p["pid"],)).fetchone()[0]
                say(f"Finished problem {p['pid']} in {(time.time() - t0) / 60:.0f} min: {n} accounts about the problem, "
                    f"{e} hikers' explanations.")
                break
            except Exception as ex:
                tries += 1
                log(R, p["pid"], "error", f"{type(ex).__name__}: {ex}")
                if tries >= 3:
                    setp(R, p["pid"], status="failed", error=f"{type(ex).__name__}: {ex}")
                    say(f"Problem {p['pid']} FAILED after 3 tries. Fix the cause, then run continue_failed.bat.")
                    break
                say(f"Error on try {tries} of 3; trying again in 30 seconds.")
                time.sleep(30)
                p = R.execute("SELECT * FROM problems WHERE pid=?", (p["pid"],)).fetchone()
        if args.once:
            return


def cmd_draft(args):
    C.preflight((C.CHAT_MODEL,))
    R = C.results()
    d = draft_definition(args.text)
    R.execute("INSERT INTO problems (created, submitted_by, raw_text, definition, status) VALUES (?,?,?,?,?)",
              (C.now(), args.who, args.text, json.dumps(d, ensure_ascii=False), "draft"))
    R.commit()
    pid = R.execute("SELECT MAX(pid) FROM problems").fetchone()[0]
    print(f"Draft saved as problem {pid}:\n" + json.dumps(d, indent=1, ensure_ascii=False))


def cmd_add(args):
    d = json.load(open(args.file, encoding="utf-8"))
    check_definition(d)
    R = C.results()
    R.execute("INSERT INTO problems (created, submitted_by, raw_text, definition, status, queued_at) VALUES (?,?,?,?,?,?)",
              (C.now(), args.who, d.get("raw_text", ""), json.dumps(d, ensure_ascii=False), "queued", C.now()))
    R.commit()
    print(f"Queued as problem {R.execute('SELECT MAX(pid) FROM problems').fetchone()[0]}: {d['title']}")


def cmd_queue(args):
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    check_definition(json.loads(p["definition"]))
    setp(R, args.pid, status="queued", queued_at=C.now())
    print(f"Problem {args.pid} queued.")


def cmd_reset(args):
    """Clear a problem's results (selection, options found, judgments, explanations) and queue it again.
    The manager's own words, the definition and any manager's explanations are kept."""
    waited = 0
    while lock_is_live():
        if waited == 0:
            print("The queue worker was running recently. If its window is still open, close it (Ctrl+C). "
                  "Waiting until its lock is 3 minutes old...")
        if waited >= 240:
            raise SystemExit("STOP: the queue worker is still running. Close its window, then run this again.")
        time.sleep(15)
        waited += 15
    R = C.results()
    p = R.execute("SELECT * FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    d = json.loads(p["definition"])
    if d.get("options_origin") and not is_pass_mode(d):   # options found in the journals are found again
        for k in ("options", "options_origin"):
            d.pop(k, None)
    d.pop("panels", None)                             # lens panels are rebuilt from the readings
    tp = os.path.join(C.TRACE_DIR, f"problem_{args.pid}.jsonl")
    if os.path.exists(tp):                            # keep the earlier run's trace, start a fresh one
        os.replace(tp, tp.replace(".jsonl", f".reset-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"))
    for t in ("search", "mentions", "rounds", "explanations", "assignments", "assigned", "audits"):
        R.execute(f"DELETE FROM {t} WHERE pid=?", (args.pid,))
    R.execute("UPDATE problems SET definition=?, status='queued', queued_at=?, started=NULL, finished=NULL, stage=NULL, "
              "progress=NULL, error=NULL, base_version=NULL, pipeline_version=NULL WHERE pid=?",
              (json.dumps(d, ensure_ascii=False), C.now(), args.pid))
    R.commit()
    log(R, args.pid, "reset", "results cleared; queued again")
    print(f"Problem {args.pid} reset and queued.")


def cmd_delete(args):
    """Remove a problem and everything the pipeline made for it (e.g. one submitted twice). Its trace is kept,
    renamed. Asks for the problem's number again before deleting."""
    if lock_is_live():
        raise SystemExit("STOP: the queue worker is running. Close its window, then run this again.")
    R = C.results()
    p = R.execute("SELECT pid, definition, status FROM problems WHERE pid=?", (args.pid,)).fetchone()
    if not p:
        raise SystemExit("No such problem.")
    title = json.loads(p["definition"]).get("title", "")
    if input(f'Delete problem {args.pid}, "{title}" ({p["status"]})? Type its number to confirm: ').strip() != str(args.pid):
        raise SystemExit("Not deleted.")
    for t in [r[0] for r in R.execute("SELECT name FROM sqlite_master WHERE type='table'")]:
        cols = [c[1] for c in R.execute(f"PRAGMA table_info({t})")]
        if "pid" in cols:
            R.execute(f"DELETE FROM {t} WHERE pid=?", (args.pid,))
    R.commit()
    tp = os.path.join(C.TRACE_DIR, f"problem_{args.pid}.jsonl")
    if os.path.exists(tp):
        os.replace(tp, tp.replace(".jsonl", f".deleted-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"))
    print(f"Problem {args.pid} deleted. Run publish.bat so the page drops it too.")


def cmd_trace(args):
    """Print model calls from a problem's trace, readably: all of them, one account's, or the last N."""
    tp = os.path.join(C.TRACE_DIR, f"problem_{args.pid}.jsonl")
    if not os.path.exists(tp):
        raise SystemExit(f"No trace for problem {args.pid} (traces start with pipeline 1.4).")
    shown = []
    for line in open(tp, encoding="utf-8"):
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue                                   # a line still being written
        if args.aid and x.get("aid") != args.aid:
            continue
        if args.step and args.step.lower() not in x.get("step", "").lower():
            continue
        shown.append(x)
    if args.last:
        shown = shown[-args.last:]
    for x in shown:
        print("=" * 100)
        print(f"{x['time']}  {x['step']}  {x.get('aid') or ''}  attempt {x['attempt']}  {x['outcome']}  "
              f"{x.get('seconds')} s")
        print("-" * 40 + " asked " + "-" * 40)
        print(x["prompt"])
        print("-" * 40 + " answered " + "-" * 37)
        print(x.get("answer"))
    print(f"\n{len(shown)} calls shown")


def cmd_status(args):
    R = C.results()
    for p in R.execute("SELECT pid, status, queued_at, stage, progress, definition, error FROM problems ORDER BY pid"):
        print(f"{p['pid']:>3}  {p['status']:<8} {json.loads(p['definition'])['title'][:50]:<50} "
              f"{p['progress'] or ''} {('ERROR ' + p['error']) if p['error'] else ''}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("draft"); a.add_argument("text"); a.add_argument("--who", default="manager"); a.set_defaults(f=cmd_draft)
    a = sub.add_parser("add"); a.add_argument("file"); a.add_argument("--who", default="research team"); a.set_defaults(f=cmd_add)
    a = sub.add_parser("queue"); a.add_argument("pid", type=int); a.set_defaults(f=cmd_queue)
    a = sub.add_parser("run"); a.add_argument("--once", action="store_true")
    a.add_argument("--watch", action="store_true", help="keep running and pick up new problems as they are queued")
    a.add_argument("--retry-failed", action="store_true"); a.set_defaults(f=cmd_run)
    a = sub.add_parser("reset"); a.add_argument("pid", type=int); a.set_defaults(f=cmd_reset)
    a = sub.add_parser("delete"); a.add_argument("pid", type=int); a.set_defaults(f=cmd_delete)
    a = sub.add_parser("split"); a.add_argument("pid", type=int); a.set_defaults(f=cmd_split)
    a = sub.add_parser("summarize"); a.add_argument("pid", type=int); a.add_argument("--redo", action="store_true")
    a.set_defaults(f=cmd_summarize)
    a = sub.add_parser("trace"); a.add_argument("pid", type=int); a.add_argument("--aid")
    a.add_argument("--step", help='e.g. "judge", "options", "propose", "assign"'); a.add_argument("--last", type=int)
    a.set_defaults(f=cmd_trace)
    a = sub.add_parser("status"); a.set_defaults(f=cmd_status)
    a = sub.add_parser("situation"); a.add_argument("pid", type=int); a.add_argument("file"); a.set_defaults(f=cmd_situation)
    a = sub.add_parser("reread"); a.add_argument("pid", type=int); a.add_argument("groups"); a.add_argument("file", nargs="?")
    a.set_defaults(f=cmd_reread)
    a = sub.add_parser("rejudge"); a.add_argument("pid", type=int); a.add_argument("options"); a.add_argument("--drop", default="")
    a.set_defaults(f=cmd_rejudge)
    a = sub.add_parser("audit"); a.add_argument("pid", type=int); a.set_defaults(f=cmd_audit)
    a = sub.add_parser("elsewhere"); a.add_argument("pid", type=int); a.set_defaults(f=cmd_elsewhere)
    a = sub.add_parser("lens"); a.add_argument("file"); a.add_argument("--by", default="research team")
    a.set_defaults(f=cmd_lens)
    args = ap.parse_args()
    print(VERSION)
    args.f(args)
