"""summary.py: the Summary tab (one page for a quick read).

Version 1.0 (2026-11-28). No time filter: every year from the problem's "Since" on, in its region. It is written
by the model on request, only from the explanations the manager ticked (hikers' and their own), and every number
in it must appear in the facts the server computed. If one doesn't, the model is asked again.

Each tested manager's explanation also gets a quick-scan label by a fixed rule (guideline, decided Nov 17):
  Journals can't tell      about something hikers rarely write down (the restatement step said "no")
  Rare                     fits under 5% of the accounts that give a reason
  Leading explanation      among the top 3 explanations in all four checks
  Mixed                    top 3 in some checks, not in others
  Present, not leading     fits some accounts, below the top 3 in every check
The four checks: all accounts that give a reason; the writer's own choice only; the last 10 years; where the
judge said the rule applied.
"""
import hashlib, json, re
from collections import Counter

import common as C
import pipeline as P

LAST10 = 2016


def run_label(run, mentions, labels, assigned, can_show):
    """mentions: {aid: row}; labels: {aid: label} for this run; assigned: {aid: [eid]} hikers' explanations."""
    checks = {
        "all accounts that give a reason": lambda m: True,
        "writer's own choice only": lambda m: bool(m["own_experience"]),
        "last 10 years": lambda m: (m["year"] or 0) >= LAST10,
        "where the rule applied": lambda m: m["rule_applies"] == "yes",
    }
    out = {}
    for name, keep in checks.items():
        S = [a for a, m in mentions.items() if keep(m)]
        fits = sum(1 for a in S if labels.get(a) == "fits")
        per = Counter(e for a in S for e in assigned.get(a, []))
        out[name] = {"accounts": len(S), "fits": fits, "rank": 1 + sum(1 for n in per.values() if n > fits),
                     "of": len(per) + 1}
    base = out["all accounts that give a reason"]
    if can_show == "no":
        label = "Journals can't tell"
    elif base["accounts"] and base["fits"] / base["accounts"] < 0.05:
        label = "Rare"
    elif all(c["rank"] <= 3 for c in out.values() if c["accounts"]):
        label = "Leading explanation"
    elif any(c["rank"] <= 3 for c in out.values() if c["accounts"]):
        label = "Mixed"
    else:
        label = "Present, not leading"
    return label, out


def facts_hash(facts):
    return hashlib.sha1(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:16]


def numbers_in(obj):
    s = json.dumps(obj)
    return set(re.findall(r"\d+", s))


SCHEMA = {"type": "object", "properties": {
    "headline": {"type": "string"},
    "paragraphs": {"type": "array", "minItems": 2, "maxItems": 5, "items": {"type": "string"}}},
    "required": ["headline", "paragraphs"]}


def write(facts):
    allowed = numbers_in(facts)

    def check(o):
        used = set(re.findall(r"\d+", o["headline"] + " " + " ".join(o["paragraphs"])))
        bad = sorted(used - allowed)
        return f"numbers not in the facts: {', '.join(bad[:6])}" if bad else None

    prompt = f"""Write a one-page summary for a trail manager, in plain words, from the FACTS below only.

- headline: one sentence: what hikers did and the main reason they gave.
- paragraphs (2 to 5): what hikers did (the options and how many took each); why (the hikers' explanations,
  most given first, saying which side each mostly comes from); then each manager's explanation that was tested,
  with its label exactly as given and what the checks showed. If an explanation has a caution, say it.
- Every number you use must appear in FACTS. Don't compute new percentages. Don't recommend what to do and
  don't add anything the facts don't say. Counts are what hikers wrote about, not how often it happens.

FACTS
{json.dumps(facts, indent=1, ensure_ascii=False)}"""
    return C.chat(prompt, SCHEMA, num_predict=1200, step="summary", check=check)
