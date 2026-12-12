"""Find the real best training point instead of hoping.

For every setting (learning rate x LoRA size) it trains from scratch and, after EVERY epoch, makes the model
actually rewrite the validation sentences (sentences it never trained on) and scores the result the same way
Murmur uses it (including the safety check). The best epoch of the best setting wins. Then the winner is
retrained with different random seeds, to see how much of the score is luck.

The final UNSEEN test is NOT used here at all, so it stays an honest final exam for the winner.

Run:  .venv/Scripts/python.exe sweep.py <murmur_root>      (resumable: finished runs are skipped)
Results: sweep/results.jsonl  (one line per run+epoch), sweep/<run>/ (LoRA adapter of the best epoch)
"""
import difflib
import gc
import json
import math
import os
import random
import re
import sys
import time
import types

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = sys.argv[1] if len(sys.argv) > 1 else ".."
HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("MURMUR_BASE") or os.path.join(HERE, "base", "Qwen2.5-1.5B-Instruct")
OUT = os.path.join(HERE, "sweep")
RESULTS = os.path.join(OUT, "results.jsonl")
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
sys.modules.setdefault("requests", types.ModuleType("requests"))
from murmur.cleanup import Cleaner  # noqa: E402
from murmur.config import Config  # noqa: E402

MICRO, ACCUM, MAXLEN, EPOCHS = 4, 4, 640, 4   # 4x4 = same effective batch of 16, less GPU memory
GRID = [dict(lr=lr, r=r) for r in (8, 32) for lr in (1e-4, 2e-4, 4e-4)]
SEEDS_FOR_WINNER = (1, 2)
_rules = Cleaner(Config(), None)


def load(name):
    with open(os.path.join(HERE, "data", f"{name}.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f]


def encode(tok, ex):
    msgs = ex["messages"]
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
    p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
    ids = tok(prompt + msgs[-1]["content"] + "<|im_end|>\n", add_special_tokens=False)["input_ids"][:MAXLEN]
    labels = [-100] * min(len(p_ids), len(ids)) + ids[len(p_ids):]
    return ids, labels[:len(ids)]


def batches(data, pad_id, rng):
    idx = list(range(len(data)))
    rng.shuffle(idx)
    for i in range(0, len(idx), MICRO):
        enc = [data[j] for j in idx[i:i + MICRO]]
        L = max(len(e[0]) for e in enc)
        ids = torch.full((len(enc), L), pad_id)
        lab = torch.full((len(enc), L), -100)
        att = torch.zeros((len(enc), L), dtype=torch.long)
        for k, (a, b) in enumerate(enc):
            ids[k, :len(a)] = torch.tensor(a)
            lab[k, :len(b)] = torch.tensor(b)
            att[k, :len(a)] = 1
        yield ids.cuda(), lab.cuda(), att.cuda()


def sim(a, b):
    tok = lambda s: re.findall(r"\w+|[^\w\s]", s.lower())
    return difflib.SequenceMatcher(None, tok(a), tok(b)).ratio()


@torch.no_grad()
def score(model, tok, rows, bs=4):  # small batches: the first step of generation holds logits for every prompt token (~0.3 GB per sentence)
    """Generate like the app does (greedy), apply Murmur's safety check, compare with the reference."""
    model.eval()
    tok.padding_side = "left"
    items = []
    for r in rows:
        user = r["messages"][1]["content"]
        text = re.search(r"^transcript: (.*)$", user, re.M | re.S).group(1)
        prompt = tok.apply_chat_template(r["messages"][:2], tokenize=False, add_generation_prompt=True)
        items.append((prompt, text, r["messages"][2]["content"]))
    items.sort(key=lambda x: len(x[0]))
    sims, exact, rejected = [], 0, 0
    for i in range(0, len(items), bs):
        chunk = items[i:i + bs]
        enc = tok([c[0] for c in chunk], return_tensors="pt", padding=True, add_special_tokens=False).to("cuda")
        max_new = int(max(len(c[1].split()) for c in chunk) * 3 + 48)
        gen = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id)
        for (prompt, text, ref), g in zip(chunk, gen):
            out = tok.decode(g[enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
            try:
                out = Cleaner._check(out, text, "smart")
            except ValueError:
                rejected += 1
                out = _rules.rules(text, "neutral")
            sims.append(sim(out, ref))
            exact += out.strip() == ref.strip()
    tok.padding_side = "right"
    model.train()
    return 100 * sum(sims) / len(sims), exact, rejected


def answer_loss(model, ids, att, lab):
    """Same loss as model(labels=...), but the 152k-word vocabulary scores are computed only for the
    answer tokens (the only ones that count), not for every prompt token: ~5x less GPU memory."""
    inner = model.get_base_model()
    h = inner.model(input_ids=ids, attention_mask=att, use_cache=False).last_hidden_state
    keep = lab[:, 1:] != -100
    logits = inner.lm_head(h[:, :-1][keep]).float()
    return torch.nn.functional.cross_entropy(logits, lab[:, 1:][keep])


@torch.no_grad()
def val_loss(model, data, pad_id):
    model.eval()
    tot = [answer_loss(model, i, a, l).item()
           for i, l, a in batches(data, pad_id, random.Random(0))]
    model.train()
    return sum(tot) / len(tot)


def done_runs():
    if not os.path.exists(RESULTS):
        return {}
    out = {}
    for line in open(RESULTS, encoding="utf-8"):
        r = json.loads(line)
        out.setdefault(r["run"], []).append(r)
    return {k: v for k, v in out.items() if len(v) == EPOCHS}


def run(name, lr, r, seed, tok, train_rows, val_rows, train_enc, val_enc):
    torch.manual_seed(seed)
    rng = random.Random(seed)
    model = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.bfloat16, use_kernels=False).cuda()
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=r, lora_alpha=2 * r, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    model.train()  # from_pretrained returns eval mode; gradient checkpointing (memory saving) only works in train mode
    steps = EPOCHS * math.ceil(len(train_enc) / (MICRO * ACCUM))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr, weight_decay=0.0)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / 15) * max(0.05, 0.5 * (1 + math.cos(math.pi * s / steps))))
    torch.cuda.reset_peak_memory_stats()
    best, t0 = -1.0, time.time()
    # starting point (epoch 0) only for the first run, it's the same for all
    for ep in range(1, EPOCHS + 1):
        for i, (ids, lab, att) in enumerate(batches(train_enc, tok.pad_token_id, rng)):
            loss = answer_loss(model, ids, att, lab) / ACCUM
            loss.backward()
            if (i + 1) % ACCUM == 0:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step(); sched.step(); opt.zero_grad()
        vl = val_loss(model, val_enc, tok.pad_token_id)
        s, ex, rej = score(model, tok, val_rows)
        rec = dict(run=name, lr=lr, r=r, seed=seed, epoch=ep, val_loss=round(vl, 4), score=round(s, 2),
                   exact=ex, rejected=rej, n=len(val_rows), minutes=round((time.time() - t0) / 60, 1),
                   peak_gb=round(torch.cuda.max_memory_allocated() / 1e9, 2))
        with open(RESULTS, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"  {name} epoch {ep}: validation score {s:.1f}%  exact {ex}/{len(val_rows)}  "
              f"rejected {rej}  val loss {vl:.4f}  ({rec['minutes']} min)", flush=True)
        if s > best:
            best = s
            model.save_pretrained(os.path.join(OUT, name))
            with open(os.path.join(OUT, name, "best_epoch.txt"), "w") as f:
                f.write(str(ep))
    del model, opt
    gc.collect()
    torch.cuda.empty_cache()


def wait_for_gpu(need_gb=5.2):
    """Share the GPU: if another program (your own Ollama models, a game) holds the memory, wait for it."""
    waited = 0
    while True:
        free = torch.cuda.mem_get_info()[0] / 1e9
        if free >= need_gb:
            return
        if waited % 600 == 0:
            print(f"  waiting for GPU memory: {free:.1f} GB free, need {need_gb} GB", flush=True)
        time.sleep(30)
        waited += 30


def safe_run(*a):
    while True:
        wait_for_gpu()
        try:
            return run(*a)
        except (torch.OutOfMemoryError, torch.AcceleratorError) as e:
            if "out of memory" not in str(e).lower() and not isinstance(e, torch.OutOfMemoryError):
                raise
            print("  out of GPU memory (another program took it), restarting this run when memory frees up", flush=True)
            if os.path.exists(RESULTS):
                keep = [l for l in open(RESULTS, encoding="utf-8") if json.loads(l)["run"] != a[0]]
                open(RESULTS, "w", encoding="utf-8").writelines(keep)
            gc.collect(); torch.cuda.empty_cache(); time.sleep(60)


def one(name, lr, r, seed):
    """Train one setting in this (fresh) process; all its GPU memory is returned to Windows when it exits."""
    total = torch.cuda.get_device_properties(0).total_memory / 1e9
    # hard cap so training can never balloon and spill into system RAM (which makes it ~10x slower)
    torch.cuda.set_per_process_memory_fraction(min(1.0, 5.0 / total))
    tok = AutoTokenizer.from_pretrained(BASE)
    train_rows, val_rows = load("train"), load("eval")
    safe_run(name, lr, r, seed, tok, train_rows, val_rows,
             [encode(tok, e) for e in train_rows], [encode(tok, e) for e in val_rows])


def launch(name, lr, r, seed):
    import subprocess
    print(f"== {name}", flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, "sweep.py"), ROOT, "--one", name, str(lr), str(r), str(seed)],
                   check=True)


def main():
    """Orchestrator: never touches the GPU itself; each setting runs in its own process."""
    os.makedirs(OUT, exist_ok=True)
    print(f"{len(GRID)} settings x {EPOCHS} epochs", flush=True)
    finished = done_runs()
    # drop half-finished runs (e.g. computer was turned off) so they restart cleanly
    if os.path.exists(RESULTS):
        keep = [l for l in open(RESULTS, encoding="utf-8") if json.loads(l)["run"] in finished]
        open(RESULTS, "w", encoding="utf-8").writelines(keep)

    for g in GRID:
        name = f"lr{g['lr']:.0e}_r{g['r']}_s0"
        if name in finished:
            print(f"skip {name} (done)", flush=True)
            continue
        launch(name, g["lr"], g["r"], 0)

    # winner = best epoch score among seed-0 runs; retrain with other seeds to measure luck
    res = [json.loads(l) for l in open(RESULTS, encoding="utf-8")]
    best = max((r for r in res if r["seed"] == 0), key=lambda r: (r["score"], -r["val_loss"]))
    print(f"\nBEST SETTING: lr {best['lr']}  r {best['r']}  epoch {best['epoch']}  score {best['score']}%", flush=True)
    for seed in SEEDS_FOR_WINNER:
        name = f"lr{best['lr']:.0e}_r{best['r']}_s{seed}"
        if name not in done_runs():
            launch(name, best["lr"], best["r"], seed)
    print("SWEEP DONE", flush=True)


if __name__ == "__main__":
    if "--one" in sys.argv:
        i = sys.argv.index("--one")
        one(sys.argv[i + 1], float(sys.argv[i + 2]), int(sys.argv[i + 3]), int(sys.argv[i + 4]))
    else:
        main()
