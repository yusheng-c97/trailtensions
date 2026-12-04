"""count_topics.py: how many journal entries mention each candidate core topic (keywords only, no model).
Used to size the topic readings (pipeline redesign, Dec 2026): precompute food storage and wildlife, the rest on demand.
Counts are a floor for meaning-only mentions (no keyword) and a ceiling for passing mentions; the pilot settles that.
Read-only. Takes a few minutes. Writes topic_counts.txt next to this file."""
import os
import re
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing

import common as C

VERSION = "count_topics 1.0"
YEARS = (2011, 2025)
READ_PER_HOUR = (800, 1500)        # topic reading speed, a guess until the pilot (night records ran ~2,200/h)

TOPICS = {
    "food storage": r"bear[\s-]*(can(ister)?s?|bags?|hangs?|cables?|poles?|box(es)?|lines?|vaults?)|ursack|opsack|"
                    r"pct[\s-]*hang|hang(ing|ed|s)?\s+(my|our|the|his|her|their|a)?\s*(food|bag)|food\s+(bag|hang|storage)|"
                    r"odou?r[\s-]*proof|bearvault|bear\s+resistant|bear[\s-]*proof",
    "wildlife": r"\bbears?\b(?![\s-]*(can|bag|hang|cable|pole|box|line|vault|resistant|proof))|\bcubs?\b|rattle\s*snakes?|"
                r"copperheads?|\bsnakes?\b|skunks?|raccoons?|\bmice\b|\bmouse\b|rodents?|porcupines?|wild\s*boars?|feral\s+hogs?|"
                r"\bmoose\b|\bticks?\b",
    "where to camp": r"stealth[\s-]*(camp|site|spot)|tent\s*(site|spot|pad|platform)s?|camp\s*sites?|campsites?|"
                     r"dispersed\s+camp|designated\s+(site|camp)|shelter\s+(was\s+)?full|cowboy\s+camp",
    "water": r"water\s+(source|sources|report|cache|is\s+scarce)|spring\s+(was\s+)?(dry|low)|dry\s+spring|filter(ed|ing)?\s+water|"
             r"sawyer|aquamira|water\s+carr(y|ies)",
    "sanitation": r"\bprivy\b|privies|cat[\s-]*holes?|toilet\s+paper|\btp\b|trowel|human\s+waste|\bpoop|\bpee\b|wag\s+bag",
    "fire": r"camp\s*fires?|fire\s+(ring|pit|ban)|burn\s+ban|built\s+a\s+fire|start(ed)?\s+a\s+fire|fire\s+restrictions?",
    "crowding": r"crowd(ed|s|ing)?|the\s+bubble|packed\s+(shelter|campsite)|so\s+many\s+(hikers|people)|full\s+shelter|"
                r"overflow|no\s+room",
    "permits and fees": r"permits?|\bfees?\b|reservations?|registration|ridge\s*runner|self[\s-]*register|"
                        r"camping\s+fee|caretaker",
    "dogs": r"\bdogs?\b|\bpupp(y|ies)\b|leash(ed)?",
    "trail impact": r"erosion|eroded|switchback\s+(cut|cutting)|cut(ting)?\s+(the\s+)?switchback|braided|trail\s+widening|"
                    r"blaze\s*d?\s+through|trampl|mud(dy)?\s+(trail|section)|went\s+around\s+the\s+mud",
}


def main():
    t0 = time.time()
    rx = {k: re.compile(v, re.I) for k, v in TOPICS.items()}
    total, by_topic, by_region, by_year, both = 0, Counter(), defaultdict(Counter), defaultdict(Counter), Counter()
    with closing(C.base()) as B:
        n_all = B.execute("SELECT COUNT(*) FROM entries WHERE year BETWEEN ? AND ?", YEARS).fetchone()[0]
        cur = B.execute("SELECT e.year, e.region, t.text FROM entries e JOIN entry_text t USING(row) "
                        "WHERE e.year BETWEEN ? AND ?", YEARS)
        for k, r in enumerate(cur, 1):
            total += 1
            text = r["text"] or ""
            hit = [name for name, x in rx.items() if x.search(text)]
            for name in hit:
                by_topic[name] += 1
                by_region[name][r["region"] or "Region unknown"] += 1
                by_year[name][r["year"]] += 1
            if "food storage" in hit and "wildlife" in hit:
                both["food storage + wildlife"] += 1
            if "food storage" in hit or "wildlife" in hit:
                both["food storage or wildlife"] += 1
            if k % 20000 == 0:
                print(f"  {k:,} of {n_all:,} entries...", flush=True)
    lines = [f"{VERSION}  ({time.strftime('%Y-%m-%d %H:%M')}, {time.time() - t0:.0f} s)",
             f"Entries {YEARS[0]}-{YEARS[1]}: {total:,}. Keyword counts per topic (an entry can count for several).",
             f"Hours at {READ_PER_HOUR[0]:,}-{READ_PER_HOUR[1]:,} entries an hour (a guess until the pilot).", ""]
    for name, n in by_topic.most_common():
        h = f"{n / READ_PER_HOUR[1]:.0f}-{n / READ_PER_HOUR[0]:.0f} h"
        regions = ", ".join(f"{g} {c:,}" for g, c in by_region[name].most_common())
        lines.append(f"{name:18s} {n:7,} entries ({100 * n / max(1, total):4.1f}%)  ~{h}")
        lines.append(f"{'':18s} {regions}")
    lines.append("")
    for k, n in both.items():
        lines.append(f"{k}: {n:,} entries  ~{n / READ_PER_HOUR[1]:.0f}-{n / READ_PER_HOUR[0]:.0f} h to precompute both")
    lines.append("")
    lines.append("Per year (food storage / wildlife): " + ", ".join(
        f"{y}: {by_year['food storage'][y]:,}/{by_year['wildlife'][y]:,}" for y in range(YEARS[0], YEARS[1] + 1)))
    out = "\n".join(lines)
    print("\n" + out)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "topic_counts.txt"), "w", encoding="utf-8") as f:
        f.write(out + "\n")


if __name__ == "__main__":
    sys.exit(main())
