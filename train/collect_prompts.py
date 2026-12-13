"""Collect real prompts people wrote to AI assistants (data v6), keep only well-written, speakable,
safe, de-duplicated ones in English and Russian.

Sources (downloaded into datasets_raw/, not in the repo):
- OpenAssistant oasst2, opening prompts (Apache 2.0)
- WildChat-1M, first user turn, 2 of 14 parts (ODC-BY)

Output: data/web_prompts.jsonl  {"src", "lang", "text"}
"""
import gzip
import json
import os
import random
import re
import sys

import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "datasets_raw")
random.seed(11)

BAD_SYMBOLS = re.compile(r"```|https?://|www\.|@|[{}<>|\\=#_*~^\[\]]|\t")
BLOCK_WORDS = re.compile(
    r"(?i)\b(nsfw|sex\w*|erotic\w*|porn\w*|nude|naked|fetish\w*|rape|incest|kill (myself|yourself)|suicide|"
    r"jailbreak|DAN|developer mode|roleplay|role-play|role play|midjourney|prompt generator|stable diffusion|"
    r"as an ai language model|ignore (all|previous)|continue|"
    r"секс\w*|эрот\w*|порн\w*|голая|голый|суицид|ролев\w*)\b"
    r"|\b(marr\w*|wed\w*|date\w*|kiss\w*|love\w*|pregnan\w*|breed\w*)\b.{0,60}\b(dog|horse|animal|creature|monster|beast)s?\b"
    r"|\b(bestial\w*|zoophil\w*|gore|torture\w*|fanfic\w*|lewd|seduc\w*|feet|underage|loli\w*|anime scene|scene where)\b")
PHONE = re.compile(r"\+?\d[\d\s()-]{8,}\d")


def words(t):
    return re.findall(r"\w+", t)


def good(text, lang):
    t = text.strip()
    n = len(words(t))
    if not 6 <= n <= 110 or t.count("\n") > 3 or len(t) > 900:
        return False
    if BAD_SYMBOLS.search(t) or BLOCK_WORDS.search(t) or PHONE.search(t):
        return False
    if not (t[0].isupper() or t[0].isdigit()) or t[-1] not in ".?!)\"»":
        return False
    if n > 14 and not re.search(r"[,.;:?!]", t[:-1]):
        return False                                   # long and unpunctuated: not a clean target
    if re.search(r"[!?.]{3,}", t) or sum(w.isupper() and len(w) > 5 for w in t.split()) > 1:
        return False
    letters = re.findall(r"[^\W\d_]", t)
    if not letters:
        return False
    if lang == "en":
        if sum(c.isascii() for c in letters) / len(letters) < 0.98:
            return False
    else:
        if sum("Ѐ" <= c <= "ӿ" for c in letters) / len(letters) < 0.75:
            return False
    return True


def key(t):
    return re.sub(r"\W+", " ", t.lower())[:48]


def oasst():
    out = []
    for line in gzip.open(os.path.join(RAW, "oasst2_prompts.jsonl.gz"), "rt", encoding="utf-8"):
        r = json.loads(line)
        if r.get("deleted") or r.get("synthetic") or r.get("lang") not in ("en", "ru"):
            return_ok = False
        else:
            return_ok = r.get("review_result") is not False
        if return_ok and good(r["text"], r["lang"]):
            out.append({"src": "oasst2", "lang": r["lang"], "text": r["text"].strip()})
    return out


def wildchat():
    out = []
    for name in sorted(os.listdir(RAW)):
        if not name.startswith("wildchat") or not name.endswith(".parquet"):
            continue
        t = pq.read_table(os.path.join(RAW, name), columns=["conversation", "language", "toxic", "redacted"])
        for conv, lang, toxic, redacted in zip(*(t.column(c).to_pylist() for c in ("conversation", "language", "toxic", "redacted"))):
            if toxic or redacted or lang not in ("English", "Russian") or not conv:
                continue
            first = conv[0]
            if first.get("role") != "user":
                continue
            lg = "en" if lang == "English" else "ru"
            text = (first.get("content") or "").strip()
            if good(text, lg):
                out.append({"src": "wildchat", "lang": lg, "text": text})
    return out


def main(per_lang=None):
    per_lang = per_lang or {"en": 3500, "ru": 2500}
    rows, seen = [], set()
    pool = oasst() + wildchat()
    random.shuffle(pool)
    counts = {"en": 0, "ru": 0}
    for r in pool:
        k = key(r["text"])
        if k in seen or counts[r["lang"]] >= per_lang[r["lang"]]:
            continue
        seen.add(k)
        counts[r["lang"]] += 1
        rows.append(r)
    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    with open(os.path.join(HERE, "data", "web_prompts.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    by = {}
    for r in rows:
        by[(r["src"], r["lang"])] = by.get((r["src"], r["lang"]), 0) + 1
    print(f"candidates {len(pool)} -> kept {len(rows)}  {by}")


if __name__ == "__main__":
    main()
