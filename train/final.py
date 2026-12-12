"""Train the final model with the setting the sweep proved best, on ALL data (train + validation sentences).

Usage: .venv/Scripts/python.exe final.py <murmur_root> <lr> <lora_r> <epochs> <out_dir>
Then convert out_dir to GGUF and import into Ollama.
"""
import math
import os
import random
import sys

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

import sweep as S

if os.environ.get("MURMUR_MICRO"):   # smaller steps, same effective batch (long examples need less memory per step)
    S.MICRO = int(os.environ["MURMUR_MICRO"])
    S.ACCUM = 16 // S.MICRO

lr, r, epochs, out = float(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
torch.cuda.set_per_process_memory_fraction(min(1.0, 5.0 / (torch.cuda.get_device_properties(0).total_memory / 1e9)))
S.wait_for_gpu()
torch.manual_seed(0)
rng = random.Random(0)
tok = AutoTokenizer.from_pretrained(S.BASE)
data = [S.encode(tok, e) for e in S.load("train") + S.load("eval")]
model = AutoModelForCausalLM.from_pretrained(S.BASE, dtype=torch.bfloat16, use_kernels=False).cuda()
model.gradient_checkpointing_enable()
model.enable_input_require_grads()
model = get_peft_model(model, LoraConfig(
    r=r, lora_alpha=2 * r, lora_dropout=0.05, task_type="CAUSAL_LM",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
model.train()
steps = epochs * math.ceil(len(data) / (S.MICRO * S.ACCUM))
opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr, weight_decay=0.0)
sched = torch.optim.lr_scheduler.LambdaLR(
    opt, lambda s: min(1.0, (s + 1) / 15) * max(0.05, 0.5 * (1 + math.cos(math.pi * s / steps))))
print(f"final training: {len(data)} rows, lr {lr}, r {r}, {epochs} epochs", flush=True)
for ep in range(1, epochs + 1):
    for i, (ids, lab, att) in enumerate(S.batches(data, tok.pad_token_id, rng)):
        (S.answer_loss(model, ids, att, lab) / S.ACCUM).backward()
        if (i + 1) % S.ACCUM == 0:
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step(); sched.step(); opt.zero_grad()
    print(f"final epoch {ep} done", flush=True)
merged = model.merge_and_unload()
merged.save_pretrained(out, safe_serialization=True)
tok.save_pretrained(out)
print(f"FINAL SAVED {out}", flush=True)
