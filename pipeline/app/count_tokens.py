"""count_tokens.py: how many tokens (and how much GPU time) a problem run used.

Version 1.0 (2026-11-28). Everything runs locally; tokens cost no money here, only GPU time and electricity.

Two ways to count, chosen automatically per problem:
  EXACT     when traces/problem_<pid>.jsonl exists (runs with pipeline 1.4 or later): answer tokens are Ollama's
            own counts. Prompt tokens are given twice: what the model actually had to read (Ollama re-uses the
            cached start of a prompt it has just seen, e.g. the problem definition, and counts only the rest) and
            the full prompt length (what a paid API would bill), from the prompt text.
  ESTIMATE  when there is no trace (runs before pipeline 1.4, e.g. the first Blood Mountain run): every judge
            and assign prompt is rebuilt from the database exactly as the pipeline builds it; the few option,
            proposal and revise calls are approximated. For a run still in progress, the remaining accounts are
            projected from the ones done so far.

Text is turned into tokens with a ratio measured on this PC: ~20 real prompts are sent to Ollama once each, with a
unique first line so nothing is cached, and Ollama reports their exact token counts (about a minute of GPU;
--ratio 3.6 skips it). Output: a table, and token_report_problem_<pid>.json in the app folder.

Usage (app folder):
  py -3.13 -X utf8 count_tokens.py            every problem
  py -3.13 -X utf8 count_tokens.py 1          problem 1 only
  py -3.13 -X utf8 count_tokens.py 1 --ratio 3.6
  py -3.13 -X utf8 count_tokens.py 1 --price-in 8 --price-out 40     what the same tokens would cost on a paid
                                                                     API (US$ per 1M tokens; no caching, no
                                                                     hidden reasoning tokens)
"""
import argparse, json, os, random, secrets, statistics, sys, time
from collections import defaultdict
from contextlib import closing
from datetime import datetime

import common as C
import pipeline as P

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("pid", nargs="?", type=int)
ap.add_argument("--ratio", type=float, help="characters per token; skips measuring it")
ap.add_argument("--sample", type=int, default=20, help="prompts used to measure the ratio")
ap.add_argument("--price-in", type=float, help="US$ per 1M input tokens, to price the run")
ap.add_argument("--price-out", type=float, help="US$ per 1M output tokens")
args = ap.parse_args()
print("count_tokens 1.0")


def measure_ratio(prompts):
    """Characters per token for this model, from exact counts on uncached prompts."""
    C.preflight((C.CHAT_MODEL,))
    chars = toks = 0
    for pr in prompts:
        system = f"[{secrets.token_hex(6)}] " + C.SYSTEM           # unique start: Ollama can re-use nothing
        res = C._post("/api/chat", {"model": C.CHAT_MODEL, "stream": False, "think": False, "keep_alive": "30m",
                                    "messages": [{"role": "system", "content": system},
                                                 {"role": "user", "content": pr}],
                                    "options": {"temperature": 0, "num_predict": 1, "num_ctx": C.NUM_CTX}})
        n = res.get("prompt_eval_count")
        if n:
            chars += len(system) + len(pr)
            toks += n
    if not toks:
        raise SystemExit("Ollama gave no token counts; run again with --ratio 3.6")
    return chars / toks


def answer_json(**kw):
    return json.dumps(kw, ensure_ascii=False)


def rebuild(R, pid, d):
    """Rebuild the main prompts and answers of a run from the database. Returns per-step lists of
    (prompt_chars, answer_chars), plus what is still to do."""
    B = C.base()
    steps = defaultdict(list)
    sample_prompts = []
    ms = [dict(r) for r in R.execute("SELECT * FROM mentions WHERE pid=? ORDER BY year DESC, aid", (pid,))]
    judged = [m for m in ms if m["about"] is not None]
    if d.get("options"):
        for m in judged:
            rec, meta, ctx, _ = P.account_block(B, m["aid"])
            pr = P.judge_prompt(d, rec, meta, ctx)
            ans = answer_json(about=m["about"], option=m["option"], rule_applies=m["rule_applies"],
                              words=m["words"], why=m["why"])
            steps["stage 2 judge"].append((len(pr), len(ans)))
            if len(sample_prompts) < 400:
                sample_prompts.append(pr)
            if m["second"]:
                rec2, meta2, ctx2, _ = P.account_block(B, m["aid"], width=2500)
                pr2 = P.judge_prompt(d, rec2, meta2, ctx2, second=True)
                steps["stage 2 second judgment"].append((len(pr2), len(m["second"])))
    left_judge = len(ms) - len(judged)
    # option discovery: rounds from the log; each round shows 40 records without passages
    hist = R.execute("SELECT message FROM log WHERE pid=? AND stage='stage 2 options' ORDER BY rowid DESC LIMIT 1",
                     (pid,)).fetchone()
    if hist and ms:
        n_rounds = len(json.loads(hist["message"]))
        recs = [len(P.account_block(B, m["aid"])[0]) for m in random.Random(1).sample(ms, min(80, len(ms)))]
        per = len(P.definition_text(d)) + 900 + 40 * (statistics.mean(recs) + 8)
        steps["stage 2 options"] += [(per, 400)] * n_rounds
    # proposal rounds: definition + list so far + 30 short reasons
    for r in R.execute("SELECT proposed FROM rounds WHERE pid=? ORDER BY round", (pid,)):
        steps["stage 3 propose"].append((len(P.definition_text(d)) + 1500 + 30 * 160, len(r["proposed"] or "")))
    ex = [dict(r) for r in R.execute("SELECT eid, name, description FROM explanations WHERE pid=? AND "
                                     "origin='revised' ORDER BY sort", (pid,))]
    if ex:
        steps["stage 3 revise"].append((len(P.definition_text(d)) + 1200 + sum(len(e["name"]) + len(e["description"])
                                                                               for e in ex) * 2, 2500))
        listing = "\n".join(f"- {e['eid']}: {e['name']}: {e['description']}" for e in ex)
        asg = defaultdict(list)
        for a in R.execute("SELECT aid, eid, words FROM assignments WHERE pid=?", (pid,)):
            asg[a["aid"]].append({"id": a["eid"], "words": a["words"]})
        for (aid,) in R.execute("SELECT aid FROM assigned WHERE pid=?", (pid,)):
            rec, meta, ctx, _ = P.account_block(B, aid, width=P.ASSIGN_WIDTH)
            steps["stage 3 assign"].append((len(P.assign_prompt(d, listing, rec, meta, ctx)),
                                            len(answer_json(explanations=asg.get(aid, [])))))
    stated_yes = R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND final_about='yes' AND reason_stated=1",
                           (pid,)).fetchone()[0]
    left_assign = max(0, stated_yes - len(steps["stage 3 assign"])) if ex else None
    return steps, sample_prompts, left_judge, left_assign, len(judged)


def from_trace(path):
    steps = defaultdict(lambda: {"calls": 0, "retries": 0, "failed": 0, "prompt_chars": 0, "read_tokens": 0,
                                 "answer_tokens": 0, "seconds": 0.0})
    sample = []
    for line in open(path, encoding="utf-8"):
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        st = steps[x["step"].split(" round")[0]]
        st["calls"] += 1
        st["retries"] += x["attempt"] > 1
        st["failed"] += x["outcome"] != "ok"
        st["prompt_chars"] += len(x["prompt"]) + len(C.SYSTEM)
        st["read_tokens"] += x.get("prompt_tokens") or 0
        st["answer_tokens"] += x.get("answer_tokens") or 0
        st["seconds"] += x.get("seconds") or 0
        if len(sample) < 400 and x["step"].startswith("stage 2 judge"):
            sample.append(x["prompt"])
    return steps, sample


def hours(a, b):
    try:
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def table(rows, head):
    w = [max(len(str(r[i])) for r in rows + [head]) for i in range(len(head))]
    for r in [head] + rows:
        print("  " + "  ".join(str(v).rjust(w[i]) if i else str(v).ljust(w[i]) for i, v in enumerate(r)))


R = C.results()
probs = [dict(p) for p in R.execute("SELECT * FROM problems WHERE (? IS NULL OR pid=?) AND status!='draft' ORDER BY pid",
                                    (args.pid, args.pid))]
if not probs:
    raise SystemExit("No such problem (drafts have no run to count).")
ratio = args.ratio
for p in probs:
    pid, d = p["pid"], json.loads(p["definition"])
    tp = os.path.join(C.TRACE_DIR, f"problem_{pid}.jsonl")
    exact = os.path.exists(tp)
    if exact:                       # a run started before tracing and resumed after it has only part of a trace
        n_judged = R.execute("SELECT COUNT(*) FROM mentions WHERE pid=? AND about IS NOT NULL", (pid,)).fetchone()[0]
        n_traced = sum(1 for line in open(tp, encoding="utf-8") if '"step": "stage 2 judge"' in line)
        if n_traced < n_judged:
            print(f"  The trace covers only part of this run ({n_traced:,} of {n_judged:,} judgments): estimating.")
            exact = False
    print(f"\n=== Problem {pid}: {d['title']}  ({p['status']}, {p['pipeline_version']}) — "
          f"{'EXACT, from the trace' if exact else 'ESTIMATE, rebuilt from the database'}")
    if exact:
        steps, sample = from_trace(tp)
    else:
        rsteps, sample, left_judge, left_assign, n_judged = rebuild(R, pid, d)
    if ratio is None:
        print(f"Measuring characters per token on {min(args.sample, len(sample))} prompts (about a minute)...")
        ratio = measure_ratio(random.Random(pid).sample(sample, min(args.sample, len(sample)))) if sample else 3.6
        print(f"  {ratio:.2f} characters per token")
    sys_chars = len(C.SYSTEM)
    out = {"pid": pid, "title": d["title"], "status": p["status"], "mode": "exact" if exact else "estimate",
           "chars_per_token": round(ratio, 3), "steps": {}}
    rows = []
    if exact:
        for name, st in sorted(steps.items()):
            full = round(st["prompt_chars"] / ratio)
            rows.append([name, f"{st['calls']:,}", f"{full:,}", f"{st['read_tokens']:,}", f"{st['answer_tokens']:,}",
                         f"{st['retries']}/{st['failed']}"])
            out["steps"][name] = {**st, "prompt_tokens_full": full}
        tot = {k: sum(st[k] for st in steps.values()) for k in ("calls", "read_tokens", "answer_tokens", "prompt_chars")}
        tot["prompt_tokens_full"] = round(tot.pop("prompt_chars") / ratio)
        rows.append(["TOTAL", f"{tot['calls']:,}", f"{tot['prompt_tokens_full']:,}", f"{tot['read_tokens']:,}",
                     f"{tot['answer_tokens']:,}", ""])
        table(rows, ["step", "calls", "prompt tokens", "read (after cache)", "answer tokens", "retries/failed"])
        out["total"] = tot
    else:
        tot_p = tot_a = calls = 0
        for name, lst in sorted(rsteps.items()):
            pt = round(sum(a + sys_chars for a, _ in lst) / ratio)
            at = round(sum(b for _, b in lst) / ratio)
            tot_p += pt; tot_a += at; calls += len(lst)
            rows.append([name, f"{len(lst):,}", f"{pt:,}", f"{at:,}"])
            out["steps"][name] = {"calls": len(lst), "prompt_tokens": pt, "answer_tokens": at}
        rows.append(["DONE SO FAR", f"{calls:,}", f"{tot_p:,}", f"{tot_a:,}"])
        table(rows, ["step", "calls", "prompt tokens", "answer tokens"])
        out["done_so_far"] = {"calls": calls, "prompt_tokens": tot_p, "answer_tokens": tot_a}
        if left_judge and rsteps.get("stage 2 judge"):
            j = out["steps"]["stage 2 judge"]
            s2 = out["steps"].get("stage 2 second judgment", {"calls": 0, "prompt_tokens": 0, "answer_tokens": 0})
            k = left_judge / max(1, j["calls"])
            proj = {"accounts_left": left_judge,
                    "prompt_tokens": round((j["prompt_tokens"] + s2["prompt_tokens"]) * k),
                    "answer_tokens": round((j["answer_tokens"] + s2["answer_tokens"]) * k)}
            out["stage_2_left"] = proj
            print(f"  Stage 2 still to judge: {left_judge:,} accounts, about {proj['prompt_tokens']:,} prompt and "
                  f"{proj['answer_tokens']:,} answer tokens more (same mix as the {j['calls']:,} judged so far).")
            print("  Stage 3 (proposing and assigning explanations) is not counted until it runs.")
        print("  Prompt tokens here are full prompts. The model reads fewer, because Ollama re-uses the cached "
              "start of each prompt.")
    if args.price_in is not None and args.price_out is not None:
        if exact:
            pin, pout = out["total"]["prompt_tokens_full"], out["total"]["answer_tokens"]
        else:
            pin, pout = out["done_so_far"]["prompt_tokens"], out["done_so_far"]["answer_tokens"]
            if "stage_2_left" in out:
                pin += out["stage_2_left"]["prompt_tokens"]; pout += out["stage_2_left"]["answer_tokens"]
        cost = pin / 1e6 * args.price_in + pout / 1e6 * args.price_out
        out["api_cost_usd"] = {"input_tokens": pin, "output_tokens": pout, "price_in": args.price_in,
                               "price_out": args.price_out, "cost": round(cost, 2)}
        print(f"  On a paid API at ${args.price_in}/${args.price_out} per 1M tokens: about ${cost:,.0f} "
              f"({pin / 1e6:.1f}M in, {pout / 1e6:.2f}M out{', stage 2 projected to the end' if 'stage_2_left' in out else ''};"
              f" no caching, no hidden reasoning tokens)")
    h = hours(p["started"], p["finished"] or (C.now() if p["status"] == "running" else None))
    if h is not None:
        print(f"  GPU time: {h:.1f} hours {'so far ' if p['status'] == 'running' else ''}"
              f"(started {p['started']}{', finished ' + p['finished'] if p['finished'] else ''})")
        out["hours"] = round(h, 2)
    rp = os.path.join(C.APP, f"token_report_problem_{pid}.json")
    json.dump(out, open(rp, "w", encoding="utf-8"), indent=1)
    print(f"  Saved {rp}")
