"""Private data (never published): the user's own dictations (data/personal_pairs.json, targets written by
hand, none of them in the REAL exam) + a replay sample of the general data so v3 keeps its skills.
Writes data/train.jsonl / data/eval.jsonl for final.py.
"""
import json, os, random
import make_data as M

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(HERE, "data")
random.seed(21)
general = [json.loads(l) for l in open(os.path.join(D, "general_train.jsonl"), encoding="utf-8")]
replay = random.sample(general, min(1600, len(general)))
pairs = json.load(open(os.path.join(D, "personal_pairs.json"), encoding="utf-8"))


def row(style, spoken, clean, terms=None):
    user = f"style: {style}\n" + (f"terms: {', '.join(terms)}\n" if terms else "") + f"transcript: {spoken}"
    return {"messages": [{"role": "system", "content": M.SYSTEM}, {"role": "user", "content": user},
                         {"role": "assistant", "content": clean}]}


mine = []
for p in pairs:
    raw, tgt = p["raw"], p["target"]
    short = len(raw.split()) <= 30
    styles = ["prompt"] + (["neutral", "casual"] if short else [])
    for style in styles:
        clean = tgt if style == "prompt" else tgt.replace("\n- ", " ").replace("\n\n", " ")
        k = 12 if style == "prompt" else 3
        for i in range(k):
            r = i % 4
            spoken = raw if r == 0 else M.meta_noise(raw, False) if r == 1 else M.messify(raw, 0.4) if r == 2 else \
                raw.lower().replace(",", "").replace(".", "")
            terms = random.sample(M.USER_TERMS, random.randint(1, 3)) if random.random() < 0.3 else None
            mine.append(row(style, spoken, clean, terms))
rows = replay + mine
random.shuffle(rows)
with open(os.path.join(D, "train.jsonl"), "w", encoding="utf-8") as f:
    f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
open(os.path.join(D, "eval.jsonl"), "w", encoding="utf-8").close()
print(f"private data: {len(replay)} general + {len(mine)} from {len(pairs)} of your dictations")
