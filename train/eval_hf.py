"""Score the trained model straight from PyTorch (no Ollama needed), same test sets and scoring as evaluate.py.

Usage: .venv/Scripts/python.exe eval_hf.py <murmur_root>
"""
import difflib
import json
import os
import re
import sys
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from unseen import UNSEEN  # noqa: E402
from make_data import SYSTEM  # noqa: E402

# Murmur's own safety check and rule-based fallback, so results match the app
sys.path.insert(0, ROOT)
import types  # noqa: E402
sys.modules.setdefault("requests", types.ModuleType("requests"))
from murmur.cleanup import Cleaner  # noqa: E402
from murmur.config import Config  # noqa: E402
_cl = Cleaner(Config(), None)

SETS = {
    "held-out (same seeds as training)": [json.loads(l) for l in open(os.path.join(HERE, "data", "eval.jsonl"), encoding="utf-8")],
    "UNSEEN (new texts, fair test)": [{"messages": [None, {"content": f"style: {st}\ntranscript: {raw}"}, {"content": ref}]}
                                     for st, raw, ref in UNSEEN],
}


def sim(a, b):
    tok = lambda s: re.findall(r"\w+|[^\w\s]", s.lower())
    return difflib.SequenceMatcher(None, tok(a), tok(b)).ratio()


tok = AutoTokenizer.from_pretrained(os.path.join(HERE, "out", "merged"))
model = AutoModelForCausalLM.from_pretrained(os.path.join(HERE, "out", "merged"), dtype=torch.bfloat16,
                                             use_kernels=False).cuda().eval()
print(f"VRAM for weights: {torch.cuda.memory_allocated() / 1e9:.2f} GB (bf16, unquantized)")

for set_name, rows in SETS.items():
    exact = fallback = 0
    sims, times, worst = [], [], []
    for r in rows:
        user = r["messages"][1]["content"]
        ref = r["messages"][2]["content"]
        text = re.search(r"^transcript: (.*)$", user, re.M | re.S).group(1)
        prompt = tok.apply_chat_template([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                                         tokenize=False, add_generation_prompt=True)
        ids = tok(prompt, return_tensors="pt").to("cuda")
        t = time.time()
        with torch.no_grad():
            gen = model.generate(**ids, max_new_tokens=int(len(text.split()) * 3 + 48), do_sample=False)
        out = tok.decode(gen[0, ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()
        times.append(time.time() - t)
        try:
            out = Cleaner._check(out, text, "smart")
        except ValueError:
            fallback += 1
            out = _cl.rules(text, "neutral")
        s = sim(out, ref)
        sims.append(s)
        exact += out.strip() == ref.strip()
        worst.append((s, text, out, ref))
    worst.sort()
    n = len(rows)
    print(f"\n=== murmur-editor (trained 1.5B)  |  {set_name}")
    print(f"exact {exact}/{n} ({100 * exact / n:.0f}%)   similarity {100 * sum(sims) / n:.1f}%   fallbacks {fallback}   "
          f"avg {sum(times) / n * 1000:.0f} ms (PyTorch, not Ollama speed)")
    for s, text, out, ref in worst[:6]:
        print(f"  [{s:.2f}] IN : {text}\n         OUT: {out}\n         REF: {ref}")
