"""Compare models through Murmur's real cleanup pipeline (same safety checks as the app).

Usage: python evaluate.py <murmur_root> <model> [<model> ...]
Scores on the held-out eval set: exact match, word-level similarity to the reference,
fallbacks (model output rejected) and average latency.
"""
import difflib
import json
import os
import re
import sys
import time

ROOT = sys.argv[1]
sys.path.insert(0, ROOT)
from murmur.config import Config  # noqa: E402
from murmur.cleanup import Cleaner, LLM  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from unseen import UNSEEN  # noqa: E402
try:
    from real_exam import REAL  # noqa: E402  (the owner's real dictations; kept private, not in the repo)
except ImportError:
    REAL = []
from ru_exam import RU_EXAM  # noqa: E402
from prompt_exam import PROMPT_EXAM  # noqa: E402
USER_DICT = ["Murmur", "Ollama", "Claude", "ChatGPT", "faster-whisper"]   # the user's real dictionary
SETS = {
    "UNSEEN (new texts, fair test)": [{"messages": [None, {"content": f"style: {st}\ntranscript: {raw}"}, {"content": ref}]}
                                     for st, raw, ref in UNSEEN],
    **({} if not REAL else {"REAL (your own dictations)": [{"messages": [None, {"content": f"style: {st}\nterms: {', '.join(USER_DICT)}\ntranscript: {raw}"},
                                                 {"content": ref}]} for st, raw, ref in REAL]}),
}
SETS["PROMPT MODE (new, fair test)"] = [{"messages": [None, {"content": f"style: prompt\ntranscript: {raw}"}, {"content": ref}]}
                                       for raw, ref in PROMPT_EXAM]
SETS["RUSSIAN (new, fair test)"] = [{"messages": [None, {"content": f"style: {st}\ntranscript: {raw}"}, {"content": ref}]}
                                    for st, raw, ref in RU_EXAM]


def lang_switch(out, src):
    """Russian speech, but English words the speaker never said appeared (e.g. 'constantly shushes')."""
    if not re.search(r"[а-яё]", src.lower()):
        return False
    said = set(re.findall(r"[a-z]+", src.lower()))
    new = [w for w in re.findall(r"[a-z]+", out.lower()) if w not in said and len(w) > 2]
    return len(new) > 0


if os.environ.get("EVAL_HELDOUT"):
    SETS["held-out"] = [json.loads(l) for l in open(os.path.join(HERE, "data", "eval.jsonl"), encoding="utf-8")]


def parse(user):
    style = re.search(r"^style: (.*)$", user, re.M).group(1)
    terms = re.search(r"^terms: (.*)$", user, re.M)
    text = re.search(r"^transcript: (.*)$", user, re.M | re.S).group(1)
    return style, (terms.group(1).split(", ") if terms else []), text


def sim(a, b):
    tok = lambda s: re.findall(r"\w+|[^\w\s]", s.lower())
    return difflib.SequenceMatcher(None, tok(a), tok(b)).ratio()


for model in sys.argv[2:]:
    cfg = Config()
    cfg.data.update(llm_model=model, polish="smart", replacements={}, snippets={}, press_enter_phrases=[])
    llm = LLM(cfg)
    llm.ensure_server()
    cl = Cleaner(cfg, llm)
    llm.preload()
    for set_name, rows in SETS.items():
        exact = fallback = leaks = switches = 0
        sims, times, worst = [], [], []
        for r in rows:
            style, terms, text = parse(r["messages"][1]["content"])
            ref = r["messages"][2]["content"]
            cfg.data["dictionary"] = terms
            cfg.data["app_styles"] = {"x.exe": style}
            # the app's mode decides the style: Prompt mode always edits as "prompt", so every other style
            # must be examined in Everyday mode (before this fix every set was graded as a prompt)
            cfg.data["dictation_mode"] = "prompt" if style == "prompt" else "everyday"
            t = time.time()
            out, info = cl.process(text, {"app": "x.exe", "title": ""})
            times.append(time.time() - t)
            fallback += not info["llm"]
            s = sim(out, ref)
            sims.append(s)
            exact += out.strip() == ref.strip()
            switches += lang_switch(out, text)
            leaks += any(t.lower() in out.lower() and t.lower() not in text.lower() and t.lower() not in ref.lower()
                         for t in terms)
            worst.append((s, text, out, ref))
        worst.sort()
        n = len(rows)
        print(f"\n=== {model}  |  {set_name}")
        print(f"exact {exact}/{n} ({100 * exact / n:.0f}%)   similarity {100 * sum(sims) / n:.1f}%   "
              f"fallbacks {fallback}   leaked terms {leaks}   language switches {switches}   avg {sum(times) / n * 1000:.0f} ms   p90 {sorted(times)[int(n * .9)] * 1000:.0f} ms")
        for s, text, out, ref in worst[:5]:
            print(f"  [{s:.2f}] IN : {text}\n         OUT: {out}\n         REF: {ref}")
    ps = [m for m in llm._loaded(llm.url) if m["name"].split(":")[0] == model.split(":")[0]]
    if ps:
        print(f"VRAM {ps[0]['size_vram'] / 2**30:.2f} GiB (of {ps[0]['size'] / 2**30:.2f} GiB)")
