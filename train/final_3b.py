"""Train a 3B editor on an 8 GB GPU: QLoRA (base loaded in 4-bit NF4, LoRA adapters in bf16), then merge the
adapters into the full-precision base on the CPU and save a normal HF model for GGUF conversion.

Usage: .venv/Scripts/python.exe final_3b.py <murmur_root> <lr> <lora_r> <epochs> <out_dir>
Data: data/train.jsonl + data/eval.jsonl (general data only - this model may be published).
"""
import gc
import math
import os
import random
import sys
import time

import torch
from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("MURMUR_BASE", os.path.join(HERE, "base", "Qwen2.5-3B-Instruct"))
import sweep as S  # noqa: E402  (reads MURMUR_BASE)

S.MICRO = int(os.environ.get("MURMUR_MICRO", "2"))
S.ACCUM = 16 // S.MICRO
lr, r, epochs, out = float(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
adapter_dir = out + "-lora"
QUIET = float(os.environ.get("MURMUR_QUIET", "0"))
QUIET_FILE = os.path.join(HERE, "quiet.txt")   # rest QUIET x step time after each step (1.5 -> ~40% GPU load)

torch.cuda.set_per_process_memory_fraction(min(1.0, 5.5 / (torch.cuda.get_device_properties(0).total_memory / 1e9)))
S.wait_for_gpu()
torch.manual_seed(0)
rng = random.Random(0)
tok = AutoTokenizer.from_pretrained(S.BASE)
data = [S.encode(tok, e) for e in S.load("train") + S.load("eval")]

if not os.path.exists(os.path.join(adapter_dir, "adapter_model.safetensors")):
    q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                           bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(S.BASE, quantization_config=q, dtype=torch.bfloat16,
                                                 device_map={"": 0}, use_kernels=False)
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    # resume: each finished epoch is saved to <adapter_dir>-ep<N>; continue after the latest one
    start = max([e for e in range(1, epochs + 1) if os.path.exists(os.path.join(f"{adapter_dir}-ep{e}", "adapter_model.safetensors"))],
                default=0)
    if start:
        model = PeftModel.from_pretrained(model, f"{adapter_dir}-ep{start}", is_trainable=True)
        print(f"resuming after epoch {start}", flush=True)
    else:
        model = get_peft_model(model, LoraConfig(
            r=r, lora_alpha=2 * r, lora_dropout=0.05, task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    model.train()
    steps = epochs * math.ceil(len(data) / (S.MICRO * S.ACCUM))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr, weight_decay=0.0)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / 15) * max(0.05, 0.5 * (1 + math.cos(math.pi * s / steps))))
    per_epoch = math.ceil(len(data) / S.MICRO) // S.ACCUM
    for _ in range(start):                       # same data order and LR schedule as an uninterrupted run
        rng.shuffle(list(range(len(data))))
        for _ in range(per_epoch):
            sched.step()
    print(f"3B QLoRA training: {len(data)} rows, lr {lr}, r {r}, {epochs} epochs, "
          f"GPU {torch.cuda.memory_allocated() / 1e9:.1f} GB after load", flush=True)
    t0 = time.time()
    for ep in range(start + 1, epochs + 1):
        for i, (ids, lab, att) in enumerate(S.batches(data, tok.pad_token_id, rng)):
            t_step = time.time()
            (S.answer_loss(model, ids, att, lab) / S.ACCUM).backward()
            if (i + 1) % S.ACCUM == 0:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step(); sched.step(); opt.zero_grad()
            if i % 20 == 0:    # live speed switch: train/quiet.txt holds the rest factor (0 = full speed)
                try:
                    QUIET = float(open(QUIET_FILE).read().strip() or 0)
                except (OSError, ValueError):
                    pass
            if QUIET:          # quiet mode: rest after each step so the GPU runs cooler and the fans stay low
                torch.cuda.synchronize()
                time.sleep((time.time() - t_step) * QUIET)
            if i % 200 == 0:
                print(f"  epoch {ep} step {i}/{math.ceil(len(data) / S.MICRO)}  {(time.time() - t0) / 60:.0f} min  "
                      f"peak GPU {torch.cuda.max_memory_allocated() / 1e9:.1f} GB", flush=True)
        model.save_pretrained(f"{adapter_dir}-ep{ep}")
        print(f"final epoch {ep} done", flush=True)
    model.save_pretrained(adapter_dir)
    del model, opt
    gc.collect()
    torch.cuda.empty_cache()

# merge into the full-precision base on the CPU (merging into 4-bit weights would lose quality)
base = AutoModelForCausalLM.from_pretrained(S.BASE, dtype=torch.bfloat16, device_map={"": "cpu"}, use_kernels=False)
merged = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload()
merged.save_pretrained(out, safe_serialization=True)
tok.save_pretrained(out)
print(f"FINAL SAVED {out}", flush=True)
