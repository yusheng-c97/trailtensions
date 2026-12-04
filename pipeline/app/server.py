"""server.py: the TrailTensions web app.

Version 0.3 (2026-11-28): password sign-in on every API call (auth.py), CORS for the GitHub Pages address in
deploy.json, /api/health for the page's online/offline banner, and the page served from /web/ with relative
paths so the same files work locally and on GitHub Pages.
0.4: view 3, hikers' explanations: ranking under the time filter, two-sided bars, accounts per explanation with the
hiker's own words, summary ticks per signed-in manager, measures mentioned (shelter rule). "Doesn't fit" removals
were dropped for now (Nov 28): counts never depend on removals. 0.6: the Summary tab (written on request from ticked explanations, numbers checked, quick-scan labels by the
fixed rule) and export of every tab.
0.5: view 4, the manager's explanation: test explanations (background job, newest first), runs per manager,
compare with the previous run and with hikers' explanations, accounts that mention the measure.
0.4.3: three sides (kept because of the rule / rule
not involved / departed), accounts without a stated reason counted per side, and the problem's "Since" applied in views.
0.2: problems page (submit, confirm, queue, progress) and view 1 (raw entries) with the time filter, counts with
denominators, and HTML / PDF export. Views 3, 4 and the summary come next.

Usage:  py -3.13 -m pip install fastapi uvicorn      (once)
        py -3.13 -X utf8 auth.py add <name> --admin    (once: an account to sign in with)
        py -3.13 -X utf8 server.py                     then open http://127.0.0.1:8765
The server only listens on this computer (127.0.0.1). From the internet it is reached through Tailscale Funnel
(start_app.bat), which forwards HTTPS to this port.
"""
import argparse, hashlib, json, os, re, sqlite3, threading, time
from contextlib import closing

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from collections import Counter

import auth as A
import common as C
import manager as M
import summary as S
import pipeline as P

VERSION = "server 0.6.1"
MIN_N = 30                       # below this many accounts a view warns and stops ranking
REGIONS = ["Southeast", "Virginia", "Mid-Atlantic", "New England"]
STATIC = os.path.join(C.APP, "web")
app = FastAPI(title="TrailTensions", docs_url=None, redoc_url=None, openapi_url=None)
_lock = threading.Lock()

# ── Who may call the API from a browser on another address (the GitHub Pages site) ──
DEPLOY = os.path.join(C.APP, "deploy.json")       # {"allowed_origins": ["https://<you>.github.io"]}
try:
    ORIGINS = [o.rstrip("/") for o in json.load(open(DEPLOY, encoding="utf-8")).get("allowed_origins", [])]
except (OSError, ValueError):
    ORIGINS = []
OPEN_PATHS = {"/api/health", "/api/login"}         # everything else under /api needs a signed-in user
MAX_BODY = 200_000                                 # bytes; nothing the page sends is bigger


VERBOSE = os.environ.get("TT_VERBOSE") == "1"     # set TT_VERBOSE=1 to print every request


def ev(msg):
    """A progress line in the app window, with the time."""
    print(f"[{C.now()}] {msg}", flush=True)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Prints server errors and slow requests (and, with TT_VERBOSE=1, every request)."""
    t0 = time.time()
    try:
        resp = await call_next(request)
    except Exception as ex:
        ev(f"ERROR {request.method} {request.url.path}: {type(ex).__name__}: {ex}")
        raise
    dt = time.time() - t0
    who = getattr(request.state, "user", {}).get("username", "-") if hasattr(request.state, "user") else "-"
    if resp.status_code >= 500 or dt > 10 or (VERBOSE and request.url.path.startswith("/api/")):
        ev(f"{request.method} {request.url.path} -> {resp.status_code} in {dt:.1f}s ({who})")
    return resp


@app.middleware("http")
async def require_sign_in(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and request.method != "OPTIONS":
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse({"detail": "Request too large."}, status_code=413)
        if path not in OPEN_PATHS:
            auth = request.headers.get("authorization", "")
            user = A.user_for(auth[7:].strip() if auth.lower().startswith("bearer ") else "")
            if not user:
                return JSONResponse({"detail": "Please sign in."}, status_code=401)
            request.state.user = user
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else resp.headers.get("Cache-Control", "no-cache")
    return resp


# added after the sign-in check, so it runs first: browsers get CORS answers even for 401s
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"],
                   max_age=600)


def R():
    return C.results()


def hiker_label(journal_key, row):
    """A stable anonymous label per journal (never the author's name)."""
    h = hashlib.sha1(str(journal_key or row).encode()).hexdigest()
    return "Hiker " + h[:4].upper()


# ── Filters (shared by every view; they re-count, never rebuild) ──
def parse_filters(q, d=None):
    years, region = q.get("years", "all"), q.get("region", "all")
    where, args, label = [], [], []
    regs = P.regions_of(d) if d else []
    if regs:                     # the problem's own regions: accounts known to be elsewhere are left out
        where.append(f"(m.region IN ({','.join('?' * len(regs))}) OR m.region IS NULL OR m.region='Region unknown' "
                     f"OR m.kind='elsewhere')")   # pass-through problems: accounts from elsewhere, shown marked
        args += regs
    since = P.since_of(d) if d else None
    if since:                    # the problem's "Since": earlier years are never part of its results
        where.append("m.year >= ?"); args.append(since)
    if years.startswith("p:"):
        a, b = map(int, years[2:].split("-"))
        where.append("m.year BETWEEN ? AND ?"); args += [a, b]; label.append(f"{a}–{b}")
    elif years.startswith("last:"):
        n = max(1, int(years[5:]))
        where.append("m.year >= ?"); args.append(2025 - n + 1); label.append(f"last {n} years ({2025 - n + 1}–2025)")
    elif years.startswith("since:"):
        y = int(years[6:])
        where.append("m.year >= ?"); args.append(y); label.append(f"since {y}")
    else:
        label.append(f"since {since}" if since else "all years")
    if region == "unknown":
        where.append("(m.region IS NULL OR m.region='Region unknown')"); label.append("region unknown")
    elif region in REGIONS:
        where.append("m.region = ?"); args.append(region); label.append(region)
    else:
        label.append(", ".join(regs) if regs else "whole trail")
    return (" AND " + " AND ".join(where)) if where else "", args, ", ".join(label)


def since_year(d):
    return P.since_of(d)


# ── Sign-in and health ──
def client_ip(request):
    return (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "")).split(",")[0].strip()


@app.post("/api/login")
async def api_login(req: Request):
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(400, "Send a username and password.")
    name = str(body.get("username", ""))[:64]
    try:
        token, user = A.login(name, str(body.get("password", ""))[:256], client_ip(req))
    except ValueError as ex:
        ev(f"Sign-in refused for \"{name}\" from {client_ip(req)}: {ex}")
        raise HTTPException(401, str(ex))
    ev(f"{user['name']} ({user['username']}) signed in from {client_ip(req)}")
    return {"token": token, "user": user, "days": A.SESSION_DAYS}


@app.post("/api/logout")
def api_logout(request: Request):
    A.logout(request.headers.get("authorization", "")[7:].strip())
    return {"ok": True}


@app.get("/api/me")
def api_me(request: Request):
    return request.state.user


@app.get("/api/health")
def health():
    """Open to anyone, so it says nothing about the data: only whether the server and the worker are up."""
    lock = os.path.join(C.APP, "worker.lock")
    age = time.time() - os.path.getmtime(lock) if os.path.exists(lock) else None
    with closing(R()) as r:
        running = r.execute("SELECT COUNT(*) FROM problems WHERE status='running'").fetchone()[0]
        queued = r.execute("SELECT COUNT(*) FROM problems WHERE status='queued'").fetchone()[0]
    return {"ok": True, "version": VERSION, "worker": "offline" if age is None or age > 180 else "running",
            "busy": bool(running), "queued": queued}


# ── API ──
@app.get("/api/meta")
def meta():
    with closing(C.base()) as b:
        m = dict(b.execute("SELECT key, value FROM meta").fetchall())
    return {"version": VERSION, "base_version": m["base_version"], "regions": REGIONS, "min_n": MIN_N,
            "periods": [f"{a}-{b}" for a, b in C.PERIODS]}


@app.get("/api/problems")
def problems():
    with closing(R()) as r:
        out = []
        for p in r.execute("SELECT * FROM problems ORDER BY pid DESC"):
            d = json.loads(p["definition"] or "{}")
            n = r.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND final_about='yes'", (p["pid"],)).fetchone()[0]
            ahead = r.execute("SELECT COUNT(*) FROM problems WHERE status='queued' AND queued_at < ?",
                              (p["queued_at"] or "",)).fetchone()[0] if p["status"] == "queued" else None
            judged = r.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND about IS NOT NULL", (p["pid"],)).fetchone()[0]
            out.append({"pid": p["pid"], "title": d.get("title", ""), "status": p["status"], "created": p["created"],
                        "readable": judged > 0 and bool(d.get("options")),
                        "submitted_by": p["submitted_by"], "progress": p["progress"], "accounts": n,
                        "queue_ahead": ahead, "error": p["error"]})
        return out


@app.post("/api/problems/draft")
async def draft(req: Request):
    body = await req.json()
    who = req.state.user["name"]
    text = str(body.get("text", "")).strip()
    if len(text) < 10:
        raise HTTPException(400, "Describe the problem in a sentence or two.")
    ev(f"New problem from {who}: writing it up with the model... \"{text[:80]}{'...' if len(text) > 80 else ''}\"")
    t0 = time.time()

    def _write():
        with _lock:                               # one stage-1 draft at a time
            return P.draft_definition(text)
    try:                                          # in a worker thread: the rest of the site keeps answering meanwhile
        d = await run_in_threadpool(_write)
    except RuntimeError as ex:
        ev(f"Write-up FAILED after {time.time() - t0:.0f}s: {ex}")
        raise HTTPException(503, "The model could not write it up just now (" + str(ex)[:120] + "). Try again in a minute.")
    if isinstance(body.get("regions"), list):          # the manager's own choices win over the draft's guess
        d["regions"] = [x for x in body["regions"] if x in REGIONS]
        d.pop("region", None)
    if str(body.get("since") or "").isdigit():
        d["since"] = str(body["since"])
    with closing(R()) as r:
        r.execute("INSERT INTO problems (created, submitted_by, raw_text, definition, status) VALUES (?,?,?,?,?)",
                  (C.now(), who, text, json.dumps(d, ensure_ascii=False), "draft"))
        r.commit()
        pid = r.execute("SELECT MAX(pid) FROM problems").fetchone()[0]
    ev(f"Draft {pid} written in {time.time() - t0:.0f}s: \"{d.get('title', '')}\" (waiting for {who} to check it)")
    return {"pid": pid, "definition": d}


@app.get("/api/problems/{pid}")
def problem(pid: int):
    with closing(R()) as r:
        p = r.execute("SELECT * FROM problems WHERE pid=?", (pid,)).fetchone()
        if not p:
            raise HTTPException(404, "No such problem")
        logs = [dict(x) for x in r.execute("SELECT time, stage, message FROM log WHERE pid=? ORDER BY rowid DESC LIMIT 12",
                                           (pid,))]
        return {**{k: p[k] for k in p.keys() if k != "definition"}, "definition": json.loads(p["definition"]),
                "log": logs}


@app.put("/api/problems/{pid}")
async def edit_problem(pid: int, req: Request):
    d = (await req.json())["definition"]
    with closing(R()) as r:
        p = r.execute("SELECT status FROM problems WHERE pid=?", (pid,)).fetchone()
        if not p or p["status"] != "draft":
            raise HTTPException(400, "Only a draft can be edited.")
        r.execute("UPDATE problems SET definition=? WHERE pid=?", (json.dumps(d, ensure_ascii=False), pid))
        r.commit()
    return {"ok": True}


@app.post("/api/problems/{pid}/queue")
def queue(pid: int, request: Request):
    with closing(R()) as r:
        p = r.execute("SELECT * FROM problems WHERE pid=?", (pid,)).fetchone()
        if not p or p["status"] != "draft":
            raise HTTPException(400, "Only a draft can be queued.")
        try:
            P.check_definition(json.loads(p["definition"]))
        except SystemExit as ex:
            raise HTTPException(400, str(ex).replace("STOP: ", ""))
        r.execute("UPDATE problems SET status='queued', queued_at=? WHERE pid=?", (C.now(), pid))
        r.commit()
        ahead = r.execute("SELECT COUNT(*) FROM problems WHERE status IN ('queued','running') AND pid!=?", (pid,)).fetchone()[0]
        title = json.loads(p["definition"]).get("title", "")
    ev(f"Problem {pid} \"{title}\" sent to the queue by {request.state.user['name']}; {ahead} ahead of it.")
    return {"ok": True}


@app.get("/api/p/{pid}/counts")
def counts(pid: int, request: Request):
    with closing(R()) as r:
        d = json.loads(r.execute("SELECT definition FROM problems WHERE pid=?", (pid,)).fetchone()[0])
        w, a, label = parse_filters(dict(request.query_params), d)
        base = f"FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND COALESCE(m.kind,'')!='elsewhere'{w}"
        away = r.execute(f"SELECT COUNT(*) FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND m.kind='elsewhere'{w}",
                         (pid, *a)).fetchone()[0]
        n = r.execute(f"SELECT COUNT(*) {base}", (pid, *a)).fetchone()[0]
        g = lambda col: dict(r.execute(f"SELECT {col}, COUNT(*) {base} GROUP BY 1", (pid, *a)).fetchall())
        judged = r.execute("SELECT COUNT(*), SUM(final_about='no'), SUM(final_about='unsure') FROM mentions "
                           "WHERE pid=? AND about IS NOT NULL", (pid,)).fetchone()
        entries = r.execute(f"SELECT COUNT(DISTINCT m.row) {base}", (pid, *a)).fetchone()[0]
        unknown = r.execute(f"SELECT COUNT(*) {base} AND (m.region IS NULL OR m.region='Region unknown')", (pid, *a)).fetchone()[0]
        return {"filter": label, "accounts": n, "entries": entries, "small": n < MIN_N, "place_unknown": unknown,
                "by_option": g("m.final_option"), "own": g("m.own_experience"), "stated": g("m.reason_stated"),
                "rule": g("m.rule_applies"),
                "by_period": dict(r.execute(f"SELECT m.year, COUNT(*) {base} GROUP BY 1", (pid, *a)).fetchall()),
                "by_region": g("COALESCE(m.region,'Region unknown')"),
                "selected": judged[0], "rejected": judged[1] or 0, "unsure": judged[2] or 0,
                "options": d.get("options") or [], "since": since_year(d), "region": P.region_of(d), "regions": P.regions_of(d),
                "option_sides": side_of(d), "side_labels": side_labels(d), "passes": pass_overview(r, pid, d, w, a),
                "checks": checks_of(r, pid, d), "elsewhere": away}


# ── View 3: hikers' explanations ──
SHELTER_COUNTS = {"complied but complained", "worked around it", "ignored it", "praised it", "it was missing or broken"}


def measures_of(ivs):
    """Interventions an account mentions. A shelter counts only when something happened with it (full, avoided,
    closed, crowded), not when it is just where the hiker slept (guideline: shelter rule)."""
    out = []
    for v in ivs or []:
        if v.get("type") == "Shelter" and v.get("what_happened") not in SHELTER_COUNTS:
            continue
        if v.get("type") and v["type"] != "Other":
            out.append(v["type"])
    return out


MOJIBAKE = re.compile(r"(?<=[A-Za-z])[¢’´](?=[a-z])")


def clean_text(t):
    """Display only: journal text scraped with a wrong encoding shows "don¢t" for "don't"."""
    return MOJIBAKE.sub("'", t) if isinstance(t, str) else t


def account_interventions(aids, evidence=None):
    """{aid: [intervention types]} from the base (v2 behaviors and decision moments). If a dict is passed as
    evidence, it is filled with {aid: the hiker's words the account was labeled from}."""
    out = {}
    beh = [a for a in aids if a.startswith("v2:")]
    mom = [a for a in aids if not a.startswith("v2:")]
    with closing(C.base()) as b:
        for col, table, ids in (("bid", "behaviors", beh), ("mid", "moments", mom)):
            for k in range(0, len(ids), 900):
                chunk = ids[k:k + 900]
                for x in b.execute(f"SELECT {col} AS id, interventions, evidence FROM {table} WHERE {col} IN "
                                   f"({','.join('?' * len(chunk))})", chunk):
                    if evidence is not None:
                        evidence[x["id"]] = clean_text(x["evidence"])
                    try:
                        out[x["id"]] = measures_of(json.loads(x["interventions"] or "[]"))
                    except ValueError:
                        out[x["id"]] = []
    return out


def short_label(label):
    return re.sub(r"\s*\([^)]*\)", "", label or "").strip()


def side_of(d):
    """Which side each option counts on: kept to the norm, departed, "neutral" = the alternative (the hiker took
    another way and the rule played no part, e.g. a hostel night at Neels Gap), or other."""
    return {o["id"]: P.option_side(o) for o in d.get("options") or []}


def account_side(sides, opt, rule_applies):
    """An account's side. Departing where the rule did not apply (before it existed, out of season) is not a
    departure: it goes with "other"."""
    k = sides.get(opt, "other")
    return "other" if k == "broke" and rule_applies == "no" else k


def side_labels(d):
    if P.is_lens_mode(d) and d["lens"].get("sides"):
        return {**{"other": "Not said or unclear"}, **d["lens"]["sides"]}
    if P.is_pass_mode(d):
        return {"kept": "Kept to the rule", "broke": "Departed from the rule",
                "neutral": "Alternative: stayed outside the section for other reasons",
                "other": f"Camped inside, {d['situation']['topic']} not mentioned, or unclear"}
    return {"kept": "Kept to the norm", "broke": "Departed from the norm",
            "neutral": "Alternative: no sign the rule mattered", "other": "Something else, unclear, or rule not in force"}


def checks_of(r, pid, d):
    """The accuracy check (pipeline 1.8): per option, how many of the re-read accounts the second reading agreed on."""
    rows = r.execute("SELECT option, COUNT(*) AS n, SUM(agree) AS k FROM audits WHERE pid=? GROUP BY option",
                     (pid,)).fetchall()
    if not rows:
        return None
    label = {o["id"]: o["label"] for o in d.get("options") or []}
    out = [{"option": x["option"], "label": label.get(x["option"], x["option"]), "n": x["n"], "agree": x["k"] or 0,
            "low": x["n"] >= 5 and (x["k"] or 0) / x["n"] < P.AUDIT_WARN} for x in rows]
    order = [o["id"] for o in d.get("options") or []]
    return sorted(out, key=lambda x: order.index(x["option"]) if x["option"] in order else 99)


def pass_overview(r, pid, d, w, a):
    """Pass-through problems: every hiker who passed the section, by where they slept and what they say."""
    if not P.is_pass_mode(d):
        return None
    c = dict(r.execute(f"SELECT m.final_option, COUNT(*) FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND "
                       f"m.own_experience=1 AND COALESCE(m.kind,'')!='elsewhere'{w} GROUP BY 1", (pid, *a)).fetchall())
    obs = dict(r.execute(f"SELECT m.final_option, COUNT(*) FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND "
                         f"m.own_experience=0{w} GROUP BY 1", (pid, *a)).fetchall())
    equipped = 0
    for x in r.execute(f"SELECT m.detail FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND m.own_experience=1 "
                       f"AND m.final_option IN ('out_alt','out_none'){w}", (pid, *a)):
        equipped += (json.loads(x["detail"] or "{}").get("equipped") == "yes")
    S = d["situation"]
    problems = []                   # trouble with the topic, inside or outside the section: shown, never counted
    for x in r.execute(f"SELECT m.row, m.year, m.final_option, m.detail FROM mentions m WHERE m.pid=? AND m.final_about='yes' "
                       f"AND m.own_experience=1 AND COALESCE(m.kind,'')!='elsewhere'{w} ORDER BY m.year DESC, m.row", (pid, *a)):
        det = json.loads(x["detail"] or "{}")
        if (det.get("problem") or "").strip():
            problems.append({"row": x["row"], "year": x["year"], "group": x["final_option"],
                             "place": det.get("place") or "", "problem": det["problem"].strip()})
    return {"total": sum(c.values()), "unclear": c.get("unclear", 0), "problems": problems,
            "inside": {k: c.get(k, 0) for k in ("in_ok", "in_dep", "in_none")},
            "outside": {k: c.get(k, 0) for k in ("out_rule", "out_risk", "out_alt", "out_none")},
            "alt_equipped": equipped, "observed": {"kept": obs.get("in_ok", 0), "departed": obs.get("in_dep", 0)},
            "section": S["description"], "comply": S["comply"], "depart": S["depart"], "topic": S["topic"],
            "equipment": S.get("equipment") or "", "risk": P.risk_of(S)}


def _ex_data(r, pid, d, q, who):
    w, a, label = parse_filters(q, d)
    keeps = {o["id"]: bool(o.get("keeps_norm")) for o in d.get("options") or []}
    ms = {x["aid"]: dict(x) for x in r.execute(
        f"SELECT m.aid, m.row, m.year, m.region, m.final_option, m.own_experience, m.rule_applies, m.summary, m.detail, m.kind "
        f"FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND m.reason_stated=1{w}", (pid, *a))}
    removed = set()                 # "Doesn't fit" is off for now; the removals table stays for later
    asg = [dict(x) for x in r.execute("SELECT aid, eid, rank, words, words_check FROM assignments WHERE pid=?", (pid,))]
    ex = [dict(x) for x in r.execute("SELECT eid, name, description, trays, summary, typical FROM explanations "
                                     "WHERE pid=? AND origin='revised' AND status='final' ORDER BY sort", (pid,))]
    return w, a, label, keeps, ms, removed, asg, ex


@app.get("/api/p/{pid}/explanations")
def explanations(pid: int, request: Request):
    return hikers_table(pid, dict(request.query_params), request.state.user["username"])


def hikers_table(pid, q, who):
    """View 3's numbers for one filter (also used by the summary, with all years)."""
    with closing(R()) as r:
        row = r.execute("SELECT definition, status FROM problems WHERE pid=?", (pid,)).fetchone()
        if not row:
            raise HTTPException(404, "No such problem")
        d = json.loads(row["definition"])
        w, a, label, keeps, ms, removed, asg, ex = _ex_data(r, pid, d, q, who)
        ticks = {x["ref"]: bool(x["included"]) for x in r.execute(
            "SELECT ref, included FROM summary_ticks WHERE pid=? AND who=? AND kind='hiker'", (pid, who))}
        removed_all = Counter(e for (_, e) in removed)
        # every own-experience account under the filter, stated reason or not: how many each side leaves unexplained
        sides = side_of(d)
        side_tot = {k: {"stated": 0, "unstated": 0} for k in ("kept", "neutral", "broke", "other")}
        for x in r.execute(f"SELECT m.final_option, m.reason_stated, m.rule_applies, COUNT(*) AS n FROM mentions m WHERE "
                           f"m.pid=? AND m.final_about='yes' AND m.own_experience=1 AND COALESCE(m.kind,'')!='elsewhere'{w} "
                           f"GROUP BY 1, 2, 3", (pid, *a)):
            side_tot[account_side(sides, x["final_option"], x["rule_applies"])]["stated" if x["reason_stated"] else "unstated"] += x["n"]
        passes = pass_overview(r, pid, d, w, a)
        checks = checks_of(r, pid, d)
        raw_found = r.execute(f"SELECT COUNT(*) FROM mentions m WHERE m.pid=? AND m.final_about='yes' AND m.aid LIKE 'raw:%' "
                              f"AND COALESCE(m.kind,'')!='elsewhere'{w}", (pid, *a)).fetchone()[0]
    own = {aid for aid, m in ms.items() if m["own_experience"] and m["kind"] != "elsewhere"}
    away = {aid for aid, m in ms.items() if m["kind"] == "elsewhere"}     # shown marked, never counted
    live = [x for x in asg if x["aid"] in ms and (x["aid"], x["eid"]) not in removed]
    by_ex = {}
    for x in live:
        by_ex.setdefault(x["eid"], set()).add(x["aid"])
    ivs = account_interventions(sorted({x["aid"] for x in live}))
    rows = []
    for e in ex:
        accs = by_ex.get(e["eid"], set())
        mine = accs & own
        sc = Counter(account_side(sides, ms[x]["final_option"], ms[x]["rule_applies"]) for x in mine)
        meas = Counter(t for x in accs for t in set(ivs.get(x, [])))
        rows.append({"eid": e["eid"], "name": e["name"], "description": e["description"],
                     "trays": json.loads(e["trays"] or "[]"), "n": len(mine), "kept": sc["kept"],
                     "neutral": sc["neutral"], "broke": sc["broke"], "other": sc["other"],
                     "observed": len(accs - own - away), "elsewhere": len(accs & away),
                     "removed": removed_all.get(e["eid"], 0), "included": ticks.get(e["eid"], True),
                     "measures": [[t, c] for t, c in meas.most_common(4)]})
    denom = len(own)
    with_ex = {x["aid"] for x in live}
    small = denom < MIN_N
    rows.sort(key=lambda x: x["name"].lower() if small else (-x["n"], x["name"].lower()))
    return {"filter": label, "denom": denom, "small": small, "none": len(own - with_ex),
            "observed": len(ms) - denom - len(away), "elsewhere": len(away),
            "rows": rows, "options": d.get("options") or [], "regions": P.regions_of(d), "status": row["status"],
            "sides": side_tot, "has_neutral": "neutral" in sides.values(), "side_labels": side_labels(d),
            "passes": passes, "checks": checks, "raw_found": raw_found, "panels": d.get("panels") or [],
            "lens": (d.get("lens") or {}).get("topic"),
            "raw_why": (d.get("raw_fallback") or {}).get("why")}


@app.get("/api/p/{pid}/explanations/{eid}")
def explanation_accounts(pid: int, eid: str, request: Request):
    who = request.state.user["username"]
    with closing(R()) as r:
        d = json.loads(r.execute("SELECT definition FROM problems WHERE pid=?", (pid,)).fetchone()[0])
        w, a, label, keeps, ms, removed, asg, ex = _ex_data(r, pid, d, dict(request.query_params), who)
    e = next((x for x in ex if x["eid"] == eid), None)
    if not e:
        raise HTTPException(404, "No such explanation")
    olab = {o["id"]: o["label"] for o in d.get("options") or []}
    olab.update({o["id"]: o["label"] for o in P.ELSE_OPTIONS})
    sides = side_of(d)
    mine = [x for x in asg if x["eid"] == eid and x["aid"] in ms]
    rows_ = sorted({ms[x["aid"]]["row"] for x in mine})
    jk = {}
    with closing(C.base()) as b:
        for k in range(0, len(rows_), 900):
            chunk = rows_[k:k + 900]
            for x in b.execute(f"SELECT row, journal_key FROM entries WHERE row IN ({','.join('?' * len(chunk))})", chunk):
                jk[x["row"]] = x["journal_key"]
    ev = {}
    ivs = account_interventions([x["aid"] for x in mine], ev)
    grouped = bool(P.regions_of(d))
    out = []
    for x in mine:
        m = ms[x["aid"]]
        opt = m["final_option"]
        out.append({"aid": x["aid"], "row": m["row"], "year": m["year"], "hiker": hiker_label(jk.get(m["row"]), m["row"]),
                    "place_known": C.place_known(m["region"]), "region": m["region"], "own": bool(m["own_experience"]),
                    "option": opt, "option_label": short_label(olab.get(opt, "something else or unclear")),
                    "side": "elsewhere" if m["kind"] == "elsewhere" else account_side(sides, opt, m["rule_applies"]),
                    "main": x["rank"] == 1, "words": clean_text(x["words"]), "words_check": x["words_check"],
                    "summary": clean_text(m["summary"]),
                    "equipped": json.loads(m["detail"] or "{}").get("equipped") == "yes",
                    "in_section": bool(json.loads(m["detail"] or "{}").get("in_section")),
                    "context": ev.get(x["aid"]),
                    "removed": (x["aid"], eid) in removed, "measures": sorted(set(ivs.get(x["aid"], [])))})
    out.sort(key=lambda x: ((not x["place_known"]) if grouped else False, -(x["year"] or 0), x["row"]))
    return {"eid": eid, "name": e["name"], "description": e["description"], "trays": json.loads(e["trays"] or "[]"),
            "filter": label, "grouped": grouped, "accounts": out,
            "summary": e.get("summary"), "typical": json.loads(e.get("typical") or "[]"), "side_labels": side_labels(d),
            "equipment": (d.get("situation") or {}).get("equipment") or "",
            "section_name": ((d.get("lens") or {}).get("section") or {}).get("name") or ""}


@app.put("/api/p/{pid}/ticks")
async def set_tick(pid: int, request: Request):
    """Whether an explanation goes into this manager's summary."""
    body = await request.json()
    kind = body.get("kind", "hiker")
    if kind not in ("hiker", "manager"):
        raise HTTPException(400, "kind is hiker or manager")
    with closing(R()) as r:
        r.execute("INSERT OR REPLACE INTO summary_ticks VALUES (?,?,?,?,?,?)",
                  (pid, request.state.user["username"], kind, str(body.get("ref", ""))[:20],
                   int(bool(body.get("included", True))), C.now()))
        r.commit()
    return {"ok": True}


# ── View 4: the manager's explanation ──
@app.on_event("startup")
def _start_manager_jobs():
    C.results().close()                  # schema checks once, at start, not on a manager's first page view
    A.db().close()
    M.start()


def _iv_rows(aids):
    """Full intervention records per account (type, note, what happened, stance, words), Shelter rule applied."""
    out = {}
    beh = [a for a in aids if a.startswith("v2:")]
    mom = [a for a in aids if not a.startswith("v2:")]
    with closing(C.base()) as b:
        for col, table, ids in (("bid", "behaviors", beh), ("mid", "moments", mom)):
            for k in range(0, len(ids), 900):
                chunk = ids[k:k + 900]
                for x in b.execute(f"SELECT {col} AS id, interventions FROM {table} WHERE {col} IN "
                                   f"({','.join('?' * len(chunk))})", chunk):
                    try:
                        ivs = json.loads(x["interventions"] or "[]")
                    except ValueError:
                        ivs = []
                    out[x["id"]] = [v for v in ivs if measures_of([v])]   # same Shelter rule as everywhere
    return out


_ELSEWHERE = {}


def other_situations(pid, types, here):
    """Accounts in the whole base, outside this problem, that mention the same measures: newest first, a few each.
    Shown as "from other situations"; never counted in this problem's numbers. Cached per problem and measures."""
    key = (pid, types)
    if key in _ELSEWHERE:
        return _ELSEWHERE[key]
    out = []
    with closing(C.base()) as b:
        for t in types:
            found = []
            for col, table in (("mid", "moments"), ("bid", "behaviors")):
                for x in b.execute(f"SELECT {col} AS id, m.row, m.year, m.description, m.interventions, e.region "
                                   f"FROM {table} m LEFT JOIN entries e USING(row) WHERE m.interventions LIKE ? "
                                   f"ORDER BY m.year DESC LIMIT 300", (f'%"{t}"%',)):
                    if x["id"] in here:
                        continue
                    for v in json.loads(x["interventions"] or "[]"):
                        if v.get("type") == t and measures_of([v]):
                            found.append({"type": t, "year": x["year"], "row": x["row"],
                                          "region": x["region"] if C.place_known(x["region"]) else "place unknown",
                                          "what": clean_text(x["description"]), "outcome": v.get("what_happened", ""),
                                          "stance": v.get("stance", ""), "words": clean_text(v.get("hiker_words", ""))})
                            break
            found.sort(key=lambda f: -(f["year"] or 0))
            out += found[:6]
    _ELSEWHERE[key] = out
    return out


@app.post("/api/p/{pid}/manager")
async def manager_submit(pid: int, request: Request):
    body = await request.json()
    kind, text = body.get("kind"), str(body.get("text", "")).strip()[:600]
    if kind not in M.KINDS:
        raise HTTPException(400, "Choose what kind of explanation it is.")
    if len(text) < 8:
        raise HTTPException(400, "Write the explanation in a sentence.")
    with closing(R()) as r:
        p = r.execute("SELECT status FROM problems WHERE pid=?", (pid,)).fetchone()
        if not p or p["status"] != "done":
            raise HTTPException(400, "This problem is not finished yet.")
    hid = M.submit(pid, request.state.user["username"], kind, text)
    ev(f"{request.state.user['name']} tests an explanation on problem {pid} (run {hid}): \"{text[:80]}\"")
    return {"hid": hid}


@app.get("/api/p/{pid}/manager")
def manager_view(pid: int, request: Request, hid: int = 0):
    user = request.state.user
    who = user["username"]
    with closing(R()) as r:
        p = r.execute("SELECT definition, submitted_by, status FROM problems WHERE pid=?", (pid,)).fetchone()
        if not p:
            raise HTTPException(404, "No such problem")
        d = json.loads(p["definition"])
        # the explanation given with the problem becomes the submitter's first run
        if p["status"] == "done" and (d.get("manager_explanation") or "").strip() and p["submitted_by"] == user["name"] \
                and not r.execute("SELECT 1 FROM hypotheses WHERE pid=? AND who=? AND entered_at='problem statement'",
                                  (pid, who)).fetchone():
            M.submit(pid, who, "Hiker motivation", d["manager_explanation"].strip(), "problem statement")
        runs = [dict(x) for x in r.execute("SELECT * FROM hypotheses WHERE pid=? AND who=? ORDER BY hid", (pid, who))]
        ticks = {x["ref"]: bool(x["included"]) for x in r.execute(
            "SELECT ref, included FROM summary_ticks WHERE pid=? AND who=? AND kind='manager'", (pid, who))}
        total = r.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND final_about='yes' AND reason_stated=1",
                          (pid,)).fetchone()[0]
        prog = dict(r.execute("SELECT hid, COUNT(*) FROM hyp_judgments WHERE hid IN (SELECT hid FROM hypotheses "
                              "WHERE pid=? AND who=?) GROUP BY hid", (pid, who)).fetchall())
        out_runs = []
        for x in runs:
            cs = json.loads(x["can_show"] or "{}")
            out_runs.append({"hid": x["hid"], "kind": x["kind"], "text": x["raw_text"], "restated": x["restated"],
                             "can_show": cs.get("can_show"), "caution": cs.get("caution"),
                             "measures": cs.get("measures") or [], "status": x["status"], "entered_at": x["entered_at"],
                             "created": x["created"], "judged": prog.get(x["hid"], 0), "total": total,
                             "included": ticks.get(str(x["hid"]), True)})
        if not out_runs:
            return {"runs": [], "kinds": M.KINDS, "detail": None}
        cur = next((x for x in out_runs if x["hid"] == hid), out_runs[-1])
        i = out_runs.index(cur)
        prev = out_runs[i - 1] if i > 0 else None
        w, a, label, keeps, ms, removed, asg, ex = _ex_data(r, pid, d, dict(request.query_params), who)
        sides = side_of(d)
        lab = {x["aid"]: dict(x) for x in r.execute("SELECT * FROM hyp_judgments WHERE hid=?", (cur["hid"],))}
        plab = {x["aid"]: x["label"] for x in r.execute("SELECT aid, label FROM hyp_judgments WHERE hid=?",
                                                         (prev["hid"],))} if prev else {}
    own = {aid for aid, m in ms.items() if m["own_experience"]}
    tally = lambda L: {k: sum(1 for x in own if L.get(x) == k) for k in M.LABELS}
    t = tally({k: v["label"] for k, v in lab.items()})
    tp = tally(plab) if prev else None
    exname = {e["eid"]: e["name"] for e in ex}
    hikers = {}
    for x in asg:
        hikers.setdefault(x["aid"], []).append(exname.get(x["eid"], x["eid"]))
    by_ex = Counter(x["eid"] for x in asg if x["aid"] in own)
    rank = 1 + sum(1 for n in by_ex.values() if n > t["fits"])
    olab = {o["id"]: o["label"] for o in d.get("options") or []}
    rows_ = sorted({ms[x]["row"] for x in lab if x in ms})
    jk = {}
    with closing(C.base()) as b:
        for k in range(0, len(rows_), 900):
            chunk = rows_[k:k + 900]
            for x in b.execute(f"SELECT row, journal_key FROM entries WHERE row IN ({','.join('?' * len(chunk))})", chunk):
                jk[x["row"]] = x["journal_key"]
    grouped = bool(P.regions_of(d))
    accounts = []
    for aid, j in lab.items():
        if aid not in ms or j["label"] == "doesn't address it":
            continue
        m = ms[aid]
        accounts.append({"aid": aid, "label": j["label"], "words": clean_text(j["words"]), "words_check": j["words_check"],
                         "year": m["year"], "row": m["row"], "hiker": hiker_label(jk.get(m["row"]), m["row"]),
                         "own": aid in own, "place_known": C.place_known(m["region"]),
                         "option_label": short_label(olab.get(m["final_option"], "something else or unclear")),
                         "side": account_side(sides, m["final_option"], m["rule_applies"]),
                         "summary": clean_text(m["summary"]),
                         "hikers": hikers.get(aid, []), "prev": plab.get(aid) if prev else None})
    accounts.sort(key=lambda x: ((not x["place_known"]) if grouped else False, -(x["year"] or 0), x["row"]))
    # accounts in this problem that mention the measures this explanation is about
    meas = []
    if cur["measures"]:
        ivr = _iv_rows(list(ms))
        for aid, ivs in ivr.items():
            for v in ivs:
                if v.get("type") in cur["measures"]:
                    m = ms[aid]
                    meas.append({"aid": aid, "year": m["year"], "row": m["row"], "type": v["type"],
                                 "note": v.get("note", ""), "what": v.get("what_happened", ""),
                                 "stance": v.get("stance", ""), "words": clean_text(v.get("hiker_words", ""))})
        meas.sort(key=lambda x: -(x["year"] or 0))
    elsewhere = other_situations(pid, tuple(cur["measures"]), set(ms)) if cur["measures"] else []
    return {"runs": out_runs, "kinds": M.KINDS, "filter": label, "denom": len(own), "grouped": grouped,
            "detail": {"run": cur, "prev": prev, "tally": t, "prev_tally": tp, "rank": rank,
                       "n_hikers": len(by_ex) + 1, "accounts": accounts, "measures": meas[:40],
                       "measures_total": len(meas), "elsewhere": elsewhere}}


# ── Summary ──
def summary_facts(pid, who):
    H = hikers_table(pid, {"years": "all"}, who)
    with closing(R()) as r:
        d = json.loads(r.execute("SELECT definition FROM problems WHERE pid=?", (pid,)).fetchone()[0])
        w, a, label = parse_filters({"years": "all"}, d)
        by_opt = dict(r.execute(f"SELECT m.final_option, COUNT(*) FROM mentions m WHERE m.pid=? AND "
                                f"m.final_about='yes'{w} GROUP BY 1", (pid, *a)).fetchall())
        stated = {x["aid"]: dict(x) for x in r.execute(
            f"SELECT m.aid, m.year, m.own_experience, m.rule_applies FROM mentions m WHERE m.pid=? AND "
            f"m.final_about='yes' AND m.reason_stated=1{w}", (pid, *a))}
        assigned = {}
        for x in r.execute("SELECT aid, eid FROM assignments WHERE pid=?", (pid,)):
            assigned.setdefault(x["aid"], []).append(x["eid"])
        runs = [dict(x) for x in r.execute("SELECT * FROM hypotheses WHERE pid=? AND who=? AND status='done' ORDER BY hid",
                                           (pid, who))]
        ticks = {x["ref"]: bool(x["included"]) for x in r.execute(
            "SELECT ref, included FROM summary_ticks WHERE pid=? AND who=? AND kind='manager'", (pid, who))}
        mgr = []
        for k, h in enumerate(runs, 1):
            if not ticks.get(str(h["hid"]), True):
                continue
            labels = {x["aid"]: x["label"] for x in r.execute("SELECT aid, label FROM hyp_judgments WHERE hid=?",
                                                               (h["hid"],))}
            cs = json.loads(h["can_show"] or "{}")
            lab, checks = S.run_label(h, stated, labels, assigned, cs.get("can_show"))
            base = checks["all accounts that give a reason"]
            mgr.append({"run": k, "kind": h["kind"], "explanation": h["raw_text"], "tested as": h["restated"],
                        "label": lab, "fits": base["fits"],
                        "goes against": sum(1 for v in labels.values() if v == "goes against"),
                        "accounts that give a reason": base["accounts"],
                        "rank among hikers' explanations": f"{base['rank']} of {base['of']}",
                        "checks": {n: f"rank {c['rank']} of {c['of']} ({c['fits']} fit of {c['accounts']})"
                                   for n, c in checks.items()},
                        "caution": cs.get("caution") if cs.get("can_show") != "yes" else ""})
    sides = side_of(d)
    total = sum(by_opt.values())
    opts = [{"option": o["label"], "side": {"kept": "kept to the rule", "neutral": "alternative: the rule played no part",
                                            "broke": "broke the rule", "other": "unclear"}[sides[o["id"]]],
             "accounts": by_opt.get(o["id"], 0), "share": f"{round(100 * by_opt.get(o['id'], 0) / max(total, 1))}%"}
            for o in d.get("options") or []]
    other = total - sum(x["accounts"] for x in opts)
    hk = []
    for i, x in enumerate(H["rows"], 1):
        if not x["included"]:
            continue
        hk.append({"rank": i, "explanation": x["name"], "meaning": x["description"],
                   "hikers giving it (own choice)": x["n"], "of": H["denom"],
                   "share": f"{round(100 * x['n'] / max(H['denom'], 1))}%",
                   "kept to the rule": x["kept"], "alternative (rule played no part)": x["neutral"], "broke the rule": x["broke"]})
    return {"problem": d["title"], "decision": d["decision"], "where": P.region_of(d),
            "years": f"{P.since_of(d) or 'all years'} to 2025" if P.since_of(d) else "all years",
            "accounts about the decision": total, "options": opts, "something else or unclear": other,
            "hikers who wrote about their own choice and gave a reason": H["denom"],
            "hikers' explanations (ticked)": hk, "manager's explanations tested (ticked)": mgr,
            **({"hikers who passed the section (pass-through)": H["passes"]} if H.get("passes") else {})}


@app.get("/api/p/{pid}/summary")
def summary_get(pid: int, request: Request):
    who = request.state.user["username"]
    facts = summary_facts(pid, who)
    with closing(R()) as r:
        sv = r.execute("SELECT * FROM summaries WHERE pid=? AND who=?", (pid, who)).fetchone()
    saved = None
    if sv:
        saved = {"created": sv["created"], "headline": sv["headline"], "paragraphs": json.loads(sv["paragraphs"]),
                 "stale": sv["facts_hash"] != S.facts_hash(facts)}
    return {"facts": facts, "saved": saved}


@app.post("/api/p/{pid}/summary")
async def summary_write(pid: int, request: Request):
    user = request.state.user
    facts = summary_facts(pid, user["username"])
    if not facts["hikers' explanations (ticked)"] and not facts["manager's explanations tested (ticked)"]:
        raise HTTPException(400, "Tick at least one explanation first.")
    ev(f"{user['name']} asked for the summary of problem {pid}: writing it...")
    t0 = time.time()
    C.TRACE["pid"] = pid
    try:
        out = await run_in_threadpool(S.write, facts)
    except RuntimeError as ex:
        ev(f"Summary of problem {pid} FAILED: {ex}")
        raise HTTPException(503, "The model could not write it just now (" + str(ex)[:160] + "). Try again.")
    with closing(R()) as r:
        r.execute("INSERT OR REPLACE INTO summaries VALUES (?,?,?,?,?,?,?,?)",
                  (pid, user["username"], C.now(), S.facts_hash(facts), json.dumps(facts, ensure_ascii=False),
                   out["headline"].strip(), json.dumps([p.strip() for p in out["paragraphs"]], ensure_ascii=False),
                   C.CHAT_MODEL))
        r.commit()
    ev(f"Summary of problem {pid} written in {time.time() - t0:.0f}s")
    return {"ok": True}


@app.get("/api/p/{pid}/years")
def years(pid: int):
    """Stage 2 reads the newest years first: which years are finished, which is being read, and when the rest
    should be ready (from the speed over the last 30 minutes)."""
    with closing(R()) as r:
        p = r.execute("SELECT status, stage FROM problems WHERE pid=?", (pid,)).fetchone()
        if not p:
            raise HTTPException(404, "No such problem")
        rows = r.execute("SELECT year, COUNT(*) AS n, SUM(about IS NOT NULL) AS judged FROM mentions WHERE pid=? "
                         "GROUP BY year ORDER BY year DESC", (pid,)).fetchall()
        recent = r.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND time >= datetime('now','localtime','-30 minutes')",
                           (pid,)).fetchone()[0]
    per_hour = recent * 2
    out, left = [], 0
    for x in rows:
        n, j = x["n"], x["judged"] or 0
        left += n - j
        state = "done" if j >= n else ("reading" if j > 0 else "waiting")
        eta = None if state == "done" or not per_hour else round(left / per_hour * 60)
        out.append({"year": x["year"], "accounts_found": n, "judged": j, "state": state, "eta_minutes": eta})
    started = any(y["judged"] for y in out)
    return {"status": p["status"], "stage": p["stage"], "per_hour": per_hour, "years": out,
            "stage2_done": bool(out) and all(y["state"] == "done" for y in out), "readable": started}


@app.get("/api/p/{pid}/entries")
def entries(pid: int, request: Request, option: str = "all", q: str = "", offset: int = 0, limit: int = 40):
    with closing(R()) as r0:
        d = json.loads(r0.execute("SELECT definition FROM problems WHERE pid=?", (pid,)).fetchone()[0])
    w, a, label = parse_filters(dict(request.query_params), d)
    if option != "all":
        w += " AND m.final_option=?"; a.append(option)
    with closing(R()) as r:
        rows = r.execute(f"SELECT m.row, MIN(m.year) AS year, GROUP_CONCAT(DISTINCT m.final_option) AS options, "
                         f"MIN(COALESCE(m.kind,'')='elsewhere') AS away "
                         f"FROM mentions m WHERE m.pid=? AND m.final_about='yes'{w} GROUP BY m.row",
                         (pid, *a)).fetchall()
    rows = {x["row"]: dict(x) for x in rows}
    with closing(C.base()) as b:
        ids = list(rows)
        meta = {}
        for k in range(0, len(ids), 900):
            chunk = ids[k:k + 900]
            for e in b.execute(f"SELECT row, journal_key, entry_date, title, region, state, place_source, text_chars "
                               f"FROM entries WHERE row IN ({','.join('?' * len(chunk))})", chunk):
                meta[e["row"]] = dict(e)
        if q.strip():
            hits = set()
            for k in range(0, len(ids), 900):
                chunk = ids[k:k + 900]
                hits |= {x[0] for x in b.execute(f"SELECT row FROM entry_text WHERE row IN ({','.join('?' * len(chunk))}) "
                                                 f"AND instr(lower(text), lower(?)) > 0", (*chunk, q.strip()))}
            ids = [i for i in ids if i in hits]
    items = []
    for i in ids:
        e = meta.get(i, {})
        items.append({"row": i, "year": rows[i]["year"], "date": e.get("entry_date") or str(rows[i]["year"]),
                      "title": clean_text(e.get("title")) or "(untitled)", "hiker": hiker_label(e.get("journal_key"), i),
                      "region": e.get("region"), "place_known": C.place_known(e.get("region")),
                      "words": round((e.get("text_chars") or 0) / 5.5),
                      "options": (rows[i]["options"] or "").split(","),
                      "elsewhere": bool(rows[i]["away"])})
    grouped = bool(P.regions_of(d))     # a problem with regions: entries with no known place come after the rest
    items.sort(key=lambda x: ((not x["place_known"]) if grouped else False, x["year"] or 0, x["row"]))  # oldest first
    n_known = sum(x["place_known"] for x in items)
    return {"filter": label, "total": len(items), "n_known": n_known, "grouped": grouped, "offset": offset,
            "items": items[offset:offset + limit]}


@app.get("/api/entry/{row}")
def entry(row: int):
    with closing(C.base()) as b:
        e = b.execute("SELECT e.*, t.text FROM entries e JOIN entry_text t USING(row) WHERE row=?", (row,)).fetchone()
        if not e:
            raise HTTPException(404, "No such entry")
        return {"row": row, "date": e["entry_date"], "title": clean_text(e["title"]), "year": e["year"],
                "hiker": hiker_label(e["journal_key"], row), "region": e["region"], "state": e["state"],
                "place_source": e["place_source"], "text": clean_text(e["text"]),
                "words": len((e["text"] or "").split())}


@app.get("/")
def index():
    return RedirectResponse("/web/")


app.mount("/web", StaticFiles(directory=STATIC, html=True), name="web")   # /web/ -> index.html

if __name__ == "__main__":
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    print(VERSION, f"-> http://{args.host}:{args.port}")
    with closing(A.db()) as _a:
        _n = _a.execute("SELECT COUNT(*) FROM users WHERE disabled=0").fetchone()[0]
    ev(f"Accounts: {_n}. Pages allowed to call this server: {', '.join(ORIGINS) or 'only this computer'}.")
    ev("Ready. New problems, sign-ins and errors are printed here. (Set TT_VERBOSE=1 to print every request.)")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
