"""manager.py: testing a manager's own explanation against a problem's hiker accounts (view 4).

Version 1.0 (2026-11-28). A manager writes an explanation (a hiker motivation, an existing measure, or a new idea).
The model first restates it as a claim the journals could show, then reads every account about the problem that
gives a reason, newest year first, and labels each: fits, goes against, or doesn't address it, quoting the hiker.

Runs in a background thread of the web server, one explanation at a time, so the manager sees results fill in
within minutes. While it runs, the queue worker pauses between batches (file manager_job.busy), so a long problem
run never makes a manager wait. Every model call is traced like the pipeline's (traces/problem_<pid>.jsonl).
"""
import json, os, threading, time
from concurrent.futures import ThreadPoolExecutor

import common as C
import pipeline as P

KINDS = ["Hiker motivation", "Existing intervention", "New idea"]
BUSY = os.path.join(C.APP, "manager_job.busy")
LABELS = ["fits", "goes against", "doesn't address it"]

# The intervention list lives in the labeling scripts; the same names are kept here.
INTERVENTIONS = ["Designated campsite or tent pad", "Shelter", "Food storage: bear box, cable or pole", "Privy",
                 "Water source developed or marked", "Trail or site hardening, relocation or closure of a site",
                 "Sign or kiosk", "Ridgerunner, caretaker or ranger contact", "App, guidebook or website information",
                 "Leave No Trace or other outreach", "Permit or reservation", "Fee",
                 "Camping restriction, such as designated sites only", "Gear requirement, such as canisters",
                 "Fire ban or restriction", "Area closure", "Enforcement: warning, ticket, patrol"]
RESTATE_SCHEMA = {"type": "object", "properties": {
    "restated": {"type": "string"},
    "can_show": {"type": "string", "enum": ["yes", "partly", "no"]},
    "caution": {"type": "string"},
    "measures": {"type": "array", "maxItems": 3, "items": {"type": "string", "enum": INTERVENTIONS}}},
    "required": ["restated", "can_show", "caution", "measures"]}
JUDGE_SCHEMA = {"type": "object", "properties": {
    "label": {"type": "string", "enum": LABELS},
    "words": {"type": "string"}, "why": {"type": "string"}},
    "required": ["label", "words", "why"]}

_lock = threading.Lock()
_wake = threading.Event()


def restate(d, kind, text):
    prompt = f"""{P.definition_text(d)}

A trail manager tested their own explanation against hikers' journals. Kind: {kind}.
<manager>
{text}
</manager>

- restated: one plain sentence the journals could confirm or contradict: a claim about why hikers make this
  choice, or about what a measure does to their choice. Keep the manager's meaning; do not add to it.
- can_show: can hikers' own journal accounts show this? "no" if it is about something hikers rarely write
  (e.g. whether they knew a rule they never mention, or what happens when nobody is there); "partly" if only some.
- caution: if can_show is not "yes", one short sentence a manager should keep in mind; otherwise "".
- measures: the management measures this explanation is about, if any (empty list if none)."""
    return C.chat(prompt, RESTATE_SCHEMA, num_predict=400, step="manager restate")


def judge_one(d, restated, aid):
    rec, meta, ctx, text = P.account_block(C.base_local(), aid, width=600)
    prompt = f"""{P.definition_text(d)}

A trail manager's explanation: "{restated}"
Does this hiker account fit it, go against it, or not address it?
- "fits": what the hiker says supports the manager's explanation for their choice.
- "goes against": what the hiker says shows a different reason or contradicts it.
- "doesn't address it": the account says nothing either way. Silence is not evidence.
- words: the shortest EXACT phrase from the passage (at most 25 words) that shows it, or "" if it doesn't address it.
- why: at most 12 words.

RECORD
{rec}
{meta}

<passage>
{ctx}
</passage>"""
    out = C.chat(prompt, JUDGE_SCHEMA, num_predict=250, step="manager judge", aid=aid)
    out["words_check"] = C.words_check(out["words"], text) if out["words"] else "missing"
    return out


def _accounts(R, pid):
    """Every account about the problem that gives a reason, newest year first, known place first."""
    return [r["aid"] for r in R.execute(
        "SELECT aid FROM mentions WHERE pid=? AND final_about='yes' AND reason_stated=1 "
        "ORDER BY year DESC, (region IS NULL OR region='Region unknown'), aid", (pid,))]


def run_job(R, h):
    pid, hid = h["pid"], h["hid"]
    d = json.loads(R.execute("SELECT definition FROM problems WHERE pid=?", (pid,)).fetchone()[0])
    C.TRACE["pid"] = pid
    if not h["restated"]:
        out = restate(d, h["kind"], h["raw_text"])
        R.execute("UPDATE hypotheses SET restated=?, can_show=? WHERE hid=?",
                  (out["restated"].strip(), json.dumps({"can_show": out["can_show"], "caution": out["caution"],
                                                        "measures": out["measures"]}), hid))
        R.commit()
        restated = out["restated"].strip()
    else:
        restated = h["restated"]
    done = {r[0] for r in R.execute("SELECT aid FROM hyp_judgments WHERE hid=?", (hid,))}
    todo = [a for a in _accounts(R, pid) if a not in done]
    print(f"[{C.now()}] Manager's explanation {hid} (problem {pid}, {h['who']}): judging {len(todo)} accounts", flush=True)
    with ThreadPoolExecutor(C.WORKERS) as pool:
        for k in range(0, len(todo), 30):
            open(BUSY, "w").write(str(hid))                    # keep the queue worker paused while this runs
            batch = todo[k:k + 30]
            outs = list(pool.map(lambda a: _safe(d, restated, a), batch))   # model calls first, then a short write
            for aid, out in zip(batch, outs):
                if out:
                    R.execute("INSERT OR REPLACE INTO hyp_judgments VALUES (?,?,?,?,?,?,?,?)",
                              (hid, aid, out["label"], out["words"], out["words_check"], out["why"], C.CHAT_MODEL,
                               C.now()))
            R.commit()
    R.execute("UPDATE hypotheses SET status='done' WHERE hid=?", (hid,))
    R.commit()
    print(f"[{C.now()}] Manager's explanation {hid} finished", flush=True)


def _safe(d, restated, aid):
    try:
        return judge_one(d, restated, aid)
    except Exception:
        return None


def worker():
    """Background thread: runs queued manager explanations one at a time."""
    while True:
        try:
            R = C.results()
            h = R.execute("SELECT * FROM hypotheses WHERE status IN ('judging','queued') ORDER BY "
                          "CASE status WHEN 'judging' THEN 0 ELSE 1 END, hid LIMIT 1").fetchone()
            if h:
                R.execute("UPDATE hypotheses SET status='judging' WHERE hid=?", (h["hid"],))
                R.commit()
                try:
                    run_job(R, dict(h))
                except Exception as ex:
                    R.execute("UPDATE hypotheses SET status='failed' WHERE hid=?", (h["hid"],))
                    R.commit()
                    print(f"[{C.now()}] Manager's explanation {h['hid']} FAILED: {type(ex).__name__}: {ex}", flush=True)
                continue
            if os.path.exists(BUSY):
                os.remove(BUSY)                                # nothing left: the queue worker may go on
        except Exception as ex:
            print(f"[{C.now()}] manager job runner: {type(ex).__name__}: {ex}", flush=True)
        _wake.wait(15)
        _wake.clear()


def start():
    with _lock:
        if not getattr(start, "started", False):
            if os.path.exists(BUSY):
                os.remove(BUSY)
            threading.Thread(target=worker, daemon=True, name="manager-jobs").start()
            start.started = True


def submit(pid, who, kind, text, entered_at="after hikers' explanations"):
    R = C.results()
    R.execute("INSERT INTO hypotheses (pid, created, who, kind, raw_text, status, entered_at) VALUES (?,?,?,?,?,?,?)",
              (pid, C.now(), who, kind, text, "queued", entered_at))
    R.commit()
    hid = R.execute("SELECT MAX(hid) FROM hypotheses").fetchone()[0]
    _wake.set()
    return hid
