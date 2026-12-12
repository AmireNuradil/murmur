"""How much of what the user actually said survives the editor? Uses the user's REAL dictations
(data/history.jsonl, no references needed): share of spoken content words kept in the output.
Fillers are excluded. Higher = less meaning lost. Also reports agreement with the 8-bit model.

Usage: python keep_test.py <murmur_root> <model> [<model> ...]
"""
import difflib, json, os, re, sys, time
ROOT = sys.argv[1]; sys.path.insert(0, ROOT)
from murmur.config import Config
from murmur.cleanup import Cleaner, LLM

FILLER = set("like actually literally basically just really kind sort mean know gonna wanna okay yeah well so um uh "
             "это вот типа короче ну как бы просто".split())
stem = lambda w: w[:5]
def content(t):
    return [stem(w) for w in re.findall(r"\w+", t.lower()) if len(w) > 3 and w not in FILLER and not w.isdigit()]
def keep(out, raw):
    o = set(content(out)); r = content(raw)
    return 1.0 if not r else sum(w in o for w in r) / len(r)
def tok(s): return re.findall(r"\w+|[^\w\s]", s.lower())

rows = [json.loads(l) for l in open(os.path.join(ROOT, "data", "history.jsonl"), encoding="utf-8")]
rows = [r for r in rows if r.get("mode") == "dictate" and len(r.get("raw", "").split()) >= 3]
outs = {}
for model in sys.argv[2:]:
    cfg = Config(); cfg.data.update(llm_model=model, replacements={}, snippets={}, press_enter_phrases=[])
    cl = Cleaner(cfg, LLM(cfg)); res = []; ks = []; fb = 0; t0 = time.time()
    for r in rows:
        cfg.data["app_styles"] = {"x.exe": r.get("style", "neutral")}
        out, info = cl.process(r["raw"], {"app": "x.exe", "title": ""})
        fb += not info["llm"]; res.append(out); ks.append(keep(out, r["raw"]))
    outs[model] = res
    agree = ""
    if len(outs) > 1:
        base = outs[sys.argv[2]]
        agree = f"   agreement with {sys.argv[2]} {100*sum(difflib.SequenceMatcher(None, tok(a), tok(b)).ratio() for a, b in zip(base, res))/len(res):.1f}%"
    print(f"{model:28s} kept {100*sum(ks)/len(ks):.1f}% of spoken words   worst {100*min(ks):.0f}%   fallbacks {fb}/{len(rows)}   {time.time()-t0:.0f}s{agree}", flush=True)
