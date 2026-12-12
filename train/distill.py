"""Teacher -> student ("born-again" / knowledge distillation), as a controlled experiment.

The teacher (1.5B) has learned the task. Normal training only shows the student (0.5B) the one right
answer word by word. Distillation also shows it the teacher's full judgement at every word: which other
words were almost as good, which were nonsense ("dark knowledge"). Same data, same settings, same seeds;
the ONLY difference between the two students is the loss:

    normal : loss = cross-entropy(right answer)                         (--alpha 1.0)
    taught : loss = 0.5 * cross-entropy + 0.5 * T^2 * KL(teacher || student) at temperature T=2

Both models share Qwen2.5's tokenizer, so their word scores line up 1:1.

  python distill.py <murmur_root> teacher <teacher_dir>                     -> out/teacher_topk.pt
  python distill.py <murmur_root> student <lr> <r> <epochs> <seed> <alpha> <out_dir>
"""
import math
import os
import random
import sys

import torch
import torch.nn.functional as F
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

import sweep as S

HERE = os.path.dirname(os.path.abspath(__file__))
TOPK_PATH = os.environ.get("DISTILL_TOPK") or os.path.join(HERE, "out", "teacher_topk.pt")
STUDENT_BASE = os.path.join(HERE, "base", "Qwen2.5-0.5B-Instruct")
T, K = 2.0, 32
MICRO, ACCUM = 4, 4          # effective batch 16, same as every other run (0.5B fits 4 per step)

torch.cuda.set_per_process_memory_fraction(min(1.0, 6.0 / (torch.cuda.get_device_properties(0).total_memory / 1e9)))


def rows():
    r = S.load("train") + S.load("eval")          # fixed order: teacher entries line up with rows
    return r[:8] if os.environ.get("DISTILL_SMOKE") else r


def make_batch(enc, pad_id):
    L = max(len(e[0]) for e in enc)
    ids = torch.full((len(enc), L), pad_id)
    lab = torch.full((len(enc), L), -100)
    att = torch.zeros((len(enc), L), dtype=torch.long)
    for k, (a, b) in enumerate(enc):
        ids[k, :len(a)] = torch.tensor(a)
        lab[k, :len(b)] = torch.tensor(b)
        att[k, :len(a)] = 1
    return ids.cuda(), lab.cuda(), att.cuda()


def answer_logits(model, ids, att, lab, peft=True):
    inner = model.get_base_model() if peft else model
    h = inner.model(input_ids=ids, attention_mask=att, use_cache=False).last_hidden_state
    keep = lab[:, 1:] != -100
    return inner.lm_head(h[:, :-1][keep]).float(), lab[:, 1:][keep]


@torch.no_grad()
def teacher(teacher_dir):
    tok = AutoTokenizer.from_pretrained(teacher_dir)
    data = [S.encode(tok, e) for e in rows()]
    model = AutoModelForCausalLM.from_pretrained(teacher_dir, dtype=torch.bfloat16, use_kernels=False).cuda().eval()
    out = []
    for i, e in enumerate(data):
        ids, lab, att = make_batch([e], tok.pad_token_id)
        logits, _ = answer_logits(model, ids, att, lab, peft=False)
        lp = F.log_softmax(logits / T, dim=-1)
        v, ix = lp.topk(K, dim=-1)
        out.append((ix.int().cpu(), v.half().cpu()))
        if i % 200 == 0:
            print(f"teacher {i}/{len(data)}", flush=True)
    torch.save(out, TOPK_PATH)
    print(f"TEACHER SAVED {TOPK_PATH} ({len(out)} rows)", flush=True)


def student(lr, r, epochs, seed, alpha, out_dir):
    S.wait_for_gpu(need_gb=3.5)
    torch.manual_seed(seed)
    rng = random.Random(seed)
    tok = AutoTokenizer.from_pretrained(STUDENT_BASE)
    data = [S.encode(tok, e) for e in rows()]
    topk = torch.load(TOPK_PATH) if alpha < 1 else None
    if topk is not None:
        assert len(topk) == len(data)
    model = AutoModelForCausalLM.from_pretrained(STUDENT_BASE, dtype=torch.bfloat16, use_kernels=False).cuda()
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=r, lora_alpha=2 * r, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    model.train()
    steps = epochs * math.ceil(len(data) / (MICRO * ACCUM))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr, weight_decay=0.0)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / 15) * max(0.05, 0.5 * (1 + math.cos(math.pi * s / steps))))
    print(f"student: {len(data)} rows, lr {lr}, r {r}, {epochs} epochs, seed {seed}, alpha {alpha}", flush=True)
    for ep in range(1, epochs + 1):
        idx = list(range(len(data)))
        rng.shuffle(idx)
        tot_ce = tot_kl = n = 0
        for b, i in enumerate(range(0, len(idx), MICRO)):
            chunk = idx[i:i + MICRO]
            ids, lab, att = make_batch([data[j] for j in chunk], tok.pad_token_id)
            logits, target = answer_logits(model, ids, att, lab)
            ce = F.cross_entropy(logits, target)
            loss = ce
            if topk is not None:
                t_ix = torch.cat([topk[j][0] for j in chunk]).long().cuda()
                t_lp = torch.cat([topk[j][1] for j in chunk]).float().cuda()
                assert t_ix.shape[0] == logits.shape[0], "teacher/student answer positions differ"
                p_t = F.softmax(t_lp, dim=-1)                        # teacher's top-K, renormalised
                s_lp = F.log_softmax(logits / T, dim=-1).gather(1, t_ix)
                kl = (p_t * (torch.log(p_t + 1e-9) - s_lp)).sum(-1).mean() * T * T
                loss = alpha * ce + (1 - alpha) * kl
                tot_kl += kl.item()
            tot_ce += ce.item(); n += 1
            (loss / ACCUM).backward()
            if (b + 1) % ACCUM == 0:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step(); sched.step(); opt.zero_grad()
        print(f"  epoch {ep}: ce {tot_ce / n:.4f}" + (f"  kl {tot_kl / n:.4f}" if topk is not None else ""), flush=True)
    merged = model.merge_and_unload()
    merged.save_pretrained(out_dir, safe_serialization=True)
    tok.save_pretrained(out_dir)
    print(f"STUDENT SAVED {out_dir}", flush=True)


if __name__ == "__main__":
    mode = sys.argv[2]
    if mode == "teacher":
        teacher(sys.argv[3])
    else:
        a = sys.argv[3:]
        student(float(a[0]), int(a[1]), int(a[2]), int(a[3]), float(a[4]), a[5])
