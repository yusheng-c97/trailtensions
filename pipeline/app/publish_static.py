"""publish_static.py: writes the finished problems as files for GitHub Pages, so they can be read with the PC off.

Version 2.0 (2026-11-29). Reads everything from the running app (start_app.bat first), signed in as you.

Layout (one small file per page and time choice, so no file grows as pages are added):
  github_site\\data\\index.json                 the published problems and the app's settings
  github_site\\data\\p<pid>\\problem.json        the problem, its years, the entry list, which text file holds each entry
  github_site\\data\\p<pid>\\<page>_<time>.json  one page for one time choice (main = counts, entries, explanations;
                                               details = each explanation's accounts)
  github_site\\data\\p<pid>\\text_<k>.json       journal entry texts, about 4 MB per file, shared by every page
A file that would pass SPLIT_MB is written as numbered parts. To add a page later: add one line to PAGES.

Each run also fills the github_upload folder next to the project with only the files that changed since the last run, in the
same folders, so you upload just those. Files no longer used are deleted here and listed, to delete on GitHub.

Not published: anyone's own tested explanations, summary ticks and summaries (those stay per manager, behind
sign-in), drafts and unfinished problems. Reading the published copy needs no sign-in: anyone with the link can.

Usage (app folder):  py -3.13 -X utf8 publish_static.py
"""
import getpass, json, os, re, shutil, time, urllib.parse, urllib.request

API = os.environ.get("TT_LOCAL", "http://127.0.0.1:8765")
HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.abspath(os.path.join(HERE, "..", "github_site"))
DATA = os.path.join(SITE, "data")
UPLOAD = os.path.abspath(os.path.join(HERE, "..", "github_upload"))
PAGE_FILES = ["index.html", "app.js", "app.css"]          # config.js stays as it is on GitHub
TEXT_MB, SPLIT_MB, WARN_MB, UPLOAD_MAX = 4, 12, 24, 100   # GitHub's web upload: 25 MB a file, 100 files at a time
TOKEN = None


def call(path, body=None):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": "Bearer " + TOKEN} if TOKEN else {})})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode())


def q(years, **extra):
    return "?" + urllib.parse.urlencode({"years": years, "region": "all", **extra})


def slug(preset):
    return re.sub(r"[^A-Za-z0-9]+", "-", preset).strip("-")


# ── pages: name -> what it holds for one time choice. A new manager page is one more line here, plus its
#    path in staticApi (app.js). ──
def page_main(pid, y):
    ex = call(f"/api/p/{pid}/explanations{q(y)}")
    for r in ex["rows"]:
        r["included"] = True                              # nobody's ticks are published
    ent = call(f"/api/p/{pid}/entries{q(y, limit=1000000)}")
    items = ent.pop("items")
    ent["rows"] = [it["row"] for it in items]             # the entries themselves are listed once, in problem.json
    return {"counts": call(f"/api/p/{pid}/counts{q(y)}"), "explanations": ex, "entries": ent}, items


def page_details(pid, y, main):
    return {r["eid"]: call(f"/api/p/{pid}/explanations/{r['eid']}{q(y)}") for r in main["explanations"]["rows"]}


# ── writing, with change tracking ──
written, changed = set(), []


def emit(rel, data_bytes):
    """Write one file under github_site (rel uses /). Copies it to github_upload if it is new or different."""
    path = os.path.join(SITE, *rel.split("/"))
    written.add(os.path.normcase(path))
    old = open(path, "rb").read() if os.path.exists(path) else None
    if old == data_bytes:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data_bytes)
    up = os.path.join(UPLOAD, *rel.split("/"))
    os.makedirs(os.path.dirname(up), exist_ok=True)
    with open(up, "wb") as f:
        f.write(data_bytes)
    changed.append((rel, len(data_bytes)))


def enc(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def emit_json(rel, obj):
    """Write obj as data/<rel>; a dict over SPLIT_MB becomes numbered parts that the page puts back together."""
    b = enc(obj)
    if len(b) > SPLIT_MB * 1e6 and isinstance(obj, dict) and len(obj) > 1:
        stem, parts, cur, size = rel[:-5], [], {}, 0
        for k, v in obj.items():
            n = len(enc({k: v}))
            if cur and size + n > SPLIT_MB * 1e6 * 0.8:
                parts.append(cur); cur, size = {}, 0
            cur[k] = v; size += n
        parts.append(cur)
        names = [f"{stem}_part{i}.json" for i in range(1, len(parts) + 1)]
        for name, part in zip(names, parts):
            emit_json(name, part)
        emit("data/" + rel, enc({"__parts": names}))
        return
    if len(b) > WARN_MB * 1e6:
        print(f"  WARNING: data/{rel} is {len(b) / 1e6:.1f} MB, over GitHub's 25 MB web-upload limit. Tell Claude.")
    emit("data/" + rel, b)


def main():
    global TOKEN
    try:
        call("/api/health")
    except Exception:
        raise SystemExit("The app is not running. Start start_app.bat first.")
    user = input("Your TrailTensions username: ").strip()
    TOKEN = call("/api/login", {"username": user, "password": getpass.getpass("Password: ")})["token"]
    if os.path.isdir(UPLOAD):
        shutil.rmtree(UPLOAD)
    os.makedirs(UPLOAD)
    for name in PAGE_FILES:                                # the page itself
        emit(name, open(os.path.join(HERE, "web", name), "rb").read())
    meta = call("/api/meta")
    presets = ["last:10", "last:5", "all"] + [f"p:{p}" for p in meta["periods"]]
    problems = [p for p in call("/api/problems") if p["status"] == "done"]
    for p in problems:
        pid = p["pid"]
        print(f"Problem {pid}: {p['title']}")
        rows = {}
        for y in presets:
            main_page, items = page_main(pid, y)
            for it in items:
                rows.setdefault(it["row"], it)
            emit_json(f"p{pid}/main_{slug(y)}.json", main_page)
            emit_json(f"p{pid}/details_{slug(y)}.json", page_details(pid, y, main_page))
            print(f"  {y}: {main_page['entries']['total']} entries, {len(main_page['explanations']['rows'])} explanations")
        chunk_of, chunk, size, k = {}, {}, 0, 0
        for i, row in enumerate(sorted(rows), 1):          # entry texts, about TEXT_MB per file
            e = call(f"/api/entry/{row}")
            n = len(enc(e))
            if chunk and size + n > TEXT_MB * 1e6:
                emit_json(f"p{pid}/text_{k}.json", chunk); k += 1; chunk, size = {}, 0
            chunk[str(row)] = e; size += n; chunk_of[str(row)] = k
            if i % 200 == 0:
                print(f"  entry texts: {i} of {len(rows)}")
        if chunk:
            emit_json(f"p{pid}/text_{k}.json", chunk); k += 1
        emit_json(f"p{pid}/problem.json", {"problem": call(f"/api/problems/{pid}"), "years": call(f"/api/p/{pid}/years"),
                                           "slugs": {y: slug(y) for y in presets}, "rows": {str(r): v for r, v in rows.items()},
                                           "chunk_of": chunk_of, "text_files": k})
        mb = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(os.path.join(DATA, f"p{pid}")) for f in fs
                 if os.path.normcase(os.path.join(dp, f)) in written) / 1e6
        print(f"  {len(rows)} entries in {k} text files; problem {pid} takes {mb:.1f} MB")
    stamp = time.strftime("%Y-%m-%d %H:%M")
    if not changed:                                        # nothing new: keep the old date, so nothing needs uploading
        try:
            stamp = json.load(open(os.path.join(DATA, "index.json"), encoding="utf-8"))["published"]
        except Exception:
            pass
    emit_json("index.json", {"layout": 2, "meta": {**meta, "static": True},
                             "problems": [{**p, "queue_ahead": 0} for p in problems], "published": stamp})
    stale = []                                             # files from an earlier run that nothing uses now
    for dp, _, fs in os.walk(DATA):
        for f in fs:
            path = os.path.join(dp, f)
            if os.path.normcase(path) not in written:
                stale.append(os.path.relpath(path, SITE).replace(os.sep, "/")); os.remove(path)
    for dp, _, _ in sorted(os.walk(DATA), key=lambda t: -len(t[0])):
        if dp != DATA and not os.listdir(dp):
            os.rmdir(dp)
    total = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(SITE) for f in fs) / 1e6
    biggest = max((s for _, s in changed), default=0) / 1e6
    print(f"\nDone: {len(problems)} problems. Published copy: {total:.1f} MB in all (GitHub allows 1 GB).")
    if not changed:
        print("Nothing changed since the last run: nothing to upload.")
    else:
        print(f"{len(changed)} files changed (largest {biggest:.1f} MB). They are in {UPLOAD}")
        if len(changed) <= UPLOAD_MAX:
            print("Upload: on the repository page, Add file > Upload files, then drag in everything INSIDE github_upload "
                  "(select all, drag together) and Commit.")
        else:
            print(f"That is more than {UPLOAD_MAX} files, GitHub's limit for one web upload. Either use GitHub Desktop, "
                  "or upload in rounds: open the data folder on GitHub, Add file > Upload files, and drag one p<number> "
                  "folder from github_upload\\data at a time.")
    if stale:
        print("\nNo longer used (deleted here). If they are on GitHub, delete them there too:")
        for s in stale:
            print("  " + s)


if __name__ == "__main__":
    main()
